"""Show or set a running game's priority and CPU affinity (lasts until the process exits).

    uo proc 12345                          # priority, affinity, threads, memory, the machine's cores
    uo proc 12345 --priority above         # idle | below | normal | above | high
    uo proc 12345 --affinity 0-7           # logical CPUs: "0-7", "0,2,4,6", "0-7,16-23"

When it helps: hybrid Intel CPUs (keep the game off E-cores when the scheduler misplaces it) and dual-CCD
X3D Ryzens (keep it on the V-Cache CCD). Measure with `uo bench` before and after: on most single-CCD,
non-hybrid CPUs neither knob changes anything. "realtime" is not offered: it can starve input and audio
threads and hang the machine. Ask the user before changing a process they are playing.
"""
from __future__ import annotations

import argparse
import re
import sys

from uo.bench import find_process

PRIORITIES = ["idle", "below", "normal", "above", "high"]


def parse_cpus(spec: str, count: int) -> list[int]:
    cpus: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not re.fullmatch(r"[0-9]+(?:-[0-9]+)?", part):
            raise ValueError("invalid CPU list")
        lo, _, hi = part.partition("-")
        a, b = int(lo), int(hi or lo)
        if a > b or b >= count:
            raise ValueError(f"CPU range {part} is outside 0-{count - 1}")
        cpus.update(range(a, b + 1))
    if not cpus:
        raise ValueError("empty CPU list")
    return sorted(cpus)


def _priority_value(name: str):
    import psutil
    if sys.platform == "win32":
        return {"idle": psutil.IDLE_PRIORITY_CLASS, "below": psutil.BELOW_NORMAL_PRIORITY_CLASS,
                "normal": psutil.NORMAL_PRIORITY_CLASS, "above": psutil.ABOVE_NORMAL_PRIORITY_CLASS,
                "high": psutil.HIGH_PRIORITY_CLASS}[name]
    return {"idle": 19, "below": 10, "normal": 0, "above": -5, "high": -10}[name]


def _priority_name(value) -> str:
    return next((n for n in PRIORITIES if _priority_value(n) == value), str(value))


def _change(target, priority, affinity, count):
    import psutil
    from uo.capture import identify
    cpus = parse_cpus(affinity, count) if affinity is not None else None
    nice = _priority_value(priority) if priority else None
    identity = identify(target)
    p = psutil.Process(identity.pid)
    if cpus is not None and not hasattr(p, "cpu_affinity"):
        raise ValueError("CPU affinity unavailable")
    old = p.nice()
    original = p.cpu_affinity() if cpus is not None else None
    changed = []
    try:
        if priority and nice != old:
            identity.check()
            if p.nice() != old:
                raise ValueError("priority changed")
            p.nice(nice)
            changed.append((p.nice, nice, old))
            if p.nice() != nice:
                raise ValueError("priority readback mismatch")
        if cpus is not None and cpus != original:
            identity.check()
            if p.cpu_affinity() != original:
                raise ValueError("affinity changed")
            p.cpu_affinity(cpus)
            changed.append((p.cpu_affinity, cpus, original))
            if sorted(p.cpu_affinity()) != cpus:
                raise ValueError("affinity readback mismatch")
        identity.check()
        return p
    except BaseException as exc:
        rollback = []
        for field, expected, before in reversed(changed):
            try:
                identity.check()
                if field() != expected:
                    raise ValueError("concurrent change")
                field(before)
                if field() != before:
                    raise ValueError("restore readback mismatch")
            except (ValueError, OSError, psutil.Error) as err:
                rollback.append(str(err))
        if rollback:
            raise ValueError(f"{exc}. Restore incomplete: {rollback}") from exc
        if changed:
            raise ValueError(f"{exc}. Prior changes restored") from exc
        raise


def main(args):
    import psutil
    count = psutil.cpu_count() or 1
    try:
        p = (_change(args.target, args.priority, args.affinity, count)
             if args.priority or args.affinity is not None else find_process(args.target))
    except (ValueError, OSError, psutil.Error) as e:
        sys.exit(f"uo: {e}")
    with p.oneshot():
        aff = p.cpu_affinity() if hasattr(p, "cpu_affinity") else None
        print(f"{p.name()} (PID {p.pid})")
        print(f"  priority:  {_priority_name(p.nice())}")
        print(f"  affinity:  {'all ' + str(count) if aff and len(aff) == count else aff}")
        print(f"  threads:   {p.num_threads()}")
        print(f"  memory:    {p.memory_info().rss >> 20} MB working set")
    print(f"  machine:   {psutil.cpu_count(logical=False)} cores / {count} logical CPUs")


def register(sub):
    p = sub.add_parser("proc", help="show or set a running game's priority and CPU affinity",
                       description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("target", help="PID or exe name")
    p.add_argument("--priority", choices=PRIORITIES)
    p.add_argument("--affinity", help='logical CPUs, e.g. "0-7" or "0-7,16-23"')
    p.set_defaults(func=main)
