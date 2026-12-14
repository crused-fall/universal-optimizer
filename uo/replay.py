"""Read an immutable, single-process PresentMon CSV using the live line splitter."""
from __future__ import annotations

import csv
import hashlib
import math
from collections import Counter
from pathlib import Path

from uo.bench import frame_stats
from uo.live import CSVLines
from uo.records import CaptureSpec, MeasuredRun, Round, Target

COLUMNS = {"submitted": "MsBetweenPresents", "displayed": "MsBetweenDisplayChange"}
UNITS = {"avg_fps": "fps", "low1_fps": "fps", "p99_ms": "ms",
         "max_ms": "ms", "long_frames": "count"}


def _lines(chunks, digest):
    splitter = CSVLines()
    for chunk in chunks:
        digest.update(chunk)
        for line in splitter.feed(chunk):
            yield line.decode("utf-8-sig").rstrip("\r")
    if splitter.pending:
        raise ValueError("unterminated final row")


def _metrics(column, values, missing, reason):
    if values and (not math.isfinite(sum(values)) or not math.isfinite(1000 / min(values))):
        raise ValueError(f"unrepresentable intervals in {column}")
    stats = frame_stats(values)
    if values:
        stats["long_frames"] = sum(ms > 50 for ms in values)
    return dict(source=column, valid=bool(values), samples=len(values), missing=missing,
                reason=reason, values={k: stats.get(k) for k in UNITS})


def display_tracking_gap(spec, metrics):
    """Full ETW tracking on this host sometimes loses events on occluded surfaces."""
    display = metrics["displayed"]
    return (spec["source"] == "PresentMon" and spec["mode"] == "timed"
            and display["samples"] > 0 and display["missing"] > 0)


class CSVImport:
    def __init__(self, target: Target, capture: CaptureSpec, chunk_size=65536):
        self.target, self.spec = target, capture
        self.chunk_size = chunk_size

    def load(self, source: Path, metadata: Round) -> MeasuredRun:
        with source.open("rb") as stream:
            return self.parse(iter(lambda: stream.read(self.chunk_size), b""), metadata)

    def parse(self, chunks, metadata: Round) -> MeasuredRun:
        spec = self.spec
        start, end = spec["start_ms"], spec["end_ms"]
        digest = hashlib.sha256()
        rows = csv.reader(_lines(chunks, digest), strict=True)
        header = [s.strip() for s in next(rows, [])]
        if not header or len(header) != len(set(header)) or "" in header:
            raise ValueError("empty or ambiguous CSV header")
        required = {"Application", "ProcessID", "SwapChainAddress", spec["clock"]}
        if not required.issubset(header) or not set(COLUMNS.values()).intersection(header):
            raise ValueError("missing identity, clock or frame columns")
        values = {k: [] for k in COLUMNS}
        types = Counter()
        first = last = previous = right_crossing = None
        count = selected = 0
        for count, row in enumerate(rows, 1):
            if len(row) != len(header):
                raise ValueError(f"malformed row {count}")
            fields = dict(zip(header, row))
            if fields["Application"].casefold() != self.target["exe"].casefold():
                raise ValueError("executable mismatch")
            if int(fields["ProcessID"]) != metadata["pid"]:
                raise ValueError("PID mismatch")
            if "ProcessCreatedNs" in fields and int(fields["ProcessCreatedNs"]) != metadata["created_ns"]:
                raise ValueError("stale process")
            if "CaptureID" in fields and fields["CaptureID"] != metadata["id"]:
                raise ValueError("stale capture")
            if fields["SwapChainAddress"] != metadata["chain"]:
                raise ValueError("swap chain mismatch")
            t = float(fields[spec["clock"]])
            if not math.isfinite(t) or t < 0 or previous is not None and t <= previous:
                raise ValueError("duplicate or unordered timestamp")
            previous = t
            if not start <= t < end:
                if t >= end and right_crossing is None:
                    v = fields.get(COLUMNS["submitted"], "").strip()
                    right_crossing = float(v) if v not in ("", "NA", "N/A") else 0
                continue
            first = t if first is None else first
            last = t
            selected += 1
            if fields.get("FrameType"):
                types[fields["FrameType"]] += 1
            for basis, column in COLUMNS.items():
                raw = fields.get(column, "").strip()
                if raw in ("", "NA", "N/A"):
                    continue
                ms = float(raw)
                if not math.isfinite(ms) or ms < 0:
                    raise ValueError(f"invalid {column}")
                if ms > 0:
                    values[basis].append(ms)
        if count != metadata["rows"] or not selected:
            raise ValueError("truncated capture or empty window")
        checksum = digest.hexdigest()
        if metadata.get("sha256", checksum) != checksum:
            raise ValueError("stale capture checksum")
        method = metadata.get("p99_method", "legacy" if "raw" in metadata else "nearest_rank")
        if method not in ("nearest_rank", "legacy"):
            raise ValueError("unknown P99 method")
        metrics = {}
        for basis, column in COLUMNS.items():
            valid = values[basis]
            missing = selected - len(valid)
            reason = "missing_column" if column not in header else ("missing_intervals" if missing else None)
            metrics[basis] = _metrics(column, valid, missing, reason)
            # Original v1 observations used floor(0.99*n) as the zero-based index.
            if method == "legacy" and valid and len(valid) % 100 == 0:
                metrics[basis]["values"]["p99_ms"] = round(sorted(valid)[int(len(valid) * .99)], 2)
        # Application alone can describe both generated and rendered events in real traces.
        metrics["rendered"] = _metrics(None, [], selected, "unverified_frame_types")
        intervals = values["submitted"] or values["displayed"]
        if not intervals:
            raise ValueError("no valid frame times")
        tolerance = max(2.0, (end - start) * .005)
        # A long frame may legitimately cross a window boundary. Check the
        # adjacent interval rather than assuming any event outside covers it.
        right = intervals[-1] if right_crossing is None else right_crossing
        if not math.isfinite(right) or right < 0:
            right = 0
        if first - start > intervals[0] + tolerance or end - last > max(right, intervals[-1]) + tolerance:
            raise ValueError("incomplete window")
        span = last - first
        if len(values["submitted"]) == selected:
            # TimeInMs tracks submissions, not the display clock.
            if abs(sum(intervals[1:]) - span) > max(tolerance, max(intervals)):
                raise ValueError("capture gap or interval mismatch")
        # TimeInMs is the submission clock. Display latency can change across
        # endpoints, so use this only to reject gross display-span contradictions.
        display = values["displayed"]
        if not values["submitted"] and display:
            metrics["displayed"].update(valid=False, reason="no_comparable_submission_clock")
        elif len(display) == selected and abs(sum(display[1:]) - span) > max(tolerance, 2 * max(display)):
            metrics["displayed"].update(valid=False, reason="display_interval_mismatch")
        for key in COLUMNS:
            if metrics[key]["samples"] == 1:
                metrics[key].update(valid=False, reason="insufficient_samples")
        return dict(id=metadata["id"], arm=metadata["arm"], csv=metadata["csv"],
                    sha256=checksum, columns=header, rows=count, selected=selected,
                    window_ms=[start, end], frame_types=dict(types), units=UNITS.copy(),
                    metrics=metrics, errors=[])
