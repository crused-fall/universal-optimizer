"""Inspect compatibility and propose one measurable experiment from a recorded baseline.

    uo decision library --game helldivers2.exe
    uo decision analyze <observation-id>
    uo decision plan <observation-id> --fps 60 --min-low 30
    uo decision learn <trial-id> --observation <observation-id>
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import re
import time
import uuid

from uo import bench
from uo.resources import resource
from uo.experiment import _local, experiment
from uo.limits import LIMITS, TARGET
from uo.records import VERSION, dumps, loads, number, scene_label, strict_json
from uo.replay import CSVImport, display_tracking_gap
from uo.settings import _id, _load, _ns, _observation, _safe


def root():
    return _safe(bench.WORKSPACE.resolve() / "runs")


def _match(entry, build, driver, hardware, scope):
    query = dict(build=build, driver=driver, hardware=hardware, scope=scope)
    missing = [k for k, v in query.items() if not v or not entry.get(k)]
    mismatch = [k for k, v in query.items() if v and entry.get(k) and entry[k].casefold() != v.casefold()]
    return dict(entry, unknown=missing, mismatch=mismatch,
                match="different" if mismatch else ("partial" if missing else "exact"))


def library(game="", build="", driver="", hardware="", scope=""):
    """Match all supplied dimensions independently. Missing evidence cannot be a match."""
    path = resource("knowledge/compatibility.json")
    catalog = strict_json(path.read_text(encoding="utf8"))
    if catalog["version"] != VERSION:
        raise ValueError("unsupported compatibility index")
    rows = []
    for entry in catalog["entries"]:
        if game and game.casefold() not in (entry["game"].casefold(), entry["exe"].casefold()):
            continue
        rows.append(_match(entry, build, driver, hardware, scope))
    return dict(version=VERSION, entries=rows)


def discover(game=""):
    import psutil

    entries = library(game)["entries"]
    grouped = {e["exe"].lower(): [] for e in entries}
    for proc in psutil.process_iter(["name", "create_time"]):
        name = (proc.info["name"] or "").lower()
        if name in grouped and proc.info["create_time"]:
            grouped[name].append(dict(pid=proc.pid, created_ns=round(proc.info["create_time"] * 1e9)))
    return dict(games=[dict(game=e["game"], exe=e["exe"], processes=grouped[e["exe"].lower()])
                       for e in entries], scope="catalog_and_processes")


def capabilities(game):
    entries = library(game)["entries"]
    if len(entries) != 1:
        raise ValueError("unknown or ambiguous game")
    exe = entries[0]["exe"]
    hd2 = exe.casefold() == TARGET["exe"]
    from uo.graphics import EXE, PROFILES
    return dict(exe=exe, capture=["PresentMon", "CapFrameX"], basis=["submitted", "displayed"],
                requestable_basis=["submitted", "displayed", "rendered"],
                basis_limits=dict(rendered="unverified_frame_types", displayed="requires_display_tracking"),
                supported_limits=["game", "nvapi"] if hd2 else [], allowed_fps=list(LIMITS) if hd2 else [],
                graphics_profiles=list(PROFILES) if exe.casefold() == EXE.casefold() else [],
                graphics_policy="local_cli_only" if exe.casefold() == EXE.casefold() else "not_supported",
                preflight_required=True, permission="local_operator", game_closed_for_write=True,
                external_changes_by_default=False, limitations=entries[0]["limits"])


def _rounds(record_id):
    folder = _safe(root() / _id(record_id))
    report = loads(_safe(folder / "observation.json").read_text(encoding="utf8"))
    return validate_observation(folder, report)


def validate_observation(folder, report):
    """Use the same provenance checks before the first verdict and on every replay."""
    from uo.capture import check_source
    record_id = folder.name
    if (report.get("version") != VERSION or report["kind"] != "observation" or report["id"] != record_id
            or report["status"] != "completed" or not report["runs"]):
        raise ValueError("incomplete observation")
    spec, target = report["capture"], report["target"]
    if spec["source"] not in ("PresentMon", "CapFrameX") or not re.fullmatch(
            r"[^/\\:\x00-\x1f]{1,180}\.exe", target["exe"], re.I):
        raise ValueError("invalid observation target or collector")
    seen = set()
    importer = CSVImport(target, spec)
    previous = _ns(report["started"])
    if not 0 < target["created_ns"] <= previous < _ns(report["finished"]) <= time.time_ns() or not 0 < target["pid"]:
        raise ValueError("invalid process")
    for item in report["runs"]:
        if (any(item[k] != target[k] for k in ("pid", "created_ns")) or item["errors"]
                or not previous <= _ns(item["started"]) < _ns(item["finished"]) <= _ns(report["finished"])
                or _ns(item["finished"]) - _ns(item["started"]) < spec["end_ms"] * 10**6
                or not item["chain"]):
            raise ValueError("invalid process, chain or time range")
        previous = _ns(item["finished"])
        evidence = item["evidence"]
        if "latency_ms" in evidence and evidence.get("latency_window") != [item["started"], item["finished"]]:
            raise ValueError("latency evidence outside the recorded window")
        for field, suffix in (("raw", "raw_sha256"), ("csv", "sha256")):
            name = item[field]
            if not re.fullmatch(r"[a-zA-Z0-9_-]+(?:\.raw)?\.(?:csv|json)", name):
                raise ValueError("invalid frame filename")
            path = _safe(folder / name)
            payload = path.read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            if digest != item.get(suffix) or digest in seen:
                raise ValueError("checksum mismatch or repeated capture")
            seen.add(digest)
            if field == "raw":
                check_source(payload, target, spec, item)
        result = importer.parse([payload], item)
        if result["metrics"] != item["metrics"]:
            raise ValueError("edited summary")
    return report


def _gpu_mean(item, spec):
    load = item.get("load", {})
    samples = load.get("samples") or []
    seconds = (spec["end_ms"] - spec["start_ms"]) / 1000
    delay = load.get("startup_s")
    error = load.get("uncertainty_s")
    if (load.get("clock") != "first_frame_midpoint" or not number(error)
            or not 0 <= error <= min(.5, seconds * .05)
            or load.get("first_frame_offset_s") != [0, error * 2]
            or not load.get("device") or not number(delay) or not 0 <= delay <= min(.5, seconds * .05)
            or not samples or not all(isinstance(x, list) and len(x) == 3 for x in samples)):
        return None
    points = [(t, v) for t, _, v in samples if number(t) and number(v) and 0 <= v <= 100
              and spec["start_ms"] <= t*1000 < spec["end_ms"]]
    if (len(points) < seconds * 1.6 or any(t >= u or u-t > 1.25 for (t, _), (u, _) in zip(points, points[1:]))
            or points[-1][0] - points[0][0] < seconds * .7):
        return None
    avg = round(sum(v for _, v in points) / len(points), 1)
    return avg if avg == load.get("nvml_gpu0_pct") else None


def analyze(record_id, basis="submitted"):
    if basis not in ("submitted", "displayed", "rendered"):
        raise ValueError("unknown frame basis")
    report = _rounds(record_id)
    rows = report["runs"]
    samples = [r["metrics"][basis] for r in rows]
    missing = [r["reason"] or "missing_intervals" for r in samples if not r["valid"] or r["missing"]]
    if any(display_tracking_gap(report["capture"], r["metrics"]) for r in rows):
        missing.append("incomplete_display_tracking")
    if len(samples) < 2:
        missing.append("need_repeat")
    if scene_label(report["scene"]) == "unspecified":
        missing.append("unknown_scene")
    if len({r["chain"] for r in rows}) > 1:
        missing.append("chain_changed")
    if any(r["chain"].casefold() in ("unknown", "unreported") for r in rows):
        missing.append("chain_unreported")
    if any(r.get("arm") not in ("-", "A") for r in rows):
        missing.append("mixed_conditions")
    fps = [s["values"]["avg_fps"] for s in samples]
    spread = None
    if not missing and min(fps) > 0:
        spread = round(100 * (max(fps) / min(fps) - 1), 2)
    gpu = [_gpu_mean(r, report["capture"]) for r in rows]
    gpu_busy = (len({r.get("load", {}).get("device") for r in rows}) == 1
                and all(number(v) and 95 <= v <= 100 for v in gpu))
    return dict(version=VERSION, id=record_id, exe=report["target"]["exe"],
                source=report["capture"]["source"], mode=report["capture"]["mode"],
                scene=scene_label(report["scene"]), basis=basis, fps=fps,
                low1=[s["values"]["low1_fps"] for s in samples],
                p99_ms=[s["values"]["p99_ms"] for s in samples],
                long_frames=[s["values"]["long_frames"] for s in samples],
                spread_pct=spread, reasons=sorted(set(missing)), gpu0_pct=gpu,
                load_hint="high_device_load" if gpu_busy else "inconclusive",
                status="insufficient_evidence" if missing else "observed")


def propose(record_id, fps, min_low=0, basis="submitted", *, build="", driver="", hardware="",
            scope="", min_gain_pct=0, require_quality=True, max_latency_ms=None, cap=None):
    if (not all(number(x) and x >= 0 for x in (fps, min_low, min_gain_pct)) or not 0 < fps <= 1000
            or min_low > fps or type(require_quality) is not bool
            or any(v is not None and (not number(v) or v <= 0) for v in (max_latency_ms, cap))):
        raise ValueError("invalid performance goal")
    obs = analyze(record_id, basis)
    knowledge = library(obs["exe"], build, driver, hardware, scope)["entries"]
    goal = dict(min_fps=fps, min_low1_fps=min_low, basis=basis, require_quality=require_quality,
                min_gain_pct=min_gain_pct)
    if max_latency_ms is not None:
        goal["max_latency_ms"] = max_latency_ms
    plan = dict(version=VERSION, kind="proposal", baseline=obs, goal=goal, compatibility=knowledge,
                status="insufficient_evidence", change=None, retained=False,
                order=["A", "A", "A", "B", "B", "A"], permission="player_only",
                stop=["runtime_mismatch", "different_scene", "missing_required_evidence", "regression"],
                reasons=obs["reasons"].copy(), threshold_pct=None)
    plan["constraints"] = dict(
        min_fps="unknown" if obs["reasons"] else ("met" if min(obs["fps"]) >= fps else "missed"),
        min_low1_fps="unknown" if obs["reasons"] else ("met" if min(obs["low1"]) >= min_low else "missed"),
        max_latency_ms="unknown" if max_latency_ms is not None else "not_requested",
        require_quality="candidate_only" if require_quality else "not_requested",
        min_gain_pct="candidate_only")
    if obs["reasons"]:
        return plan
    plan["threshold_pct"] = max(bench.NOISE_PCT, obs["spread_pct"], min_gain_pct)
    plan["cap"] = cap
    if cap is not None and (fps > cap or max(obs["fps"]) > cap * 1.03):
        plan.update(reasons=["frame_cap_confounds_target"])
        return plan
    if min(obs["fps"]) >= fps and min(obs["low1"]) >= min_low:
        if max_latency_ms is not None:
            plan.update(reasons=["unknown_latency"], fps_goal_met=True)
        else:
            plan.update(status="goal_met", reasons=["no_change_needed"], fps_goal_met=True,
                        candidate_only_constraints=["require_quality", "min_gain_pct"])
        return plan
    if obs["load_hint"] == "high_device_load":
        key, effect, cost = "render_scale", "reduce_pixel_work", "possible_detail_loss"
    elif min(obs["low1"]) < min_low:
        key, effect, cost = "effects_quality", "test_long_frame_reduction", "reduced_effect_detail"
    else:
        key, effect, cost = "shadow_quality", "test_frame_cost", "reduced_shadow_detail"
    plan.update(status="candidate", change=dict(key=key, before="confirm_current", after="one_step_lower"),
                expected=effect, tradeoff=cost, requires=["confirm_option_in_game", "same_route", "verify_in_game"],
                reasons=["hypothesis_only", "baseline_below_goal"])
    if require_quality:
        plan["requires"].append("matched_views_and_motion_review")
    if max_latency_ms is not None:
        plan["requires"].append("measured_latency")
    return plan


def series(proposal, template):
    """Bind a player-confirmed pair of concrete values to the proposed test."""
    from uo.capture import Identity, spec_for
    from uo.record import series_plan
    if proposal["status"] != "candidate":
        raise ValueError("no eligible candidate")
    target, change = template["target"], template["change"]
    obs = proposal["baseline"]
    if (template["kind"] != "series" or target["exe"].casefold() != obs["exe"].casefold()
            or change["key"] != proposal["change"]["key"]
            or change["before"] == "confirm_current" or change["after"] == "one_step_lower"):
        raise ValueError("expected a matching game, option and concrete player-confirmed values")
    if obs.get("scene", target["scene"]).strip() != target["scene"].strip():
        raise ValueError("scene differs from baseline")
    cap = target.get("fps_cap")
    if ((cap is not None and proposal["goal"]["min_fps"] > cap)
            or proposal.get("cap") is not None and cap != proposal["cap"]):
        raise ValueError("incompatible frame cap")
    levels = ["off", "very low", "low", "medium", "high", "very high", "ultra", "extreme"]
    a, b = (change[k].strip().lower().rstrip("%") for k in ("before", "after"))
    if a in levels and b in levels:
        lower = levels.index(b) < levels.index(a)
    else:
        try:
            lower = 0 <= float(b) < float(a) < float("inf")
        except ValueError:
            lower = False
    if not lower:
        raise ValueError("expected a recognized reduction in quality or scale")
    goal = dict(proposal["goal"], min_gain_pct=proposal["threshold_pct"],
                allow_frame_generation=template["goal"]["allow_frame_generation"])
    if target["frame_generation"] and not goal["allow_frame_generation"]:
        raise ValueError("incompatible frame generation policy")
    doc = dict(template, goal=goal)
    if obs.get("id"):
        doc["baseline_id"] = obs["id"]
        doc["capture_mode"] = obs.get("mode", "timed")
        doc.pop("series_sha256", None)
        doc["series_sha256"] = hashlib.sha256(dumps(doc).encode()).hexdigest()
    series_plan(doc, spec_for(obs.get("source", "PresentMon"), "2.6.1", 35, obs.get("mode", "timed")),
                Identity(1, 1, obs["exe"]))
    return doc


def replay(record_id):
    """Recompute a bundled demo or a saved phase-two series, never execute a supplied plan."""
    demo = record_id == "demo"
    if demo:
        path = resource("tests/data/replay.json")
        folder = path.parent
    else:
        folder = _safe(root() / _id(record_id))
        path = _safe(folder / "plan.json")
        report = _rounds(record_id)
    plan = loads(path.read_text(encoding="utf8"))
    if not demo:
        if not report.get("plan_sha256") or report["plan_sha256"] != hashlib.sha256(dumps(plan).encode()).hexdigest():
            raise ValueError("plan changed or legacy plan unbound, use offline experiment for a separate evaluation")
        if (plan["target"]["exe"].casefold() != report["target"]["exe"].casefold()
                or plan["capture"] != report["capture"] or plan["target"]["scene"] != report["scene"]
                or len(plan["rounds"]) != len(report["runs"])):
            raise ValueError("series does not match observation")
        for r, recorded in zip(plan["rounds"], report["runs"]):
            if any(r.get(k) != recorded[k] for k in ("id", "arm", "csv", "sha256", "pid", "created_ns",
                                                     "chain", "rows", "evidence")):
                raise ValueError("series round provenance mismatch")
    result = experiment(plan, folder, CSVImport(plan["target"], plan["capture"]), experiment_id=record_id)
    return dict(id=record_id, status=result["status"], verdict=result["verdict"],
                retained=False, synthetic=demo, mode="replay")


def learn(trial_id, observation):
    """Index only the evidence for a previously verified and restored local trial."""
    folder = _safe(root() / _id(trial_id))
    obs = _observation(root(), _id(observation))
    receipt = _load(folder / "receipt.json")
    restore = _load(folder / "restoration.json")
    result = _load(folder / f"verification-{observation}.json")
    intent = _load(folder / "intent.json")
    request = intent["plan"]["change"]
    baseline = _observation(root(), result["baseline"]["id"])
    if (not all(o["id"] == trial_id for o in (receipt, restore, intent, result))
            or restore["status"] != "restored" or result["status"] != "consistent"
            or not result["verified"] or result["observation"]["hashes"] != obs["hashes"]
            or result["baseline"]["hashes"] != baseline["hashes"]
            or request["after"] != result["requested"] or request["key"] not in ("game", "nvapi")
            or receipt["expected"] != intent["receipt"]["expected"]
            or not baseline["end"] <= intent["created_ns"] <= receipt["applied_ns"] <= obs["created"]
            or not obs["end"] <= restore["finished_ns"] or obs["scene"] != baseline["scene"]):
        raise ValueError("incomplete trial chain")
    entry = dict(version=VERSION, id=trial_id, exe=TARGET["exe"], observation=observation,
                 scene=obs["scene"], fps=obs["fps"], scope="single_trial", change=request,
                 dimensions=dict(scope=obs["scene"]),
                 evidence="cap_consistent_and_restored", benefit="unknown")
    path = _safe(folder / "finding.json")
    if not path.exists():
        with path.open("x", encoding="utf8") as stream:
            stream.write(dumps(entry))
    else:
        saved = _load(path)
        if saved != entry and saved != {k: v for k, v in entry.items() if k != "dimensions"}:
            raise ValueError("different finding already indexed")
        return saved
    return entry


def findings(game="", build="", driver="", hardware="", scope=""):
    if game and not any(e["exe"] == TARGET["exe"] for e in library(game)["entries"]):
        return []
    results = []
    for path in root().glob("*/finding.json"):
        if re.fullmatch("[0-9a-f]{32}", path.parent.name):
            row = _load(path)
            if row.get("exe") == TARGET["exe"] and row.get("id") == path.parent.name:
                public = {k: row[k] for k in ("id", "exe", "scene", "fps", "change", "evidence", "benefit")}
                # A free-form scene label is not a verified build, driver or hardware scope.
                dims = row.get("dimensions", {})
                public.update({k: dims.get(k) for k in ("build", "driver", "hardware", "scope")})
                results.append(_match(public, build, driver, hardware, scope))
    return results


def command(args):
    try:
        if args.action == "analyze":
            result = analyze(args.id, args.basis)
        elif args.action == "plan":
            result = propose(args.id, args.fps, args.min_low, args.basis, build=args.build,
                             driver=args.driver, hardware=args.hardware, scope=args.scope,
                             min_gain_pct=args.min_gain, max_latency_ms=args.max_latency, cap=args.cap)
            if args.series_template:
                source = _local(bench.WORKSPACE.resolve(), args.series_template)
                doc = series(result, loads(source.read_text(encoding="utf-8-sig")))
                folder = root() / uuid.uuid4().hex
                folder.mkdir()
                with (folder / "series.json").open("x", encoding="utf8") as stream:
                    stream.write(dumps(doc))
                result["series"] = f"runs/{folder.name}/series.json"
        elif args.action == "library":
            result = library(args.game, args.build, args.driver, args.hardware, args.scope)
            result["local"] = findings(args.game, args.build, args.driver, args.hardware, args.scope)
        else:
            result = learn(args.id, args.observation)
        print(dumps(result), end="")
    except (OSError, ValueError, KeyError, OverflowError, TypeError, IndexError, csv.Error) as exc:
        bench.die(str(exc))


def register(sub):
    p = sub.add_parser("decision", help="evaluate a baseline and propose one change",
                       description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = p.add_subparsers(dest="action", required=True)
    kb = actions.add_parser("library")
    kb.add_argument("--game", default="")
    plan = actions.add_parser("plan")
    for command_parser in (kb, plan):
        for dim in ("build", "driver", "hardware", "scope"):
            command_parser.add_argument("--" + dim, default="")
    for item in (actions.add_parser("analyze"), plan):
        item.add_argument("id")
        item.add_argument("--basis", choices=["submitted", "displayed", "rendered"], default="submitted")
    plan.add_argument("--fps", type=float, required=True)
    plan.add_argument("--min-low", type=float, default=0)
    plan.add_argument("--min-gain", type=float, default=0)
    plan.add_argument("--max-latency", type=float)
    plan.add_argument("--cap", type=float)
    plan.add_argument("--series-template", help="workspace-relative series with confirmed A and B values")
    learn_parser = actions.add_parser("learn")
    learn_parser.add_argument("id")
    learn_parser.add_argument("--observation", required=True)
    p.set_defaults(func=command)
