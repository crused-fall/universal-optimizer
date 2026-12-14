"""Capture independent timed rounds from one running process.

    uo record Demo.exe --source presentmon --seconds 60 --rounds 2
    uo record 1234 --source capframex --seconds 60
    uo record Demo.exe --source presentmon --series tests/data/series.json

Observation is the default. A series asks the player to confirm each setting.
Never starts the game or CapFrameX, elevates, or changes game settings.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import psutil

from uo import bench
from uo.adapters import CaptureAdapter
from uo.capframex import CapFrameX
from uo.capture import PresentMon, Telemetry, identify, spec_for, write_new
from uo.experiment import _local, experiment
from uo.records import VERSION, dumps, loads, validate_plan
from uo.replay import CSVImport


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _save(path, doc):
    write_new(path, dumps(doc).encode("utf-8"))


def _confirm(index, arm, change):
    expected = change["before" if arm == "A" else "after"]
    print(f"Round {index} ({arm}). Set {change['key']} to {expected}. Return to the same scene.",
          file=sys.stderr)
    answer = input("Type the observed value only after confirming it in the running game, or Enter to cancel: ")
    if answer != expected:
        raise InterruptedError
    quality = "unknown"
    if arm == "B":
        quality = input("Motion quality versus A [pass/fail/unknown]: ").strip()
        if quality not in ("pass", "fail", "unknown"):
            quality = "unknown"
    return dict(readback=expected, runtime=expected, source="player", quality=quality, quality_source="player")


def series_plan(doc, spec, identity):
    if doc.get("kind") != "series" or type(doc.get("version")) is not int or doc["version"] != VERSION:
        raise ValueError("expected a version 1 series")
    if set(doc) != {"version", "kind", "target", "goal", "change"}:
        raise ValueError("series must contain only target, goal, change, version and kind")
    plan = dict(doc, kind="plan", capture=spec, rounds=[])
    # Validate settings and goals before waiting for a player or launching any collector.
    preview = dict(id="preview", arm="A", csv="preview.csv", pid=identity.pid,
                   created_ns=identity.created_ns, chain="preview", rows=1, evidence={})
    validate_plan(dict(plan, rounds=[preview]))
    if identity.exe.casefold() != plan["target"]["exe"].casefold():
        raise ValueError("series executable mismatch")
    return plan


def collect(directory: Path, adapter: CaptureAdapter, identity, seconds, rounds=1, *,
            delay=0, series=None, confirm=_confirm, scene="unspecified"):
    """One source per session. Save partial failures and never infer a change from ordinary play."""
    spec = spec_for(adapter.source, adapter.version, seconds)
    plan = series_plan(series, spec, identity) if series is not None else None
    order = "AAABBA" if plan else "-" * rounds
    report = dict(version=VERSION, kind="observation", id=directory.name, started=_utc(),
                  target=asdict(identity), scene=plan["target"]["scene"] if plan else scene,
                  capture=spec, status="running", runs=[], retained=False)
    # Exclusive journal guards against reusing an output directory.
    journal = directory / "events.jsonl"
    with journal.open("x", encoding="utf-8") as log:
        def event(stage, **fields):
            message = dict(time=_utc(), stage=stage, **fields)
            log.write(json.dumps(message, ensure_ascii=False, allow_nan=False) + "\n")
            log.flush()
            print(json.dumps(message, ensure_ascii=False), file=sys.stderr, flush=True)

        event("ready", folder=directory.name, source=adapter.source, rounds=len(order), pid=identity.pid)
        try:
            for index, arm in enumerate(order, 1):
                evidence = confirm(index, arm, plan["change"]) if plan else {}
                if delay:
                    time.sleep(delay)
                identity.check()
                with Telemetry() as telemetry:
                    started = _utc()
                    session = adapter.start_capture(identity, spec)
                    start = time.monotonic()
                    event("capturing", index=index, seconds=seconds)
                    measured = adapter.stop_capture(session)
                measured.update(arm=arm, started=started, finished=_utc(), evidence=evidence,
                                load=telemetry.summary(start, spec))
                if not measured["metrics"]["submitted"]["valid"]:
                    raise ValueError("no valid submissions")
                report["runs"].append(measured)
                _save(directory / f"round-{index}.json", measured)
                if plan:
                    plan["rounds"].append({k: measured[k] for k in
                                           ("id", "arm", "csv", "pid", "created_ns", "chain",
                                            "rows", "sha256", "evidence")})
                event("captured", index=index, fps=measured["metrics"]["submitted"]["values"]["avg_fps"])
            if plan:
                validate_plan(plan)
                _save(directory / "plan.json", plan)
                result = experiment(plan, directory, CSVImport(plan["target"], spec),
                                    experiment_id=directory.name)
                _save(directory / "experiment.json", result)
                report["comparison"] = "experiment.json"
            report["status"] = "completed"
        except (EOFError, InterruptedError, KeyboardInterrupt):
            report["status"] = "cancelled"
        except Exception as exc:
            report.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        finally:
            report["finished"] = _utc()
            _save(directory / "observation.json", report)
            event(report["status"], completed=len(report["runs"]), error=report.get("error"))
    return report


def record(args):
    try:
        if not 1 <= args.rounds <= 50 or not 0 <= args.delay <= 600 or not 1 <= args.port <= 65535:
            raise ValueError("invalid rounds, delay or port")
        if args.series and args.rounds != 1:
            raise ValueError("series determines its own round count")
        root = bench.WORKSPACE.resolve()
        series = None
        if args.series:
            series = loads(_local(root, args.series).read_text(encoding="utf-8-sig"))
        target = identify(args.target)
        parent = root / "runs"
        if parent.resolve() != parent:
            raise ValueError("redirected runs directory")
        directory = parent / uuid.uuid4().hex
        if args.source == "presentmon":
            adapter = PresentMon(directory)
            bench.presentmon_exe(str(bench.PM), bench.SHA256)
        else:
            adapter = CapFrameX(directory, root / args.captures, args.port)
        spec = spec_for(adapter.source, adapter.version, args.seconds)
        if series is not None:
            series_plan(series, spec, target)
        directory.mkdir(parents=True, exist_ok=False)
        result = collect(directory, adapter, target, args.seconds, args.rounds, delay=args.delay,
                         series=series, scene=args.scene)
        print(json.dumps(dict(status=result["status"], report=f"runs/{directory.name}/observation.json",
                              comparison=result.get("comparison"))))
        if result["status"] != "completed":
            raise SystemExit(2)
    except (psutil.Error, OSError, ValueError, OverflowError) as exc:
        bench.die(str(exc))


def register(sub):
    p = sub.add_parser("record", help="timed passive PresentMon or CapFrameX trials",
                       description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("target", help="rendering PID or unique executable name")
    p.add_argument("--source", choices=["presentmon", "capframex"], required=True)
    p.add_argument("--seconds", type=int, default=60, help="5..900 per trial, edges trimmed by one second")
    p.add_argument("--rounds", type=int, default=1, help="independent observations, no verdict")
    p.add_argument("--scene", default="unspecified")
    p.add_argument("--delay", type=int, default=0, help="warm-up seconds before each capture")
    p.add_argument("--series", help="workspace JSON for a player-confirmed AA/AB/BA series")
    p.add_argument("--port", type=int, default=61524, help="CapFrameX loopback MCP port")
    p.add_argument("--captures", default=".local/tools/cfx-lab-192/cfx/Portable/Captures",
                   help="workspace CapFrameX native JSON directory")
    p.set_defaults(func=record)
