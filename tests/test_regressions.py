"""Regression checks for the P1/P2 review of bef1d6b. No live games or driver writes."""
from __future__ import annotations

import hashlib
import json
import os
import queue
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import psutil
import pytest

from test_graphics import lab as graphics_lab, place
from test_record import DEMO, SPEC
from test_settings import CFG, apply, lab, observation
from uo import (bench, capture, decision, experiment, graphics as g, limits, live, proc,
                quality, record, records, serve, settings)
from uo.replay import CSVImport, display_tracking_gap
from uo.resources import DATA

SAMPLES = DATA / "tests/data"


@pytest.mark.parametrize("content", [b"proxy", b"other"])
def test_do_not_claim_failed_publication(graphics_lab, monkeypatch, content):
    publish = g._publish

    def concurrent(path, *args):
        if path.name == g.PROXY.name:
            path.write_bytes(content)
        return publish(path, *args)

    monkeypatch.setattr(g, "_publish", concurrent)
    with pytest.raises(ValueError, match="changed"):
        place(graphics_lab, "opti58")
    assert (graphics_lab / g.PROXY).read_bytes() == content
    assert g.restore(g.status()["id"], remove_owned_proxy=True)["status"] == "conflict"


@pytest.mark.parametrize("driver", [False, True])
def test_failed_write_does_not_restore_other_writer(lab, monkeypatch, driver):
    trials, adapter = lab
    state = dict(origin="absent", value=None)
    if driver:
        adapter = limits.DriverLimit()
        monkeypatch.setattr(limits.DriverLimit, "read", lambda *args: state.copy())
        monkeypatch.setattr(limits.DriverLimit, "expected", lambda *a: dict(origin="user", value=40))

    def external_write(old, wanted):
        if driver:
            state.update(wanted)
        else:
            adapter.path.write_bytes(limits.config(CFG, 40))
        raise ValueError("stale snapshot")

    monkeypatch.setattr(adapter, "write", external_write)
    with pytest.raises(ValueError, match="stale snapshot"):
        apply(trials, adapter)
    assert trials.restore(trials.status()["id"])["reason"] == "write_ownership_unknown"
    assert adapter.read(limits.TARGET)["value"] == 40


def test_update_allows_proxy_removal_only(graphics_lab):
    trial = place(graphics_lab, "opti58")
    exe = graphics_lab / g.BIN / g.EXE
    exe.write_bytes(b"new")
    (graphics_lab / g.SR).write_bytes(b"updated")
    assert g.restore(trial)["status"] == "restored"
    assert not (graphics_lab / g.PROXY).exists()
    assert (graphics_lab / g.SR).read_bytes() == b"updated"


def test_no_old_sr_into_new_build(graphics_lab):
    trial = place(graphics_lab, g.SWAP)
    (graphics_lab / g.BIN / g.EXE).write_bytes(b"new")
    (graphics_lab / g.SR).write_bytes(b"updated")
    with pytest.raises(ValueError):
        g.restore(trial)
    assert (graphics_lab / g.SR).read_bytes() == b"updated"


def test_interrupted_recovery_rechecks_slots(graphics_lab):
    trial = place(graphics_lab, "opti58")
    original = g._marker().read_bytes()
    g.restore(trial)
    g._marker().write_bytes(original)
    (graphics_lab / g.PROXY).write_bytes(b"proxy")
    assert g.restore(trial)["status"] == "conflict"
    assert g.status()["id"] == trial and (graphics_lab / g.PROXY).exists()


def test_cleanup_config_conflict_preserves_edits(graphics_lab):
    trial = place(graphics_lab, "opti58")
    ini = graphics_lab / g.CONFIG
    ini.write_bytes(b"mine")
    assert g.restore(trial)["warning"]
    result = g.restore(trial, remove_owned_proxy=True)
    assert result["status"] == "conflict" and not result["proxy_present"]
    assert ini.read_bytes() == b"mine" and g.status()["id"] == trial


def test_matching_replacement_is_not_ours(graphics_lab):
    trial = place(graphics_lab, "opti58")
    proxy = graphics_lab / g.PROXY
    proxy.rename(proxy.with_suffix(".old"))
    proxy.write_bytes(b"proxy")
    assert g.restore(trial, remove_owned_proxy=True)["status"] == "conflict"
    assert proxy.exists()


def test_temporary_cleanup_respects_exclusive_create(tmp_path, monkeypatch):
    target = tmp_path / "copy"
    stage = g._stage(target, "trial")
    monkeypatch.setattr(os, "fsync", Mock(side_effect=OSError("full")))
    with pytest.raises(OSError):
        g._publish(target, b"data", None, "trial")
    assert not stage.exists()
    stage.write_bytes(b"mine")
    with pytest.raises(FileExistsError):
        g._publish(target, b"data", None, "trial")
    assert stage.read_bytes() == b"mine"


def test_single_use_graphics_approval(graphics_lab):
    ticket = g.proposal(graphics_lab, "opti58")["fingerprint"]
    options = dict(lab=False, offline=True, approval=ticket)
    trial = g.deploy(graphics_lab, "opti58", **options)["id"]
    g.restore(trial)
    with pytest.raises(ValueError, match="consumed"):
        g.deploy(graphics_lab, "opti58", **options)


def test_approval_expiry_and_replay(lab, monkeypatch):
    trials, adapter = lab
    a, b = (settings.inspect(adapter, "40") for _ in range(2))
    assert a["plan_sha256"] == b["plan_sha256"] and a["fingerprint"] != b["fingerprint"]
    trials.restore(trials.apply(adapter, "40", a["fingerprint"])["id"])
    with pytest.raises(ValueError, match="consumed"):
        trials.apply(adapter, "40", a["fingerprint"])
    later = time.time_ns() + 601 * 10**9
    monkeypatch.setattr(time, "time_ns", lambda: later)
    with pytest.raises(ValueError, match="stale"):
        trials.apply(adapter, "40", b["fingerprint"])
    assert adapter.data() == CFG


def test_disabled_peer_is_distinct_from_ambiguous(lab):
    _, adapter = lab
    adapter.path.write_bytes(CFG.replace(b"true", b"false"))
    assert adapter.peer() == dict(origin="disabled", value=None)
    adapter.path.write_bytes(CFG * 2)
    with pytest.raises(ValueError):
        adapter.peer()


@pytest.mark.parametrize("bad", ["raw", "no_digest", "clock", "version", "mixed"])
def test_analysis_and_retention_require_consistent_evidence(lab, bad):
    trials, _ = lab
    name = observation(trials.root, 30, 25)
    folder = trials.root / name
    path = folder / "observation.json"
    report = json.loads(path.read_text())
    report.update(retained=False)
    run = report["runs"][0]
    if bad == "raw":
        raw = folder / run["raw"]
        raw.write_bytes(raw.read_bytes().replace(b",25\n", b",10\n"))
        run["raw_sha256"] = hashlib.sha256(raw.read_bytes()).hexdigest()
    elif bad == "no_digest":
        del run["sha256"]
    elif bad == "clock":
        run["finished"] = "1970-01-01T00:00:30.000001+00:00"
    elif bad == "version":
        report["capture"]["version"] = "other"
    else:
        run["arm"] = "B"
    path.write_text(records.dumps(report))
    with pytest.raises(ValueError):
        settings._observation(trials.root, name)
    if bad == "mixed":
        assert "mixed_conditions" in decision.analyze(name)["reasons"]
    else:
        with pytest.raises(ValueError):
            decision.analyze(name)


def test_unique_process_required(monkeypatch):
    monkeypatch.setattr(psutil, "process_iter", lambda _: [
        SimpleNamespace(pid=i, info={"name": "Demo.exe"}) for i in (1, 2)])
    monkeypatch.setattr(psutil, "Process", lambda *_: pytest.fail("ambiguous target"))
    with pytest.raises(ValueError, match="found 2"):
        proc._change("demo", "high", None, 2)


def test_process_change_compensates(monkeypatch):
    old = proc._priority_value("normal")
    current = [old]
    identity = SimpleNamespace(pid=10, check=lambda: None)

    def nice(value=None):
        if value is not None:
            current.append(value)
        return current[-1]

    def affinity(value=None):
        if value is not None:
            raise OSError("denied")
        return [0, 1]

    monkeypatch.setattr(capture, "identify", lambda _: identity)
    monkeypatch.setattr(psutil, "Process", lambda _: SimpleNamespace(nice=nice, cpu_affinity=affinity))
    with pytest.raises(ValueError, match="restored"):
        proc._change("demo", "above", "0", 2)
    assert current == [old, proc._priority_value("above"), old]
    with pytest.raises(ValueError):
        proc._change("demo", "above", "0-9", 2)
    assert len(current) == 3


def parse_events(stamps, submitted, displayed=10):
    lines = ["Application,ProcessID,SwapChainAddress,TimeInMs,MsBetweenPresents,MsBetweenDisplayChange"]
    lines.extend(f"Demo.exe,33,C,{t},{submitted},{displayed}" for t in stamps)
    meta = dict(id="t", arm="A", csv="t.csv", pid=33, chain="C", rows=len(stamps))
    return CSVImport(vars(DEMO), SPEC).parse([("\n".join(lines) + "\n").encode()], meta)


def test_window_edges_and_clocks():
    with pytest.raises(ValueError, match="incomplete window"):
        parse_events([0, 2000, 5000], 10)
    for bad in [1, 80]:
        with pytest.raises(ValueError, match="interval mismatch"):
            parse_events(range(0, 5000, 10), bad)
    result = parse_events(range(0, 5000, 10), 10, 80)
    assert result["metrics"]["submitted"]["valid"]
    assert not result["metrics"]["displayed"]["valid"]
    result["metrics"]["displayed"]["missing"] = 10
    assert display_tracking_gap(SPEC, result["metrics"])
    assert not display_tracking_gap(dict(SPEC, mode="timed_submitted"), result["metrics"])
    assert not parse_events(range(0, 5000, 10), "NA")["metrics"]["displayed"]["valid"]


def test_legacy_selection_and_sparse_gpu():
    header = "Application,ProcessID,SwapChainAddress,MsBetweenPresents,MsGPUBusy\n"
    with pytest.raises(ValueError, match="one PID"):
        bench.read_frames(header + "app,1,C,20,19\napp,2,C,20,19")
    meta = {}
    times, gpu = bench.read_frames(header + "app,1,C,20,19\napp,1,D,1,1\n" + "app,1,C,20,NA\n"*99, meta)
    stats = bench.frame_stats(times, gpu)
    assert meta["chain"] == "C" and meta["other_chain_rows"] == 1
    assert stats["gpu_coverage"] == .01 and "bound" not in stats


def test_gpu_summary_requires_alignment_and_real_samples():
    telemetry = capture.Telemetry()
    telemetry.samples = [(1.1 + i / 2, 20, 99, "gpu") for i in range(6)]
    load = telemetry.summary(0, .02, 5.1, SPEC, 5000)
    item = json.loads(json.dumps(dict(load=load)))
    assert decision._gpu_mean(item, SPEC) == 99
    item["load"]["nvml_gpu0_pct"] = 95
    assert decision._gpu_mean(item, SPEC) is None
    for ack, end in [(1.5, 7), (.01, 8)]:
        late = telemetry.summary(0, ack, end, SPEC, 5000)
        assert late["first_frame_offset_s"] == [0, end - 5]
        assert decision._gpu_mean(json.loads(json.dumps(dict(load=late))), SPEC) is None


def test_abort_on_event_error(tmp_path, monkeypatch):
    adapter = Mock(source="PresentMon", version="2.6.1")
    monkeypatch.setattr(capture, "identify", lambda _: DEMO)
    monkeypatch.setattr(capture.Telemetry, "__enter__", lambda self: self)
    original = record.json.dumps

    def fail(event, *args, **kwargs):
        if event.get("stage") == "capturing":
            raise OSError("journal full")
        return original(event, *args, **kwargs)

    monkeypatch.setattr(record.json, "dumps", fail)
    result = record.collect(tmp_path, adapter, DEMO, 5)
    assert result["status"] == "failed"
    adapter.abort_capture.assert_called_once_with(adapter.start_capture.return_value)
    adapter.stop_capture.assert_not_called()


def demo():
    return records.loads((SAMPLES / "replay.json").read_text())


def play(doc):
    return experiment.experiment(doc, SAMPLES, CSVImport(doc["target"], doc["capture"]))


@pytest.mark.parametrize("chain,reason", [("unreported", "chain_unreported"), ("other", "chain_changed")])
def test_strict_chains(chain, reason):
    result = play(demo())
    for row in result["runs"]:
        if chain == "unreported" or row["arm"] == "B":
            row["chain"] = chain
    verdict = experiment.evaluate(result)
    assert verdict["status"] == "insufficient_evidence" and reason in verdict["reasons"]


def test_goals_and_series_binding(monkeypatch):
    base = dict(id="0"*32, source="PresentMon", scene="repeatable route", status="observed",
                exe="Demo.exe", reasons=[], fps=[80, 81], low1=[50, 50], spread_pct=1.25,
                load_hint="inconclusive")
    monkeypatch.setattr(decision, "analyze", lambda *args: base)
    result = decision.propose(base["id"], 60, max_latency_ms=2)
    assert result["status"] == "insufficient_evidence" and result["constraints"]["max_latency_ms"] == "unknown"
    assert decision.propose(base["id"], 60, cap=30)["status"] == "insufficient_evidence"
    plan = decision.propose(base["id"], 100)
    template = records.loads((SAMPLES / "series.json").read_text())
    change = template["change"]
    change.update(key="shadow_quality", after="ultra")
    with pytest.raises(ValueError, match="reduction"):
        decision.series(plan, template)
    change.update(after="medium")
    for field in [dict(scene="wrong"), dict(fps_cap=40)]:
        with pytest.raises(ValueError):
            decision.series(plan, dict(template, target=dict(template["target"], **field)))
    doc = decision.series(plan, template)
    doc["change"]["after"] = "extreme"
    with pytest.raises(ValueError, match="regenerate"):
        record.series_plan(doc, SPEC, DEMO)


def test_noise_order_failure_and_unknown():
    result = play(demo())
    runs = result["runs"]
    runs[0]["metrics"]["displayed"]["values"]["avg_fps"] = 30
    threshold = experiment.evaluate(result)["threshold_pct"]
    runs[:2] = reversed(runs[:2])
    assert experiment.evaluate(result)["threshold_pct"] == threshold > 5
    result["plan"]["goal"]["max_latency_ms"] = 20
    runs[3]["evidence"]["quality"] = "fail"
    verdict = experiment.evaluate(result)
    assert verdict["status"] == "regression" and "unknown_latency" in verdict["unknown"]
    assert "quality" in verdict["breached"]


def test_cap_and_synthetic_evidence():
    plan = demo()
    plan["target"]["fps_cap"] = 30
    assert "frame_cap_contradiction" in play(plan)["runs"][0]["errors"]
    plan = demo()
    plan["capture"]["source"] = "PresentMon"
    assert "synthetic_evidence" in play(plan)["runs"][0]["errors"]


def test_structured_quality_binding():
    review = dict(comparable=True, same_view_confirmed=True, version=1, kind="quality", source="player",
                  observations=dict.fromkeys(quality.ASPECTS, "pass"))
    assert quality.classify(review) == "unknown"
    review.update(hashes=["0"*64, "1"*64], view_ssim=.9, luma_ssim=.97, round_id="b1")
    assert quality.classify(review, round_id="b2") == "unknown"
    assert quality.classify(review, round_id="b1") == "pass"


def test_stale_success_log(tmp_path):
    path = tmp_path / "trial.log"
    rows = ["OptiScaler v0.9.5-final (90d9568) loaded",
            "DLSSFeatureDx12::Init _CreateFeature result: NVSDK_NGX_Result_Success"]
    rows += [f"[10:00:{i/10:06.3f}] NVSDK_NGX_D3D12_EvaluateFeature Upscaling done: true"
             for i in range(111)]
    path.write_text("\n".join(rows) + "\n[10:12:00.000] exit\n")
    t = time.mktime((2026, 1, 1, 10, 0, 0, 0, 0, -1))
    info = g.review(path, windows=[(t, t+11), (t+660, t+680)])
    assert info["state"] == "sustained_calls" and info["window_coverage"] == [True, False]


def test_mcp_saved_report_and_unrun_template(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "WORKSPACE", tmp_path)
    result = play(demo())
    folder = tmp_path / "runs" / result["id"]
    folder.mkdir(parents=True)
    path = folder / "experiment.json"
    path.write_text(records.dumps(result))
    assert serve.results(folder.name)["recomputed"] is False
    path.unlink()
    (folder / "series.json").write_bytes((SAMPLES / "series.json").read_bytes())
    assert serve.results(folder.name)["status"] == "planned"


def test_panel_switches_to_current_chain():
    frames = live.Frames(33)
    header = "ProcessID,SwapChainAddress,CPUStartQPCTimeInMs,MsBetweenPresents\n"
    frames.feed((header + "".join(f"33,A,{t},10\n" for t in range(0, 8000, 10))).encode(), 9)
    frames.feed("".join(f"33,B,{t},25\n" for t in range(8000, 9200, 25)).encode(), 10)
    assert frames.snapshot(10)[1] == 40


@pytest.mark.skipif(os.name != "nt", reason="Windows named pipe backend")
@pytest.mark.parametrize("code", [0, 5])
def test_active_pipe_checks_stop_without_elevating(monkeypatch, code):
    from uo import monitor_win as mw
    # Replace the module reference, never patch the system-wide _winapi.
    win = Mock(WAIT_OBJECT_0=0)
    win.CreateNamedPipe.return_value = 10
    win.ReadFile.side_effect = [(b"still active", 0), (b"", 0)]
    win.GetExitCodeProcess.side_effect = lambda handle: code if handle == 2 else 0
    win.WaitForSingleObject.side_effect = [1, 0, *([1] if code else []), 0]
    monkeypatch.setattr(mw, "win", win)
    launch = Mock(side_effect=[1, 2])
    monkeypatch.setattr(mw, "launch", launch)
    stop, events = threading.Event(), queue.Queue()
    stop.set()
    mw.stream(33, 10, True, stop, events)
    start, end = launch.call_args_list
    assert end.args[1] is False and end.args[0][1] == start.args[0][start.args[0].index("--session_name")+1]
    assert ("stop_failed" in [k for k, v in events.queue]) == bool(code)
    assert win.CloseHandle.call_count == 3


def test_default_tracking_is_submission_only(tmp_path, monkeypatch):
    pm = capture.PresentMon(tmp_path)
    spec = record._spec(pm, 5, None, False)
    assert spec["mode"] == "timed_submitted"
    assert record._spec(pm, 5, None, True) == SPEC
    assert record._spec(pm, 5, dict(goal=dict(basis="displayed")), False) == SPEC
    monkeypatch.setattr(capture, "identify", lambda _: DEMO)
    monkeypatch.setattr(bench, "presentmon_exe", lambda *a: tmp_path / "test")
    popen = Mock()
    monkeypatch.setattr(capture.subprocess, "Popen", popen)
    pm.start_capture(DEMO, spec)
    args = popen.call_args.args[0]
    assert "--no_track_gpu" in args and "--no_track_display" in args
    assert "--restart_as_admin" not in args and "--track_frame_type" not in args
    with pytest.raises(ValueError, match="tracking"):
        capture.spec_for("CapFrameX", "1.9.2.4", 5, "timed_submitted")
    with pytest.raises(ValueError, match="display data"):
        capture.normalize(tmp_path, "wrong", DEMO, spec, tmp_path / "absent",
                          iter([dict(TimeInMs=1, FrameType="Application")]))


def test_capture_start_exit_records_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "identify", lambda _: DEMO)
    monkeypatch.setattr(capture.Telemetry, "__enter__", lambda self: self)
    monkeypatch.setattr(bench, "presentmon_exe", Mock(side_effect=SystemExit(1)))
    report = record.collect(tmp_path, capture.PresentMon(tmp_path), DEMO, 5)
    assert report["status"] == "failed"
    assert records.loads((tmp_path / "observation.json").read_text())["status"] == "failed"
