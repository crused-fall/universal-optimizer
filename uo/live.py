"""Incremental PresentMon CSV and bounded, per-swap-chain frame statistics."""
from __future__ import annotations

import csv
import math
from collections import deque

from uo.bench import frame_stats

WINDOW = 15


class CSVLines:
    """Split the single-line PresentMon dialect without decoding partial UTF-8."""

    def __init__(self):
        self.pending = b""

    def feed(self, data: bytes):
        *lines, self.pending = (self.pending + data).split(b"\n")
        if len(self.pending) > 65536 or any(len(line) > 65536 for line in lines):
            raise ValueError("PresentMon 数据行过长")
        return lines


class Frames:
    def __init__(self, pid):
        self.pid = pid
        self.lines = CSVLines()
        self.fields = None
        self.chains = {}
        self.last = None
        self.count = 0

    def feed(self, data, now):
        """Pipe boundaries can split UTF-8 characters and CSV rows."""
        for line in self.lines.feed(data):
            row = next(csv.reader([line.decode("utf-8-sig", "replace").strip()]), [])
            if not row:
                continue
            if self.fields is None:
                self.fields = [row.index(k) for k in
                               ("ProcessID", "SwapChainAddress", "CPUStartQPCTimeInMs", "MsBetweenPresents")]
                continue
            try:
                pid, chain, stamp, interval = (row[i] for i in self.fields)
                t, ms = float(stamp) / 1000, float(interval)
                if int(pid) != self.pid or not math.isfinite(t) or not (0 < ms < math.inf):
                    continue
            except (IndexError, ValueError):
                continue
            if chain not in self.chains:
                if len(self.chains) >= 32:
                    del self.chains[min(self.chains, key=lambda k: self.chains[k][-1][0])]
                self.chains[chain] = deque(maxlen=32768)
            samples = self.chains[chain]
            if samples and t <= samples[-1][0]:
                continue
            samples.append((t, ms))
            self.last = now
            self.count += 1

    def snapshot(self, now):
        if self.last is None:
            return [], None, None
        # PresentMon's file writer batches rows. Compute against the newest frame
        # rather than shrinking the 1s sample every time the UI repaints.
        age = max(0, now - self.last)
        end = max((v[-1][0] for v in self.chains.values() if v), default=0)
        for key, samples in list(self.chains.items()):
            while samples and samples[0][0] < end - WINDOW:
                samples.popleft()
            if not samples:
                del self.chains[key]
        if not self.chains:
            return [], None, None
        # Prefer the busiest active swap chain. Never combine UI and game intervals.
        active = [v for v in self.chains.values() if end - v[-1][0] < 1]
        series = max(active, key=lambda v: (sum(t > end - 1 for t, _ in v), v[-1][0]))
        points = [(t - end, ms) for t, ms in series]
        # Allow a slow renderer time to fill the next pipe buffer. A single
        # unusually long frame must not keep the last reading alive indefinitely.
        batch = points[-60:]
        if age > min(8, max(2.5, .1 * sum(ms for _, ms in batch) / len(batch))):
            return [], None, None
        recent = [ms for t, ms in points if t > -1]
        fps = 1000 * len(recent) / sum(recent) if recent else None
        low = frame_stats([ms for _, ms in points])["low1_fps"] if fps and len(points) >= 100 else None
        return points, fps, low
