"""Temporary HELLDIVERS 2 frame limit trials. Never launches a game or elevates.

    uo settings status
    uo settings inspect game 40
    uo settings apply game 40 --approve <reviewed-fingerprint>
    uo settings verify <trial> --baseline <record-id> --observation <record-id>
    uo settings restore <trial>

Obtain per-game approval first. Exit the game before applying or restoring.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import io
import os
import re
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

import psutil

from uo import bench, limits
from uo.capture import PresentMon, check_source, spec_for
from uo.limits import DriverLimit, GameLimit, TARGET, label
from uo.records import VERSION, dumps
from uo.replay import CSVImport, display_tracking_gap

ADAPTERS = {"game": GameLimit, "nvapi": DriverLimit}


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _id(name):
    if not re.fullmatch("[0-9a-f]{32}", name):
        raise ValueError("expected an ID from this workspace")
    return name


def _safe(path):
    if path.resolve() != path or path.exists() and path.is_file() and path.stat().st_nlink != 1:
        raise ValueError("redirected trial file")
    return path


def _save(path, data):
    tmp = path.with_name(uuid.uuid4().hex + ".tmp")
    out = tmp.open("xb")
    try:
        with out:
            out.write(dumps(data).encode())
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, _safe(path))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _load(path):
    from uo.records import strict_json
    return strict_json(_safe(path).read_text(encoding="utf-8"))


def approval_for(plan, token=None, *, consume=False):
    """A ticket binds a reviewed plan to this workspace for ten minutes, for one write."""
    directory = _safe(bench.WORKSPACE.resolve() / "runs" / ".approvals")
    digest = _digest(dumps(plan).encode())
    if token is None:
        directory.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        _save(directory / token, dict(plan=digest, issued=time.time_ns()))
    else:
        if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token):
            raise ValueError("stale or invalid approval")
        path = _safe(directory / token)
        try:
            ticket = _load(path)
            if ticket["plan"] != digest or not 0 <= time.time_ns() - ticket["issued"] < 600_000_000_000:
                raise ValueError("stale or mismatched approval")
            if consume:
                path.unlink()
        except FileNotFoundError as exc:
            raise ValueError("stale or consumed approval") from exc
    return token


@contextlib.contextmanager
def _lock(root):
    # Closing the descriptor releases this OS lock even after a crash.
    with _safe(root / ".hd2.lock").open("a+b") as stream:
        stream.seek(0)
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _backup(folder, adapter, state, stage):
    if adapter.key != "game":
        return "intent.json"
    from um import backup
    home = bench.WORKSPACE.resolve() / ".local" / "um"
    if Path(os.environ.get("UM_HOME", "")).resolve() != _safe(home):
        raise ValueError("use the workspace launcher for backups")
    _safe(home / "backups" / ("hd2-" + folder.name))
    data = adapter.data()
    if limits.config(data) != state:
        raise ValueError("stale configuration")
    before = folder / (stage + "-" + uuid.uuid4().hex)
    before.mkdir()
    (before / "user_settings.config").write_bytes(data)
    with contextlib.redirect_stdout(io.StringIO()):
        archive = backup.create(str(before), name="hd2-" + folder.name)
    return archive.relative_to(bench.WORKSPACE.resolve()).as_posix()


def _note(folder, message):
    with _safe(folder / "OPTLOG.md").open("a", encoding="utf-8") as out:
        out.write(f"- {datetime.now().astimezone().isoformat()} {message}\n")
        out.flush()
        os.fsync(out.fileno())


def _peer(adapter):
    # A second active limiter at or below the candidate would mask the change.
    other = DriverLimit() if adapter.key == "game" else GameLimit()
    state = other.peer() if isinstance(other, GameLimit) else other.read(TARGET)
    return dict(scope=other.key, origin=state["origin"], value=state["value"])


def inspect(adapter, fps, token=None, *, consume=False):
    state = adapter.snapshot(adapter.key)
    change = dict(key=adapter.key, before=label(state), after=fps)
    errors = adapter.validate(change)
    if errors:
        raise ValueError(", ".join(errors))
    peer = _peer(adapter)
    if peer["value"] and peer["value"] <= int(fps):
        raise ValueError("another frame cap would mask this trial")
    plan = dict(target=TARGET, change=change, snapshot=state, peer=peer, mode="temporary")
    return dict(**plan, plan_sha256=_digest(dumps(plan).encode()),
                fingerprint=approval_for(plan, token, consume=consume),
                capabilities=adapter.capabilities(TARGET))


class Trials:
    """One active change across both backends. Public CLI holds the workspace lock."""

    def __init__(self, root):
        self.root = _safe(root)
        self.marker = _safe(root / ".hd2-pending.json")

    def status(self):
        return _load(self.marker) if self.marker.exists() else dict(status="clear")

    def apply(self, adapter, fps, approval):
        if self.marker.exists():
            raise ValueError(f"restore pending trial {self.status()['id']} first")
        limits.closed()
        if not approval:
            raise ValueError("missing approval")
        plan = inspect(adapter, fps, approval, consume=True)
        trial = uuid.uuid4().hex
        folder = self.root / trial
        folder.mkdir()
        snapshot = plan["snapshot"]
        backup = _backup(folder, adapter, snapshot, "before")
        expected = adapter.expected(snapshot, int(fps))
        if _peer(adapter) != plan["peer"]:
            raise ValueError("other limiter changed during preflight")
        intent = dict(version=VERSION, kind="limit", id=trial, plan=plan, backup=backup, ownership_required=True,
                      receipt=dict(scope=adapter.key, expected=expected), created_ns=time.time_ns())
        _save(folder / "intent.json", intent)
        _note(folder, f"{plan['change']} backup {backup}, restore with bin\\uo.cmd settings restore {trial}")
        _save(self.marker, dict(status="recovery_required", id=trial,
                                digest=_digest(dumps(intent).encode())))
        def committed():
            _save(folder / "committed.json", dict(id=trial, digest=_digest(dumps(intent).encode())))

        adapter.on_committed = committed
        try:
            receipt = adapter.apply(plan["change"], snapshot)
            if receipt != intent["receipt"]:
                raise ValueError("unexpected receipt")
            receipt.update(id=trial, status="applied", applied_ns=time.time_ns())
            _save(folder / "receipt.json", receipt)
            _note(folder, f"fresh readback {receipt['expected']}")
            return receipt
        except BaseException:
            self.restore(trial)
            raise
        finally:
            adapter.on_committed = None

    def _open(self, trial):
        folder = _safe(self.root / _id(trial))
        intent = _load(folder / "intent.json")
        active = self.status()
        if (active.get("id") != trial or active.get("digest") != _digest(dumps(intent).encode())
                or intent["id"] != trial or intent["version"] != VERSION or intent["kind"] != "limit"):
            raise ValueError("not the active trial or intent changed")
        return folder, intent, ADAPTERS[intent["receipt"]["scope"]]()

    def retain(self, trial, baseline, observation, *, approved):
        """Keep exactly one already-applied and measured cap on express local approval."""
        if approved != (trial, baseline, observation):
            raise ValueError("explicit retention approval required")
        limits.closed()
        folder, intent, adapter = self._open(trial)
        if not self.verify(trial, baseline, observation)["verified"]:
            raise ValueError("cannot keep an unverified change")
        if not adapter.matches(adapter.read(TARGET), intent["receipt"]["expected"]):
            raise ValueError("conflicting readback")
        result = dict(id=trial, version=VERSION, status="retained", baseline=baseline,
                      observation=observation, change=intent["plan"]["change"],
                      digest=self.status()["digest"], retained_ns=time.time_ns())
        _note(folder, "Explicit approval to keep verified cap. No performance verdict implied.")
        _save(folder / "retention.json", result)
        self.marker.unlink()
        return result

    def restore(self, trial):
        folder = _safe(self.root / _id(trial))
        result_path = folder / "restoration.json"
        if not self.marker.exists():
            if result_path.is_file() and _load(result_path)["status"] == "restored":
                return dict(_load(result_path), repeated=True)
            if (folder / "retention.json").is_file():
                limits.closed()
                kept = _load(folder / "retention.json")
                intent = _load(folder / "intent.json")
                if (kept["id"] != trial or kept["status"] != "retained"
                        or kept["digest"] != _digest(dumps(intent).encode())):
                    raise ValueError("retention record mismatch")
                adapter = ADAPTERS[intent["receipt"]["scope"]]()
                state = adapter.read(TARGET)
                if not adapter.matches(state, intent["receipt"]["expected"]):
                    return dict(id=trial, status="conflict", observed=state)
                _save(self.marker, dict(status="recovery_required", id=trial, digest=kept["digest"]))
        folder, intent, adapter = self._open(trial)
        limits.closed()
        before, receipt = intent["plan"]["snapshot"], intent["receipt"]
        current = adapter.read(TARGET)
        proof = folder / "committed.json"
        if intent.get("ownership_required") and not adapter.matches(current, before):
            if not proof.exists() or _load(proof) != dict(id=trial, digest=_digest(dumps(intent).encode())):
                report = dict(id=trial, status="conflict", reason="write_ownership_unknown",
                              observed=current, finished_ns=time.time_ns())
                _save(result_path, report)
                _note(folder, str(report))
                return report
        if adapter.matches(current, receipt["expected"]):
            backup = _backup(folder, adapter, current, "before-restore")
            _note(folder, f"restoring {before}, current {current}, backup {backup}")
        report = adapter.restore(before, receipt)
        report.update(id=trial, finished_ns=time.time_ns())
        _note(folder, str(report))
        _save(result_path, report)
        if report["status"] == "restored":
            self.marker.unlink()
        return report

    def verify(self, trial, baseline, observation):
        folder, intent, adapter = self._open(trial)
        receipt = _load(folder / "receipt.json")
        if (receipt["id"] != trial or receipt["status"] != "applied"
                or receipt["expected"] != intent["receipt"]["expected"]
                or receipt["applied_ns"] < intent["created_ns"]):
            raise ValueError("invalid receipt")
        cap = receipt["expected"]["value"]
        reference = _observation(self.root, baseline)
        sample = _observation(self.root, observation)
        if (reference["end"] > intent["created_ns"] or sample["created"] < receipt["applied_ns"]
                or reference["scene"] != sample["scene"] or reference["capture"] != sample["capture"]):
            raise ValueError("stale or incomparable observation")
        reasons = []
        if set(reference["hashes"]) & set(sample["hashes"]):
            reasons.append("repeated_capture")
        if _peer(adapter) != intent["plan"]["peer"]:
            reasons.append("other_limiter_changed")
        if min(reference["fps"]) < cap * 1.1:
            reasons.append("insufficient_baseline_headroom")
        if any(abs(v / cap - 1) > 0.03 for v in sample["fps"]):
            reasons.append("outside_3pct_band")
        # A low average can be caused by stalls. Check time spent near the
        # target across whole one-second windows independently in each run.
        sample["near_cap"] = [round(sum(abs(n - cap) <= max(2, cap * .05) for n in counts)
                                    / len(counts), 3) for counts in sample["per_second"]]
        if min(sample["near_cap"]) < .75:
            reasons.append("unstable_cap")
        if min(sample["coverage"]) < 0.98 or min(reference["coverage"]) < 0.98:
            reasons.append("insufficient_coverage")
        result = adapter.verify(receipt, dict(source="PresentMon.submitted",
                                              runtime=None if reasons else str(cap)))
        if not result["verified"] and not reasons:
            reasons.append("readback_conflict")
        result.update(version=VERSION, id=trial, baseline=reference, observation=sample,
                      status="consistent" if result["verified"] else "insufficient_evidence",
                      reasons=reasons, retained=False)
        _save(folder / f"verification-{_id(observation)}.json", result)
        _note(folder, f"{observation} {result['status']} {reasons}")
        return result


def _ns(utc):
    dt = datetime.fromisoformat(utc)
    if dt.tzinfo is None:
        raise ValueError("missing capture timezone")
    return round(dt.timestamp() * 1e9)


def _observation(root, name):
    from uo.records import scene_label
    directory = _safe(root / _id(name))
    report = _load(directory / "observation.json")
    identity, spec = report["target"], report["capture"]
    seconds = spec["end_ms"] // 1000 + 1
    if (report["status"] != "completed" or report["kind"] != "observation" or report["id"] != name
            or type(report["version"]) is not int or report["version"] != VERSION
            or scene_label(report["scene"]) == "unspecified"
            or identity["exe"].casefold() != TARGET["exe"] or len(report["runs"]) < 2
            or spec != spec_for(PresentMon.source, PresentMon.version, seconds, spec["mode"]) or seconds < 12):
        raise ValueError("expected two or more completed timed PresentMon rounds of this game")
    start, end = _ns(report["started"]), _ns(report["finished"])
    if not 0 < identity["created_ns"] <= start < end <= time.time_ns():
        raise ValueError("invalid process timeline")
    previous = start
    hashes, fps, coverage, counts = [], [], [], []
    for r in report["runs"]:
        ident = r["id"]
        if (r.get("arm") not in ("-", "A") or not re.fullmatch("pm_[0-9a-f]{32}", ident) or r["csv"] != ident + ".csv"
                or r["raw"] != ident + ".raw.csv" or r["errors"]
                or any(identity[k] != r[k] for k in ("pid", "created_ns"))
                or not r["chain"] or r["chain"].casefold() in ("unknown", "unreported")
                or r["chain"] != report["runs"][0]["chain"]
                or not previous <= _ns(r["started"]) < _ns(r["finished"]) <= end
                or _ns(r["finished"]) - _ns(r["started"]) < (seconds - 1) * 10**9):
            raise ValueError("invalid round or process identity")
        previous = _ns(r["finished"])
        raw = _safe(directory / r["raw"]).read_bytes()
        raw_hash = _digest(raw)
        if raw_hash != r["raw_sha256"] or raw_hash in hashes:
            raise ValueError("stale or duplicate capture")
        check_source(raw, identity, spec, r)
        hashes.append(raw_hash)
        data = _safe(directory / r["csv"]).read_bytes()
        measured = CSVImport(TARGET, spec).parse([data], r)
        submitted = measured["metrics"]["submitted"]
        if (not submitted["valid"] or measured["metrics"] != r["metrics"]
                or display_tracking_gap(spec, measured["metrics"])):
            raise ValueError("observation mismatch")
        fps.append(submitted["values"]["avg_fps"])
        coverage.append(submitted["samples"] / measured["selected"])
        buckets = [0] * (seconds - 2)
        for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"))):
            bucket = int(float(row["TimeInMs"]) // 1000) - 1
            if 0 <= bucket < len(buckets):
                buckets[bucket] += 1
        counts.append(buckets)
    return dict(id=name, scene=scene_label(report["scene"]), capture=spec, pid=identity["pid"],
                created=identity["created_ns"], start=start, end=end, hashes=hashes, fps=fps,
                coverage=coverage, per_second=counts)


def ensure_runs():
    root = _safe(bench.WORKSPACE.resolve() / "runs")
    root.mkdir(exist_ok=True)
    return _safe(root)


def execute(args):
    root = ensure_runs()
    with _lock(root):
        trials = Trials(root)
        if args.action == "status":
            return trials.status()
        if args.action == "inspect":
            return dict(inspect(ADAPTERS[args.scope](), args.fps), pending=trials.status())
        if args.action == "apply":
            return trials.apply(ADAPTERS[args.scope](), args.fps, args.approve)
        if args.action == "verify":
            return trials.verify(args.trial, args.baseline, args.observation)
        if args.action == "restore":
            return trials.restore(args.trial)
        raise ValueError("unknown action")


def command(args):
    try:
        result = execute(args)
        print(dumps(result), end="")
        if result.get("status") in ("conflict", "insufficient_evidence"):
            raise SystemExit(2)
    except (psutil.Error, OSError, ValueError, KeyError, TypeError, OverflowError, IndexError) as exc:
        bench.die(f"{exc}. Check 'settings status' before continuing.")


def register(sub):
    parser = sub.add_parser("settings", help="temporary game or NVAPI frame cap and recovery",
                            description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status")
    for name in ("inspect", "apply"):
        p = actions.add_parser(name)
        p.add_argument("scope", choices=ADAPTERS)
        p.add_argument("fps", help="30..60")
        if name == "apply":
            p.add_argument("--approve", required=True, help="one-use fingerprint from the approved inspect result (10 min)")
    actions.add_parser("restore").add_argument("trial")
    p = actions.add_parser("verify")
    p.add_argument("trial")
    p.add_argument("--baseline", required=True)
    p.add_argument("--observation", required=True)
    parser.set_defaults(func=command)
