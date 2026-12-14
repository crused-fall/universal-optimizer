"""Portable offline phase-1 acceptance tests. No GPU, process or external files."""
import json
import shutil
from copy import deepcopy
from pathlib import Path

import pytest

from uo import bench
from uo.adapters import CaptureAdapter, ImportAdapter, MemorySettings, OptimizationAdapter
from uo.cli import main
from uo.experiment import evaluate, experiment
from uo.live import Frames
from uo.records import dumps, loads
from uo.replay import CSVImport

DATA = Path(__file__).parent / "data"


@pytest.fixture
def plan():
    return loads((DATA / "replay.json").read_text(encoding="utf-8"))


def play(plan, **options):
    return experiment(plan, DATA, CSVImport(plan["target"], plan["capture"]), **options)


def test_roundtrip_and_verdict(plan):
    plan["vendor"] = {"new": [None, False, "数据"]}
    result = play(loads(dumps(plan)))
    assert result == loads(dumps(result))
    assert result["plan"] == plan
    assert result["status"] == "completed"
    assert not result["retained"] and not result["retention_authorized"]
    v = result["verdict"]
    assert v["status"] == "benefit" and v["threshold_pct"] == 5
    assert [(p["a"], p["b"]) for p in v["pairs"]] == [("ab1", "ab2"), ("ba2", "ba1")]
    for p in v["pairs"]:
        assert p["changes"]["avg_fps"]["change_pct"] == pytest.approx(33.4)
        assert p["changes"]["long_frames"] == {"absolute": 0, "change_pct": None}
    assert all(r["restoration"]["status"] == "not_needed" for r in result["runs"])


@pytest.mark.parametrize("bad", ['{"version":2}', '{"version":true}', '{"version":1,"version":1}',
                                 'null', '[]', '{"kind":"experiment","version":1}'])
def test_bad_documents(bad):
    with pytest.raises(ValueError):
        loads(bad)


def test_nonfinite_extensions_and_multiple_settings(plan):
    with pytest.raises(ValueError):
        loads(dumps(plan)[:-2] + ', "extra": NaN}')
    plan["change"]["second"] = "no"
    with pytest.raises(ValueError):
        play(plan)


def test_protocols(plan):
    importer = CSVImport(plan["target"], plan["capture"])
    assert isinstance(importer, ImportAdapter)
    assert not isinstance(importer, (CaptureAdapter, OptimizationAdapter))
    assert isinstance(MemorySettings("preset", "A1", ("B1",)), OptimizationAdapter)


@pytest.mark.parametrize("layout", ["A", "AA", "ABBA"])
def test_read_only_and_incomplete_plans(plan, layout):
    plan["rounds"] = plan["rounds"][-4:] if layout == "ABBA" else plan["rounds"][:len(layout)]
    v = play(plan)["verdict"]
    assert v["status"] == "insufficient_evidence"
    assert ("baseline" in v) == (layout == "AA")
    assert bool(v["pairs"]) == (layout == "ABBA")


@pytest.mark.parametrize("change,reason", [
    ({"pid": 7}, "PID"), ({"created_ns": 9}, "stale process"),
    ({"chain": "0x88"}, "swap chain"), ({"id": "aa1"}, "duplicate capture ID"),
    ({"id": "not-same"}, "stale capture"), ({"rows": 99}, "truncated"),
    ({"target": {"scene": "other"}}, "conditions"), ({"capture": {"mode": "other"}}, "conditions"),
    ({"csv": "../outside.csv"}, "workspace-relative"), ({"sha256": "0"}, "checksum"),
    ({"evidence": {"readback": "B1", "source": "config"}}, "unverified"),
])
def test_identity_binding(plan, change, reason):
    plan["rounds"][3].update(change)
    result = play(plan)
    assert result["verdict"]["status"] == "insufficient_evidence"
    assert reason in result["runs"][3]["errors"][0]


def test_duplicate_capture_even_if_copied(tmp_path, plan):
    plan["rounds"] = plan["rounds"][:2]
    payload = b"Application,ProcessID,SwapChainAddress,TimeInMs,MsBetweenPresents\nDemo.exe,1,c,0,180\n"
    for r in plan["rounds"]:
        r.update(pid=1, chain="c", rows=1)
        (tmp_path / r["csv"]).write_bytes(payload)
    plan["goal"]["basis"] = "submitted"
    result = experiment(plan, tmp_path, CSVImport(plan["target"], plan["capture"]))
    assert "duplicate capture content" in result["runs"][1]["errors"]


def test_valid_frame_stream_equivalence(plan):
    # Same 100 frames in both the panel's 1 s / 15 s windows and the import window.
    spec, r = plan["capture"], plan["rounds"][0]
    spec.update(clock="CPUStartQPCTimeInMs", end_ms=1000)
    r.update(rows=100)
    plan["target"]["exe"] = "演示.exe"
    csv = "Application,ProcessID,SwapChainAddress,CPUStartQPCTimeInMs,MsBetweenPresents,Extra\r\n"
    csv += "".join(f"演示.exe,100,0x01,{i*10},{12 if i%2 else 8},注\r\n" for i in range(100))
    importer = CSVImport(plan["target"], spec)
    buf = csv.encode("utf-8-sig")
    batch = importer.parse([buf], r)
    streamed = importer.parse((bytes([b]) for b in buf), r)
    assert streamed == batch
    assert "Extra" in batch["columns"] and batch["metrics"]["displayed"]["reason"] == "missing_column"
    stats = bench.frame_stats(bench.read_frames(csv)[0])
    live = Frames(100)
    for i in range(0, len(buf), 7):
        live.feed(buf[i:i+7], 0)
    points, fps, low = live.snapshot(.1)
    assert len(points) == 100 and round(fps, 1) == stats["avg_fps"] and low == stats["low1_fps"]
    m = batch["metrics"]["submitted"]
    assert m["samples"] == 100
    for key in ("avg_fps", "low1_fps", "p99_ms", "max_ms"):
        assert m["values"][key] == stats[key]


@pytest.mark.parametrize("problem", ["empty", "missing", "partial", "short", "duplicate", "chain",
                                     "NaN", "infinite", "wrong_exe", "truncated_window"])
def test_malformed_capture(plan, problem):
    rows = (DATA / "aa1.csv").read_text().splitlines()
    if problem == "empty":
        rows = []
    elif problem == "missing":
        rows[0] = rows[0].replace("ProcessID", "Unknown")
    elif problem == "short":
        rows[2] = "Demo.exe,100"
    elif problem == "duplicate":
        rows[2] = rows[1]
    elif problem == "chain":
        rows[4] = rows[4].replace("0x01", "0x02")
    elif problem in ("NaN", "infinite"):
        rows[1] = rows[1].replace(",20,20,", f",20,{problem},")
    elif problem == "wrong_exe":
        rows[1] = rows[1].replace("Demo", "Overlay")
    elif problem == "truncated_window":
        plan["capture"]["end_ms"] = 900
    buf = ("\n".join(rows) + "\n").encode()
    if problem == "partial":
        buf = buf[:-4]
    with pytest.raises(ValueError):
        CSVImport(plan["target"], plan["capture"]).parse([buf], plan["rounds"][0])


def test_missing_data_not_inferred(plan):
    row = plan["rounds"][0]
    data = (DATA / row["csv"]).read_bytes().replace(b",FrameType", b"")
    data = data.replace(b",20,Application", b",NA").replace(b",21,Application", b",").replace(b",Application", b"")
    result = CSVImport(plan["target"], plan["capture"]).parse([data], row)
    metrics = result["metrics"]
    assert metrics["submitted"]["samples"] == 9
    assert metrics["displayed"]["missing"] == 8 and metrics["displayed"]["samples"] == 1
    assert metrics["rendered"]["values"]["avg_fps"] is None
    plan["goal"]["basis"] = "rendered"
    assert play(plan)["verdict"]["status"] == "insufficient_evidence"


def test_interior_gap_and_invalid_report(plan):
    r = plan["rounds"][0]
    lines = (DATA / r["csv"]).read_bytes().splitlines(keepends=True)
    with pytest.raises(ValueError, match="capture gap"):
        CSVImport(plan["target"], plan["capture"]).parse(lines[:3] + lines[-2:], dict(r, rows=4))
    report = play(plan)
    report["runs"].pop()
    with pytest.raises(ValueError, match="incomplete report"):
        loads(dumps(report))


def test_window_and_long_frames(plan):
    plan["capture"].update(start_ms=10, end_ms=131)
    data = b"Application,ProcessID,SwapChainAddress,TimeInMs,MsBetweenPresents,MsBetweenDisplayChange\n"
    for t, interval in ((0, 99), (10, 50), (60, 51), (111, 20), (131, 99)):
        data += f"Demo.exe,100,0x01,{t},{interval},NA\n".encode()
    importer = CSVImport(plan["target"], plan["capture"])
    run = importer.parse([data], dict(plan["rounds"][0], rows=5))
    assert run["selected"] == 3
    stats = run["metrics"]["submitted"]["values"]
    assert stats["long_frames"] == 1 and stats["max_ms"] == 51
    assert not run["metrics"]["displayed"]["valid"]


@pytest.mark.parametrize("policy,status", [
    ({"min_gain_pct": 33.4}, "insufficient_evidence"),
    ({"min_gain_pct": 35}, "insufficient_evidence"), ({"min_low1_fps": 65}, "regression"),
    ({"min_fps": 70}, "regression"), ({"max_latency_ms": 40}, "insufficient_evidence"),
    ({"allow_frame_generation": False}, "insufficient_evidence"),
    ({"unknown_rule": 1}, "insufficient_evidence"),
])
def test_user_limits(plan, policy, status):
    plan["goal"].update(policy)
    assert play(plan)["verdict"]["status"] == status


def test_quality_and_latency(plan):
    evidence = plan["rounds"][4]["evidence"]
    evidence["quality_source"] = "screenshot"
    assert "unknown_quality" in play(plan)["verdict"]["reasons"]
    evidence["quality_source"] = "player"
    evidence["quality"] = "unknown"
    assert "unknown_quality" in play(plan)["verdict"]["reasons"]
    evidence["quality"] = "fail"
    assert play(plan)["verdict"]["status"] == "regression"
    evidence["quality"] = "pass"
    plan["goal"]["max_latency_ms"] = 40
    for i in (3, 4):
        plan["rounds"][i]["evidence"].update(latency_ms=21, latency_source="sim")
    assert play(plan)["verdict"]["status"] == "benefit"
    evidence["latency_ms"] = 45
    assert "latency_ms" in play(plan)["verdict"]["reasons"]


def test_noise_threshold_zero_and_disagreement(plan):
    report = play(plan)
    report["plan"]["goal"]["min_gain_pct"] = 0
    a, a2, ab, b, ba, _ = [r["metrics"]["displayed"]["values"] for r in report["runs"]]
    a2["avg_fps"] = 70
    assert evaluate(report)["threshold_pct"] == 40
    assert evaluate(report)["status"] == "insufficient_evidence"
    a2["avg_fps"] = a["avg_fps"]
    b["avg_fps"] = 51.5
    assert evaluate(report)["threshold_pct"] == 3
    assert evaluate(report)["status"] == "insufficient_evidence"
    b["avg_fps"] = 35
    assert "inconsistent_pairs" in evaluate(report)["reasons"]
    ba["avg_fps"] = 36
    assert evaluate(report)["status"] == "regression"
    ab["avg_fps"] = 0
    assert "zero_baseline" in evaluate(report)["reasons"]
    assert bench.delta(0, 4) == dict(absolute=4, change_pct=None)


def simulate(plan, mem, **options):
    return play(plan, memory=mem, authorized_scope="preset", **options)


def test_authorization_and_restore(plan):
    mem = MemorySettings("preset", "A1", ("B1",))
    assert play(plan, memory=mem)["status"] == "blocked"
    original = mem.state.copy()
    journal = []
    result = simulate(plan, mem, checkpoint=lambda r: journal.append(deepcopy(r["runs"][-1])))
    assert result["verdict"]["status"] == "benefit" and mem.state == original
    assert len(journal) == 6 and "intent" in journal[0] and "receipt" not in journal[0]
    assert journal[1]["receipt"] == journal[0]["intent"]
    for i in (3, 4):
        run = result["runs"][i]
        assert run["restoration"] == dict(status="restored", observed=original)
        assert mem.restore(run["snapshot"], run["receipt"])["status"] == "restored"


def test_cancellation_and_failed_verification(plan):
    mem = MemorySettings("preset", "A1", ("B1",))
    result = simulate(plan, mem, cancelled=lambda: mem.state["value"] == "B1")
    assert result["status"] == "cancelled"
    assert result["runs"][-1]["restoration"]["status"] == "restored"
    plan["rounds"][3]["evidence"]["runtime"] = "A1"
    failed = simulate(plan, mem)
    assert failed["status"] == "stopped" and mem.state["value"] == "A1"
    assert not failed["runs"][-1]["verification"]["verified"]


def test_cancelled_with_conflict(plan):
    mem = MemorySettings("preset", "A1", ("B1",))

    def cancel():
        if mem.state["value"] == "B1":
            mem.state["origin"] = "user"
            return True
        return False

    result = simulate(plan, mem, cancelled=cancel)
    assert result["status"] == "recovery_required"
    assert mem.state["origin"] == "user"


@pytest.mark.parametrize("mode", ["exception", "unverified", "unsupported"])
def test_recovery_failure(plan, mode):
    class Fault(MemorySettings):
        def capabilities(self, target):
            return dict(super().capabilities(target), restorable=mode != "unsupported")

        def restore(self, snapshot, receipt):
            if mode == "exception":
                raise OSError("fault")
            return dict(status="restored")

    mem = Fault("preset", "A1", ("B1",))
    result = simulate(plan, mem)
    assert result["status"] == ("blocked" if mode == "unsupported" else "recovery_required")
    assert result["verdict"]["status"] == "insufficient_evidence"
    if mode == "unsupported":
        assert mem.state["value"] == "A1"
    else:
        expected = "failed" if mode == "exception" else "verification_failed"
        assert result["runs"][-1]["restoration"]["status"] == expected


def test_incomplete_primary_and_missing_optional(tmp_path, plan):
    for r in plan["rounds"]:
        src = DATA / r["csv"]
        data = src.read_text().replace("MsBetweenDisplayChange", "Unspecified")
        (tmp_path / r["csv"]).write_text(data)
    importer = CSVImport(plan["target"], plan["capture"])
    report = experiment(plan, tmp_path, importer)
    assert report["verdict"]["status"] == "insufficient_evidence"
    assert report["runs"][0]["metrics"]["displayed"]["values"]["avg_fps"] is None
    plan["goal"]["basis"] = "submitted"
    assert experiment(plan, tmp_path, importer)["verdict"]["status"] == "benefit"


def test_zero_in_legacy_compare(tmp_path, capsys):
    paths = []
    for n in (0, 5):
        p = tmp_path / f"{n}.json"
        p.write_text(json.dumps({"frames": {"stutters_per_min": n}}))
        paths.append(str(p))
    main(["compare", *paths])
    assert "+5 abs" in capsys.readouterr().out
    main(["compare", *paths, "--json"])
    row, = json.loads(capsys.readouterr().out)
    assert row["change_pct"] is None and row["absolute"] == 5


@pytest.mark.parametrize("conflict", [True, False])
def test_partial_write(plan, conflict):
    class Fault(MemorySettings):
        def apply(self, change, snapshot):
            super().apply(change, snapshot)
            if conflict:
                self.state = dict(value="other", origin="user")
            raise RuntimeError("failure before receipt")

    mem = Fault("preset", "A1", ("B1",))
    result = simulate(plan, mem)
    run = result["runs"][-1]
    assert len(result["runs"]) == 4 and run["errors"] == ["failure before receipt"]
    assert result["verdict"]["status"] == "insufficient_evidence"
    if conflict:
        assert result["status"] == "recovery_required"
        assert run["restoration"]["status"] == "conflict"
        assert mem.state == dict(value="other", origin="user")
    else:
        assert run["restoration"]["status"] == "restored"
        assert mem.state == dict(value="A1", origin="inherited")


def test_offline_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bench, "WORKSPACE", tmp_path)
    shutil.copytree(DATA, tmp_path / "data")
    original = (tmp_path / "data/replay.json").read_bytes()
    files = []
    for mode in ([], ["--simulate"]):
        main(["experiment", "data/replay.json", *mode])
        summary = json.loads(capsys.readouterr().out)
        path = tmp_path / summary["report"]
        files.append(path)
        result = loads(path.read_text(encoding="utf-8"))
        assert path.parent.parent == tmp_path / "runs"
        assert result["verdict"] == summary["verdict"]
        assert result["mode"] == ("simulate" if mode else "replay")
        assert (path.parent / "journal.jsonl").exists() == bool(mode)
    assert files[0] != files[1] and files[0].exists()
    assert original == (tmp_path / "data/replay.json").read_bytes()
    with pytest.raises(SystemExit):
        main(["experiment", "../outside.json"])
