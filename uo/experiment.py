"""Replay a versioned offline plan. No game, system settings or live capture.

    uo experiment tests/data/replay.json
    uo experiment tests/data/replay.json --simulate
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import uuid
from pathlib import Path

from uo import bench
from uo.adapters import ImportAdapter, MemorySettings, verify_evidence
from uo.records import VERSION, Experiment, Goal, Plan, Verdict, dumps, loads, number, validate_plan
from uo.replay import CSVImport, display_tracking_gap


def _pair(a, b, basis):
    left, right = (r["metrics"][basis]["values"] for r in (a, b))
    return dict(a=a["id"], b=b["id"], changes={
        k: bench.delta(v, right[k]) for k, v in left.items()
        if v is not None and right[k] is not None
    })


def _check_limits(goal, run, unknown, breached, synthetic):
    stats = run["metrics"][goal["basis"]]["values"]
    evidence = run["evidence"]
    if goal.get("require_quality"):
        quality = evidence.get("quality")
        source = evidence.get("quality_source")
        if "quality_review" in evidence:
            from uo.quality import classify
            assessed = classify(evidence["quality_review"], round_id=None if synthetic else run["id"])
            quality = "fail" if quality == "fail" else assessed
            source = "player"
        if quality == "fail":
            breached.add("quality")
        elif quality != "pass" or (source not in ("player", "motion") and not (synthetic and source == "synthetic")):
            unknown.add("unknown_quality")
    if "max_latency_ms" in goal:
        lag = evidence.get("latency_ms")
        if (not number(lag) or lag < 0 or not evidence.get("latency_source")
                or not synthetic and (evidence.get("latency_round") != run["id"]
                                      or evidence["latency_source"].casefold() in ("synthetic", "sim"))):
            unknown.add("unknown_latency")
        elif lag > goal["max_latency_ms"]:
            breached.add("latency_ms")
    if "min_fps" in goal and stats["avg_fps"] < goal["min_fps"]:
        breached.add("avg_fps")
    if "min_low1_fps" in goal and stats["low1_fps"] < goal["min_low1_fps"]:
        breached.add("low1_fps")
    if "max_long_frames" in goal and stats["long_frames"] > goal["max_long_frames"]:
        breached.add("long_frames")


def evaluate(report: Experiment) -> Verdict:
    """Keep the natural noise estimate separate from both independent comparisons."""
    plan, runs = report["plan"], report["runs"]
    goal, target = plan["goal"], plan["target"]
    basis = goal["basis"]
    reasons = [f"{r['id']}: {error}" for r in runs for error in r["errors"]]
    out = dict(status="insufficient_evidence", threshold_pct=None, reasons=reasons, pairs=[])
    if report["status"] != "completed":
        reasons.append(report["status"])
    if set(goal) - Goal.__annotations__.keys():
        reasons.append("unsupported_goal")
    if target["frame_generation"] and not goal["allow_frame_generation"]:
        reasons.append("frame_generation_disallowed")
    if len({r["chain"] for r in runs}) > 1:
        reasons.append("chain_changed")
    if any(r["chain"].casefold() in ("unreported", "unknown") for r in runs):
        reasons.append("chain_unreported")
    if reasons:
        return out
    if len(runs) in (2, 6):
        aa = _pair(*runs[:2], basis)
        out["baseline"] = aa
        rates = [r["metrics"][basis]["values"]["avg_fps"] for r in runs[:2]]
        if min(rates) <= 0:
            reasons.append("zero_baseline")
            return out
        noise = round((max(rates) / min(rates) - 1) * 100, 2)
        out["threshold_pct"] = max(bench.NOISE_PCT, noise, goal.get("min_gain_pct", 0))
    if len(runs) < 4:
        reasons.append("missing_pairs")
        return out
    a1, b1, b2, a2 = runs[-4:]
    pairs = out["pairs"] = [_pair(a1, b1, basis), _pair(a2, b2, basis)]
    if out["threshold_pct"] is None:
        reasons.append("missing_AA")
    unknown, breached = set(), set()
    for r in (b1, b2):
        _check_limits(goal, r, unknown, breached, plan["capture"]["source"] == "synthetic")
    reasons.extend(sorted(unknown))
    gains = [p["changes"]["avg_fps"]["change_pct"] for p in pairs]
    if None in gains:
        reasons.append("zero_baseline")
    elif min(gains) < 0 < max(gains):
        reasons.append("inconsistent_pairs")
    out.update(breached=sorted(breached), unknown=sorted(unknown))
    if breached:
        out.update(status="regression", reasons=sorted(breached) + reasons)
    elif reasons:
        return out
    elif min(gains) > out["threshold_pct"]:
        out.update(status="benefit", reasons=["both_pairs_above_threshold"])
    elif max(gains) < -out["threshold_pct"]:
        out.update(status="regression", reasons=["both_pairs_below_threshold"])
    else:
        reasons.append("within_noise_or_inconclusive")
    return out


def _local(root: Path, relative: str) -> Path:
    # Keep manifest paths relative, including on Windows (no device paths or ADS).
    if Path(relative).anchor or ":" in relative or ".." in Path(relative).parts:
        raise ValueError("expected a workspace-relative file")
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("missing or external input")
    return path


def _preflight(plan, memory, authorized_scope):
    change = plan["change"]
    if not isinstance(memory, MemorySettings) or authorized_scope != change["key"]:
        return ["unauthorized"]
    caps = memory.capabilities(plan["target"])
    if (caps["scope"] != authorized_scope or caps["permission"] != "memory"
            or not all(caps[k] for k in ("readable", "writable", "verifiable", "restorable"))
            or caps["conflicts"] or caps["restart"] or caps["timing"] != "between_runs"
            or change["after"] not in caps["allowed"]):
        return ["unsupported_capability"]
    return memory.validate(change)


def _measure(root, importer, item, run, plan, digests):
    result = importer.load(_local(root, item["csv"]), item)
    if result["id"] != item["id"] or result["arm"] != item["arm"]:
        raise ValueError("capture identity mismatch")
    errors = run["errors"]
    errors.extend(result["errors"])
    run.update(result, errors=errors)
    if run["sha256"] in digests:
        errors.append("duplicate capture content")
    digests.add(run["sha256"])
    stream = run["metrics"][plan["goal"]["basis"]]
    cap = plan["target"]["fps_cap"]
    if display_tracking_gap(plan["capture"], run["metrics"]):
        errors.append("incomplete_display_tracking")
    if not stream["valid"] or stream["missing"]:
        errors.append(stream["reason"] or "missing primary metric")
    elif cap and stream["values"]["avg_fps"] >= 0.97 * cap:
        run["warnings"] = ["possible_frame_cap"]
        if stream["values"]["avg_fps"] > 1.03 * cap:
            errors.append("frame_cap_contradiction")
    if plan["capture"]["source"] != "synthetic" and item["evidence"].get("source") == "synthetic":
        errors.append("synthetic_evidence")
    if not run["verification"]["verified"]:
        errors.append("unverified setting")


def _recover(memory, target, snapshot, intent):
    try:
        restoration = memory.restore(snapshot, intent)
        if restoration["status"] == "restored" and memory.read(target) != snapshot:
            restoration["status"] = "verification_failed"
        return restoration
    except (Exception, KeyboardInterrupt) as exc:
        return dict(status="failed", error=str(exc))


def experiment(plan: Plan, root: Path, importer: ImportAdapter, *, memory: MemorySettings | None = None,
               authorized_scope=None, cancelled=lambda: False, checkpoint=lambda report: None,
               experiment_id=None) -> Experiment:
    """The only optional write target in phase 1 is a caller-authorized memory cell."""
    validate_plan(plan)
    target, spec, change = plan["target"], plan["capture"], plan["change"]
    report = dict(version=VERSION, kind="experiment", id=experiment_id or uuid.uuid4().hex,
                  mode="simulate" if memory is not None else "replay", plan=plan, runs=[],
                  status="running", retention_authorized=False, retained=False,
                  authorization=dict(scope=authorized_scope if memory is not None else None,
                                     permission="memory" if memory is not None else "read_only"),
                  verdict=dict(status="insufficient_evidence", reasons=["pending"], pairs=[], threshold_pct=None))
    root = root.resolve()
    ids, digests = set(), set()
    for item in plan["rounds"]:
        arm, evidence = item["arm"], item["evidence"]
        expected = change["before" if arm == "A" else "after"]
        errors = []
        run = dict(id=item["id"], arm=arm, csv=item["csv"], evidence=evidence, errors=errors,
                   pid=item["pid"], created_ns=item["created_ns"], chain=item["chain"],
                   verification=dict(requested=expected, verified=False), restoration=dict(status="not_needed"))
        report["runs"].append(run)
        intent = None
        try:
            if cancelled():
                raise InterruptedError
            if item["id"] in ids:
                raise ValueError("duplicate capture ID")
            ids.add(item["id"])
            if item.get("target", target) != target or item.get("capture", spec) != spec:
                raise ValueError("conditions mismatch")
            if memory is None or arm == "A":
                run["verification"] = verify_evidence(expected, evidence)
            if memory is not None:
                errors.extend(_preflight(plan, memory, authorized_scope))
                if errors:
                    report["status"] = "blocked"
                    break
                if arm == "B":
                    snapshot = run["snapshot"] = memory.snapshot(authorized_scope)
                    intent = run["intent"] = dict(scope=authorized_scope,
                                                  expected=dict(origin="simulation", value=expected))
                    run["restoration"] = dict(status="pending")
                    checkpoint(report)
                    receipt = run["receipt"] = memory.apply(change, snapshot)
                    checkpoint(report)
                    if receipt != intent or memory.read(target) != receipt["expected"]:
                        raise ValueError("readback mismatch")
                    run["verification"] = memory.verify(receipt, evidence)
            if cancelled():
                raise InterruptedError
            _measure(root, importer, item, run, plan, digests)
            if cancelled():
                raise InterruptedError
        except (InterruptedError, KeyboardInterrupt):
            report["status"] = "cancelled"
        except (OSError, ValueError, csv.Error, RuntimeError, OverflowError) as exc:
            errors.append(str(exc) or type(exc).__name__)
        finally:
            if intent is not None:
                run["restoration"] = _recover(memory, target, snapshot, intent)
                checkpoint(report)
        if run["restoration"]["status"] not in ("not_needed", "restored"):
            report["status"] = "recovery_required"
            break
        if report["status"] == "cancelled":
            break
        if errors and memory is not None:
            report["status"] = "stopped"
            break
    else:
        report["status"] = "completed"
    report["verdict"] = evaluate(report)
    return report


def replay(args):
    try:
        root = bench.WORKSPACE.resolve()
        manifest = _local(root, args.plan)
        plan = loads(manifest.read_text(encoding="utf-8-sig"))
        validate_plan(plan)
        change = plan["change"]
        memory = None
        if args.simulate:
            memory = MemorySettings(change["key"], change["before"], (change["before"], change["after"]))
        directory = root / "runs"
        if directory.resolve() != directory:
            raise ValueError("redirected runs directory")
        eid = uuid.uuid4().hex
        output = directory / eid
        output.mkdir(parents=True, exist_ok=False)

        def checkpoint(report):
            with (output / "journal.jsonl").open("a", encoding="utf-8") as log:
                log.write(json.dumps(report["runs"][-1], allow_nan=False) + "\n")
                log.flush()
                os.fsync(log.fileno())

        result = experiment(plan, manifest.parent, CSVImport(plan["target"], plan["capture"]),
                            memory=memory, authorized_scope=change["key"] if args.simulate else None,
                            checkpoint=checkpoint, experiment_id=eid)
        result["manifest"] = manifest.relative_to(root).as_posix()
        result["evaluation"] = "independent_offline"
        path = output / "experiment.json"
        with path.open("x", encoding="utf-8") as stream:
            stream.write(dumps(result))
        print(json.dumps(dict(report=path.relative_to(root).as_posix(), status=result["status"],
                              verdict=result["verdict"], retained=False), ensure_ascii=False))
        if args.strict and (result["status"] != "completed" or result["verdict"]["status"] == "insufficient_evidence"):
            bench.die("incomplete or inconclusive experiment, see saved report", 2)
    except (OSError, ValueError, OverflowError, KeyError, TypeError, csv.Error) as exc:
        bench.die(str(exc))


def register(sub):
    p = sub.add_parser("experiment", help="replay offline frame captures", description=__doc__,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("plan", help="plan JSON relative to the checkout")
    p.add_argument("--strict", action="store_true", help="exit 2 on incomplete or inconclusive results")
    p.add_argument("--simulate", action="store_true", help="exercise apply and restore in memory only")
    p.set_defaults(func=replay)
