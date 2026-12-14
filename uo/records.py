"""Versioned offline experiment documents. Additional JSON fields survive replay."""
from __future__ import annotations

import json
import math
from typing import Literal, TypedDict

VERSION = 1


class Target(TypedDict):
    game: str
    exe: str
    build: str
    hardware: str
    driver: str
    power: str
    scene: str
    resolution: str
    fps_cap: float | None
    frame_generation: bool


class CaptureSpec(TypedDict):
    source: str
    version: str
    mode: str
    clock: str
    start_ms: float
    end_ms: float


class Goal(TypedDict, total=False):
    basis: Literal["submitted", "displayed", "rendered"]
    allow_frame_generation: bool
    min_gain_pct: float
    min_fps: float
    min_low1_fps: float
    max_long_frames: int
    max_latency_ms: float
    require_quality: bool


class Change(TypedDict):
    key: str
    before: str
    after: str


class Evidence(TypedDict, total=False):
    readback: str
    runtime: str
    quality: Literal["pass", "fail", "unknown"]
    quality_source: str
    latency_ms: float
    latency_source: str
    latency_round: str
    latency_window: list[str]
    quality_review: dict
    source: str


class Round(TypedDict):
    id: str
    arm: Literal["A", "B"]
    csv: str
    pid: int
    created_ns: int
    chain: str
    rows: int
    evidence: Evidence


class Plan(TypedDict):
    version: int
    kind: str
    target: Target
    capture: CaptureSpec
    goal: Goal
    change: Change
    rounds: list[Round]


class Measurement(TypedDict):
    source: str | None
    valid: bool
    samples: int
    missing: int
    reason: str | None
    values: dict[str, float | None]


class Run(TypedDict):
    id: str
    arm: str
    csv: str
    errors: list[str]


class MeasuredRun(Run):
    sha256: str
    metrics: dict[str, Measurement]


class RoundResult(Run):
    evidence: Evidence
    verification: dict
    restoration: dict


class Verdict(TypedDict):
    status: Literal["benefit", "regression", "insufficient_evidence"]
    reasons: list[str]
    pairs: list[dict]
    threshold_pct: float | None


class Experiment(TypedDict):
    version: int
    kind: str
    id: str
    mode: str
    plan: Plan
    runs: list[RoundResult]
    status: str
    verdict: Verdict
    retention_authorized: bool
    retained: bool


def number(value) -> bool:
    return type(value) is int or type(value) is float and math.isfinite(value)


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _strings(record, keys):
    _require(isinstance(record, dict), "expected an object")
    for key in keys.split():
        _require(isinstance(record.get(key), str) and record[key].strip(), f"invalid {key}")


def scene_label(value):
    if not isinstance(value, str):
        raise ValueError("expected scene name")
    return value.strip() if value.strip().casefold() not in ("", "unspecified") else "unspecified"


def validate_plan(plan: Plan):
    _require(isinstance(plan, dict) and plan.get("kind") == "plan"
             and type(plan.get("version")) is int and plan["version"] == VERSION, "unsupported plan")
    target, spec, goal, change = (plan.get(k) for k in ("target", "capture", "goal", "change"))
    _strings(target, "game exe build hardware driver power scene resolution")
    _require(isinstance(target.get("frame_generation"), bool), "missing frame_generation")
    cap = target.get("fps_cap")
    _require("fps_cap" in target and (cap is None or number(cap) and cap > 0), "invalid fps_cap")
    _strings(spec, "source version mode clock")
    _require(spec["clock"] in ("TimeInMs", "CPUStartQPCTimeInMs"), "unsupported clock")
    _require(all(number(spec.get(k)) for k in ("start_ms", "end_ms"))
             and 0 <= spec["start_ms"] < spec["end_ms"], "invalid capture window")
    _strings(goal, "basis")
    _require(goal["basis"] in ("submitted", "displayed", "rendered"), "invalid FPS basis")
    _require(isinstance(goal.get("allow_frame_generation"), bool), "missing frame generation policy")
    _require(isinstance(goal.get("require_quality", False), bool), "invalid quality policy")
    for k in ("min_gain_pct", "min_fps", "min_low1_fps", "max_latency_ms", "max_long_frames"):
        if k in goal:
            _require(number(goal[k]) and goal[k] >= 0, f"invalid {k}")
    if "max_long_frames" in goal:
        _require(type(goal["max_long_frames"]) is int, "invalid long frame count")
    _strings(change, "key before after")
    _require(set(change) == set(Change.__annotations__), "expected one setting only")
    _require(change["before"] != change["after"], "unchanged setting")
    rounds = plan.get("rounds")
    _require(isinstance(rounds, list), "missing rounds")
    for item in rounds:
        _strings(item, "id arm csv chain")
        _require(item["arm"] in ("A", "B"), "invalid arm")
        if "sha256" in item:
            _strings(item, "sha256")
        for k in ("pid", "created_ns", "rows"):
            _require(type(item.get(k)) is int and item[k] > 0, f"invalid {k}")
        _require(isinstance(item.get("evidence"), dict), "missing evidence object")
        for key in ("readback", "runtime", "source", "latency_source", "quality_source"):
            value = item["evidence"].get(key)
            _require(value is None or isinstance(value, str) and value.strip(), f"invalid evidence {key}")
    _require("".join(r["arm"] for r in rounds) in ("A", "AA", "ABBA", "AAABBA"),
             "expected A, AA, ABBA or AAABBA")


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def strict_json(text):
    obj = json.loads(text, object_pairs_hook=_unique)
    json.dumps(obj, allow_nan=False)
    return obj


def loads(text: str) -> Plan | Experiment:
    obj = strict_json(text)
    _require(isinstance(obj, dict) and type(obj.get("version")) is int
             and obj["version"] == VERSION, "unsupported document version")
    if obj.get("kind") == "series":
        _require(all(isinstance(obj.get(k), dict) for k in ("target", "change", "goal")), "invalid series")
    elif obj.get("kind") == "observation":
        _strings(obj, "id status")
        _require(isinstance(obj.get("runs"), list) and obj.get("retained") is False
                 and obj["status"] in ("completed", "cancelled", "failed", "running"), "invalid observation")
    elif obj.get("kind") == "experiment":
        _strings(obj, "id mode status")
        _require(obj["mode"] in ("replay", "simulate")
                 and obj["status"] in ("completed", "cancelled", "stopped", "blocked", "recovery_required")
                 and isinstance(obj.get("runs"), list) and isinstance(obj.get("verdict"), dict)
                 and obj["verdict"].get("status") in ("benefit", "regression", "insufficient_evidence")
                 and obj.get("retained") is False and obj.get("retention_authorized") is False,
                 "invalid report")
        validate_plan(obj.get("plan"))
        planned = obj["plan"]["rounds"]
        _require(len(obj["runs"]) <= len(planned) and
                 (obj["status"] != "completed" or len(obj["runs"]) == len(planned)), "incomplete report")
        for result, item in zip(obj["runs"], planned):
            _strings(result, "id arm csv")
            _require(all(result[k] == item[k] for k in ("id", "arm", "csv"))
                     and isinstance(result.get("errors"), list)
                     and isinstance(result.get("verification"), dict)
                     and isinstance(result.get("restoration"), dict), "invalid round result")
    else:
        validate_plan(obj)
    return obj


def dumps(document: Plan | Experiment) -> str:
    return json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
