r"""Measure a running game (frame times, CPU, busiest thread, memory) and compare runs.

    .\bin\uo.cmd bench 12345 --seconds 60 --label before -o runs/before.json  # CPU and memory only
    .\bin\uo.cmd bench --from-csv runs/capture.csv -o runs/import.json
    .\bin\uo.cmd record 12345 --seconds 35 --rounds 2 --scene gameplay
    .\bin\uo.cmd compare runs/before.json runs/after.json [--json]

Live capture defaults to CPU and memory. For frame times, explicitly supply the PresentMon 2.x console
executable inside .local/tools and its independently verified SHA-256. ETW permissions may be required.
Alternatively import an existing CSV. Choose new output names, existing files are never replaced.

What the numbers mean:
  low1_fps / low01_fps  average FPS of the slowest 1% / 0.1% of frames (what stutter feels like)
  stutters_per_min      frames over twice the median frame time (and 5 ms over it)
  gpu_busy_ratio        median of paired GPU busy / frame times: ~1 = GPU-bound, low = CPU/engine-bound
  busiest_thread_pct    CPU of the single busiest thread: ~100 = one thread (usually the main or render
                        thread) is the wall, and more cores or a faster GPU won't help

Measure the same scene, same settings, same length, at least twice per side: single runs differ by a few
percent on their own, and compare marks changes up to 3% as noise.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import statistics
import subprocess
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

from uo.resources import WORKSPACE

FRAME_COLUMNS = ("MsBetweenPresents", "frametime")
GPU_COLUMNS = ("MsGPUBusy", "msGPUActive")
NOISE_PCT = 3.0
PM = WORKSPACE / ".local" / "tools" / "PresentMon-2.6.1-x64.exe"
SHA256 = "809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a"


def die(msg: str, code: int = 1):
    print(f"uo: {msg}", file=sys.stderr)
    sys.exit(code)


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if 0 < f < math.inf else None


def read_frames(text: str, metadata=None) -> tuple[list[float], list[float | None]]:
    """Frame times and GPU busy times (ms) from a PresentMon (1.x/2.x), CapFrameX or MangoHud CSV."""
    lines = text.lstrip("\ufeff").splitlines()
    for i, line in enumerate(lines):
        header = [h.strip() for h in next(csv.reader([line], skipinitialspace=True), [])]
        if any(c in header for c in FRAME_COLUMNS):
            break
    else:
        raise ValueError("no frame-time column (MsBetweenPresents or frametime) in the CSV")
    if len(header) != len(set(header)):
        raise ValueError("duplicate CSV column")
    rows = list(csv.DictReader(lines[i+1:], fieldnames=header, skipinitialspace=True, strict=True))
    if not rows:
        return [], []
    if any(None in row or None in row.values() for row in rows):
        raise ValueError("malformed CSV row")
    if len({(r.get("Application"), r.get("ProcessID")) for r in rows}) != 1:
        raise ValueError("multiple processes in CSV, export one PID")
    total = len(rows)
    if "SwapChainAddress" in rows[0]:
        top = Counter(r["SwapChainAddress"] for r in rows).most_common(1)[0][0]
        rows = [r for r in rows if r["SwapChainAddress"] == top]
    if metadata is not None:
        metadata.update(process=rows[0].get("Application"), pid=rows[0].get("ProcessID"),
                        chain=rows[0].get("SwapChainAddress"), other_chain_rows=total - len(rows))
    col = next(c for c in FRAME_COLUMNS if c in rows[0])
    gcol = next((c for c in GPU_COLUMNS if c in rows[0]), None)
    frames, gpu = [], []
    for row in rows:
        frame = _num(row.get(col))
        if frame is not None:
            frames.append(frame)
            if gcol:
                gpu.append(_num(row.get(gcol)))
    return frames, gpu


def frame_stats(frames: list[float], gpu: list[float] | None = None) -> dict:
    if not frames:
        return {}
    s = sorted(frames)
    n, total = len(s), sum(s)
    if (s[0] <= 0 or not math.isfinite(total) or not math.isfinite(60000 * n / total)
            or not math.isfinite(1000 / s[0])):
        raise ValueError("unrepresentable frame interval")

    def low(frac: float) -> float:
        worst = s[-max(1, int(n * frac)):]
        return round(1000 * len(worst) / sum(worst), 1)

    med = statistics.median(s)
    # ponytail: fixed 2x-median stutter rule; a perceptual model (e.g. CapFrameX's) if this misleads
    stutters = sum(1 for f in frames if f > 2 * med and f - med > 5)
    out = dict(frames=n, seconds=round(total / 1000, 1), avg_fps=round(1000 * n / total, 1),
               low1_fps=low(0.01), low01_fps=low(0.001), median_ms=round(med, 2),
               p99_ms=round(s[n - n // 100 - 1], 2), max_ms=round(s[-1], 2),
               stutters=stutters, stutters_per_min=round(stutters * 60000 / total, 1))
    if gpu and len(gpu) == len(frames):
        pairs = [(g, ms) for g, ms in zip(gpu, frames) if g is not None]
        out["gpu_coverage"] = round(len(pairs) / n, 3)
        if len(pairs) < max(30, .8 * n):
            return out
        ratio = statistics.median(g / ms for g, ms in pairs)
        if not math.isfinite(ratio):
            raise ValueError("unrepresentable GPU ratio")
        out["gpu_busy_ratio"] = round(ratio, 2)
        out["bound"] = "GPU" if ratio >= 0.9 else "CPU/engine" if ratio <= 0.75 else "mixed"
    return out


def find_process(target: str):
    import psutil
    if target.isdigit():
        try:
            return psutil.Process(int(target))
        except psutil.NoSuchProcess:
            die(f"no process with PID {target}")
    want = target.lower().removesuffix(".exe")
    found = [p for p in psutil.process_iter(["name", "memory_info"])
             if (p.info["name"] or "").lower().removesuffix(".exe") == want]
    if not found:
        die(f"no running process named {target}")
    found.sort(key=lambda p: p.info["memory_info"].rss if p.info["memory_info"] else 0, reverse=True)
    if len(found) > 1:
        print(f"uo: {len(found)} processes named {target}; measuring PID {found[0].pid} (most memory)", file=sys.stderr)
    return found[0]


def _thread_times(p) -> dict[int, float] | None:
    import psutil
    try:
        return {t.id: t.user_time + t.system_time for t in p.threads()}
    except (psutil.AccessDenied, psutil.NoSuchProcess):
        return None


def sample_process(p, seconds: float, interval: float = 0.5) -> dict:
    import psutil
    name = p.name()
    stopped = False
    cores = psutil.cpu_count() or 1
    t0 = _thread_times(p)
    p.cpu_percent(None)
    w0 = time.perf_counter()
    cpu, rss, private = [], [], []
    while time.perf_counter() - w0 < seconds:
        time.sleep(interval)
        try:
            percent = p.cpu_percent(None)
            mi = p.memory_info()
        except psutil.NoSuchProcess:
            stopped = True
            break
        cpu.append(percent)
        rss.append(mi.rss)
        private.append(getattr(mi, "private", 0))
    wall = time.perf_counter() - w0
    t1 = None if stopped else _thread_times(p)
    stopped = stopped or not p.is_running()
    mb = 1 << 20
    out = dict(pid=p.pid, name=name, sampled_s=round(wall, 1), cores=cores,
               termination="process_exited" if stopped else "completed",
               cpu_avg_cores=round(statistics.mean(cpu) / 100, 2) if cpu else None,
               cpu_avg_pct_of_machine=round(statistics.mean(cpu) / cores, 1) if cpu else None,
               rss_avg_mb=round(statistics.mean(rss) / mb) if rss else None,
               rss_peak_mb=round(max(rss) / mb) if rss else None)
    if any(private):
        out["private_peak_mb"] = round(max(private) / mb)
    if t0 is not None and t1 is not None and wall > 0:
        out["threads"] = len(t1)
        shared = [t1[i] - t0[i] for i in t0.keys() & t1.keys() if t1[i] >= t0[i]]
        if shared:
            out["busiest_thread_pct"] = round(max(shared) / wall * 100, 1)
    return out


def presentmon_exe(given: str | None, digest: str | None) -> Path | None:
    if given is None and digest is None:
        return None
    if not given or not digest:
        die("supply both --presentmon and --presentmon-sha256")
    exe = Path(given).resolve()
    if not exe.is_relative_to(WORKSPACE / ".local" / "tools") or exe.suffix.lower() != ".exe" or not exe.is_file():
        die("PresentMon must be a local .exe inside the workspace's .local/tools")
    if hashlib.sha256(exe.read_bytes()).hexdigest() != digest.lower():
        die("PresentMon SHA-256 mismatch")
    return exe


def decode_csv(raw: bytes) -> str:
    # PresentMon 2.6.1 emits UTF-16 with BOM when stdout is redirected on Windows.
    return raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")


def capture(p, seconds: float, exe: Path, csv_path: Path, report: dict):
    # Let Python own the file exclusively. PresentMon gets a handle, never a path to overwrite.
    command = [str(exe), "--process_id", str(p.pid), "--output_stdout", "--timed", str(math.ceil(seconds)),
               "--terminate_after_timed", "--no_console_stats", "--session_name", f"uo_{uuid.uuid4().hex}"]
    with csv_path.open("xb") as stream, subprocess.Popen(command, stdout=stream, cwd=exe.parent) as proc:
        try:
            report["process"] = sample_process(p, seconds)
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            report["notes"].append("PresentMon timed out")
            return
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    if proc.returncode:
        report["notes"].append(f"PresentMon exited with code {proc.returncode}, check ETW permissions")
        return
    try:
        frames, gpu = read_frames(decode_csv(csv_path.read_bytes()), report.setdefault("selection", {}))
    except (ValueError, csv.Error) as exc:
        report["notes"].append(str(exc))
    else:
        report.update(frames=frame_stats(frames, gpu), frames_csv=str(csv_path))


def bench(args):
    import psutil
    try:
        _bench(args)
    except (ValueError, OSError, csv.Error, OverflowError, psutil.Error) as exc:
        die(str(exc))


def _bench(args):
    out = Path(args.out)
    if out.exists() or out.is_symlink():
        die(f"output already exists: {out}")
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        die("--seconds must be positive and finite")
    report = dict(label=args.label or out.stem, when=time.strftime("%Y-%m-%d %H:%M:%S"), notes=[])
    report["scene"] = (args.scene or "").strip() or "unspecified"
    report["method"] = "csv" if args.from_csv else ("presentmon" if args.presentmon else "cpu")
    if args.from_csv:
        if args.presentmon or args.presentmon_sha256:
            die("--from-csv cannot be combined with PresentMon options")
        try:
            frames, gpu = read_frames(decode_csv(Path(args.from_csv).read_bytes()), report.setdefault("selection", {}))
            if not frames:
                die("CSV has no valid frame times")
        except (ValueError, OSError, csv.Error) as exc:
            die(str(exc))
        report.update(source=str(args.from_csv), frames=frame_stats(frames, gpu))
    else:
        if not args.target:
            die("give a PID or exe name, or --from-csv")
        p = find_process(args.target)
        pm = presentmon_exe(args.presentmon, args.presentmon_sha256)
        print(f"uo: measuring {p.name()} (PID {p.pid}) for {args.seconds:g}s; keep the game in the same scene",
              file=sys.stderr)
        if pm:
            if out.suffix.lower() == ".csv":
                die("use a different extension for the JSON output")
            try:
                capture(p, args.seconds, pm, out.with_suffix(".csv"), report)
            except OSError as exc:
                die(f"capture failed: {exc}")
        else:
            report["notes"].append("PresentMon disabled: CPU and memory only")
            report["process"] = sample_process(p, args.seconds)
    if not report.get("frames"):
        report["notes"].append("no frames captured")
    partial = report.get("process", {}).get("termination") == "process_exited"
    if partial:
        report["notes"].append("target exited during sampling, partial measurements only")
    payload = json.dumps(report, indent=2, allow_nan=False)
    try:
        with out.open("x", encoding="utf-8") as stream:
            stream.write(payload)
    except OSError as exc:
        die(f"cannot create report: {exc}")
    print(format_run(report))
    print(f"-> {out}")
    if args.strict and (partial or not report.get("frames")):
        die("incomplete frame benchmark, see saved report", 2)


def format_run(r: dict) -> str:
    lines = [f"{r['label']}  ({r['when']})"]
    f, p = r.get("frames") or {}, r.get("process") or {}
    if f:
        lines.append(f"  frames:  {f['avg_fps']} avg FPS, 1% low {f['low1_fps']}, 0.1% low {f['low01_fps']}, "
                     f"p99 {f['p99_ms']} ms, {f['stutters_per_min']} stutters/min over {f['seconds']}s")
        if "bound" in f:
            lines.append(f"  bound:   {f['bound']} (GPU busy {f['gpu_busy_ratio']:.0%} of the frame)")
    if p:
        lines.append(f"  cpu:     {p['cpu_avg_cores']} cores avg ({p['cpu_avg_pct_of_machine']}% of {p['cores']})"
                     + (f", busiest thread {p['busiest_thread_pct']}% of {p['threads']}" if "busiest_thread_pct" in p else ""))
        lines.append(f"  memory:  {p['rss_avg_mb']} MB working set avg, {p['rss_peak_mb']} MB peak"
                     + (f", {p['private_peak_mb']} MB private peak" if "private_peak_mb" in p else ""))
        if p.get("busiest_thread_pct", 0) >= 90:
            lines.append("  hint:    a busy thread warrants profiling before attributing a CPU bottleneck")
    for n in r.get("notes", []):
        lines.append(f"  note:    {n}")
    return "\n".join(lines)


METRICS = [  # (path, label, +1 = higher is better)
    ("frames.avg_fps", "avg FPS", +1),
    ("frames.low1_fps", "1% low FPS", +1),
    ("frames.low01_fps", "0.1% low FPS", +1),
    ("frames.p99_ms", "p99 frame time ms", -1),
    ("frames.stutters_per_min", "stutters/min", -1),
    ("frames.gpu_busy_ratio", "GPU busy ratio", 0),
    ("process.cpu_avg_cores", "CPU cores used", 0),
    ("process.busiest_thread_pct", "busiest thread %", 0),
    ("process.rss_peak_mb", "working set peak MB", 0),
    ("process.private_peak_mb", "private bytes peak MB", 0),
]


def _get(d: dict, path: str):
    for k in path.split("."):
        d = d.get(k) if isinstance(d, dict) else None
    return d


def delta(x: float, y: float) -> dict:
    # Remove floating-point residue before strict comparisons to decimal thresholds.
    if type(x) not in (float, int) or type(y) not in (float, int):
        raise ValueError("non-numeric measurement")
    absolute = y - x
    pct = absolute * 100 / x if x else None
    if not math.isfinite(absolute) or (pct is not None and not math.isfinite(pct)):
        raise ValueError("non-finite measurement change")
    return dict(absolute=round(absolute, 9), change_pct=round(pct, 9) if x else None)


def compare_runs(a: dict, b: dict) -> list[dict]:
    rows = []
    warnings = []
    for key in ("scene", "method", "process.name", "selection.process"):
        x, y = _get(a, key), _get(b, key)
        if x and y and x != y:
            warnings.append(f"different {key}")
    if any(_get(r, "process.termination") == "process_exited" for r in (a, b)):
        warnings.append("partial sample")
    for path, label, sign in METRICS:
        x, y = _get(a, path), _get(b, path)
        if x is None or y is None:
            continue
        pct = delta(x, y)["change_pct"]
        descriptive = bool(warnings) or not sign
        verdict = "~" if (pct is None or abs(pct) <= NOISE_PCT or descriptive) else (
            "better" if pct * sign > 0 else "worse")
        rows.append(dict(metric=label, before=x, after=y, absolute=y-x, change_pct=pct,
                         direction="up" if y > x else ("down" if y < x else "same"),
                         verdict=verdict, warnings=warnings))
    return rows


def compare(args):
    from uo.records import strict_json
    try:
        a, b = (strict_json(Path(f).read_text(encoding="utf-8-sig")) for f in (args.before, args.after))
        if not isinstance(a, dict) or not isinstance(b, dict):
            raise ValueError("expected two benchmark reports")
        rows = compare_runs(a, b)
    except (OSError, ValueError, OverflowError) as exc:
        die(str(exc))
    for warning in (rows[0]["warnings"] if rows else []):
        print(f"uo: {warning}, descriptive changes only", file=sys.stderr)
    if args.json:
        print(json.dumps(rows, indent=2, allow_nan=False))
        return
    print(f"{a.get('label')} -> {b.get('label')}")
    for r in rows:
        change = f"{r['change_pct']:+7.2f}%" if r["change_pct"] is not None else f"{r['absolute']:+g} abs"
        print(f"  {r['metric']:<24} {r['before']:>9} -> {r['after']:<9} {change}  {r['verdict']}")
    if not rows:
        print("  nothing comparable: both runs need frames or process data")


def register(sub):
    p = sub.add_parser("bench", help="measure a running game: frame times, CPU, busiest thread, memory",
                       description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("target", nargs="?", help="PID or exe name of the running game")
    p.add_argument("-o", "--out", required=True, help="JSON to write (the PresentMon CSV goes next to it)")
    p.add_argument("--seconds", type=float, default=60)
    p.add_argument("--strict", action="store_true", help="exit 2 if the sample is partial or has no frames")
    p.add_argument("--scene", help="route or scene label for comparison")
    p.add_argument("--label", help="name shown by compare (default: the file name)")
    p.add_argument("--presentmon", help="explicit path to a PresentMon console exe inside .local/tools")
    p.add_argument("--presentmon-sha256", help="expected SHA-256 from a trusted source")
    p.add_argument("--from-csv", help="read frames from an existing capture instead of measuring")
    p.set_defaults(func=bench)

    c = sub.add_parser("compare", help="before/after table of two `uo bench` runs")
    c.add_argument("before")
    c.add_argument("after")
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=compare)
