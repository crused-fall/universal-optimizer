"""Passive, process-bound acquisition for timed trials. No game hooks or elevation."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from itertools import chain
import statistics
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import psutil

from uo import bench
from uo.replay import CSVImport


@dataclass(frozen=True)
class Identity:
    pid: int
    created_ns: int
    exe: str

    def check(self):
        if identify(str(self.pid)) != self:
            raise ValueError("target exited or PID reused")


def identify(target: str) -> Identity:
    if target.isdecimal():
        pid = int(target)
    else:
        name = target.casefold().removesuffix(".exe")
        hits = [p.pid for p in psutil.process_iter(["name"])
                if (p.info["name"] or "").casefold().removesuffix(".exe") == name]
        if len(hits) != 1:
            raise ValueError(f"expected one process for {target}, found {len(hits)}")
        pid = hits[0]
    p = psutil.Process(pid)
    return Identity(pid, round(p.create_time() * 1e9), p.name())


def spec_for(source, version, seconds):
    if not 5 <= seconds <= 900:
        raise ValueError("duration must be 5..900 seconds")
    return dict(source=source, version=version, mode="timed", clock="TimeInMs",
                start_ms=1000, end_ms=(seconds - 1) * 1000)


def write_new(path, payload):
    with path.open("xb") as stream:
        stream.write(payload)


def normalize(directory, name, identity, spec, raw_path, rows):
    """Normalize timestamps only. Keep source bytes and let CSVImport validate the entire stream."""
    first = next(rows, None)
    if not first:
        raise ValueError("empty capture")
    origin = float(first["TimeInMs"])
    duration = spec["end_ms"] + 1000
    if not math.isfinite(origin) or origin < 0:
        raise ValueError("invalid clock origin")
    columns = ["Application", "ProcessID", "SwapChainAddress", "TimeInMs", "MsBetweenPresents",
               "MsBetweenDisplayChange", "FrameType", "ProcessCreatedNs", "CaptureID"]
    path = directory / (name + ".csv")
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, columns, extrasaction="ignore")
        writer.writeheader()
        for count, row in enumerate(chain([first], rows), 1):
            if None in row or any(value is None for value in row.values()):
                raise ValueError("truncated frame row")
            elapsed = float(row["TimeInMs"]) - origin
            writer.writerow(dict(row, TimeInMs=elapsed, ProcessCreatedNs=identity.created_ns, CaptureID=name))
    if not duration - 1000 <= elapsed <= duration + 1500:
        raise ValueError(f"unexpected capture duration: {elapsed:.1f} ms")
    meta = dict(id=name, arm="A", csv=path.name, pid=identity.pid, created_ns=identity.created_ns,
                chain=first["SwapChainAddress"], rows=count, evidence={})
    measured = CSVImport({"exe": identity.exe}, spec).load(path, meta)
    measured.update(meta, raw=raw_path.name, raw_sha256=hashlib.sha256(raw_path.read_bytes()).hexdigest(),
                    origin_ms=origin, duration_ms=round(elapsed, 3))
    return measured


def presentmon_rows(raw):
    text = bench.decode_csv(raw)
    if not text.endswith("\n"):
        raise ValueError("missing final newline")
    rows = csv.DictReader(io.StringIO(text), strict=True)
    header = rows.fieldnames or []
    required = {"Application", "ProcessID", "SwapChainAddress", "TimeInMs", "MsBetweenPresents"}
    if len(header) != len(set(header)) or not required.issubset(header):
        raise ValueError("invalid PresentMon header")
    yield from rows


class PresentMon:
    source = "PresentMon"
    version = "2.6.1"

    def __init__(self, directory):
        self.directory = directory

    def start_capture(self, target, spec):
        exe = bench.presentmon_exe(str(bench.PM), bench.SHA256)
        target.check()
        name = "pm_" + uuid.uuid4().hex
        raw = self.directory / (name + ".raw.csv")
        seconds = spec["end_ms"] // 1000 + 1
        args = [str(exe), "--process_id", str(target.pid), "--output_stdout", "--no_console_stats",
                "--track_frame_type", "--no_track_input", "--terminate_on_proc_exit",
                "--session_name", "uo_" + name, "--timed", str(seconds), "--terminate_after_timed"]
        with raw.open("xb") as out, raw.with_suffix(".stderr").open("xb") as err:
            proc = subprocess.Popen(args, cwd=exe.parent, stdout=out, stderr=err,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return proc, target, spec, seconds, name, raw

    def stop_capture(self, session):
        proc, target, spec, seconds, name, raw = session
        try:
            if proc.wait(timeout=seconds + 15):
                raise RuntimeError(f"PresentMon exited {proc.returncode}, see {raw.with_suffix('.stderr').name}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        target.check()
        return normalize(self.directory, name, target, spec, raw, presentmon_rows(raw.read_bytes()))


class Telemetry:
    """Separate system load from per-process frame timings. NVML is optional."""

    def __init__(self):
        self.done, self.samples = threading.Event(), []
        self.worker = None

    def put(self, event):
        kind, data = event
        if kind == "load":
            cpu, gpu, device = data
            self.samples.append((time.monotonic(), cpu, gpu, device))

    def __enter__(self):
        if sys.platform == "win32":
            from uo.monitor_win import utilization
            self.worker = threading.Thread(target=utilization, args=(self.done, self), daemon=True)
            self.worker.start()
        return self

    def __exit__(self, *args):
        self.done.set()
        if self.worker:
            self.worker.join(timeout=3)

    def summary(self, start, spec):
        samples = [(round(t - start, 3), cpu, gpu, device) for t, cpu, gpu, device in self.samples
                   if spec["start_ms"] <= (t - start) * 1000 < spec["end_ms"]]

        def avg(index):
            vals = [s[index] for s in samples if s[index] is not None]
            return round(statistics.mean(vals), 1) if vals else None

        return dict(system_cpu_pct=avg(1), nvml_gpu0_pct=avg(2), device=samples[0][3] if samples else None,
                    columns=["elapsed_s", "system_cpu_pct", "nvml_gpu0_pct"], samples=[s[:3] for s in samples])
