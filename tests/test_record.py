"""Offline transport, identity, cancellation and scheduling checks."""
import json
import subprocess
from pathlib import Path

import pytest

from uo import bench, capture, record
from uo.adapters import CaptureAdapter
from uo.capframex import CapFrameX, frame_rows
from uo.capture import Identity, PresentMon, normalize, presentmon_rows, spec_for
from uo.records import loads

DEMO = Identity(33, 100, "Demo.exe")
SPEC = spec_for("PresentMon", "2.6.1", 5)
CFX = spec_for("CapFrameX", "1.9.2.4", 5)


def csv_bytes(ms=20, encoding="utf-16", pid=33, duration=5000):
    rows = ["Application,ProcessID,SwapChainAddress,TimeInMs,MsBetweenPresents,MsBetweenDisplayChange"]
    rows.extend(f"Demo.exe,{pid},0x1,{t},{ms},{ms}" for t in range(200, duration + 200, ms))
    return ("\r\n".join(rows) + "\r\n").encode(encoding)


def native(tag):
    return dict(Info=dict(ProcessName="Demo.exe", AppVersion="1.9.2.4", Comment=tag),
                Runs=[dict(CaptureData=dict(TimeInSeconds=[i / 50 for i in range(250)],
                                            MsBetweenPresents=[20] * 250,
                                            MsBetweenDisplayChange=[20] * 250, LayerIndex=[1] * 250))])


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    monkeypatch.setattr(bench, "WORKSPACE", tmp_path)
    monkeypatch.setattr(capture, "identify", lambda _: DEMO)
    monkeypatch.setattr(record, "identify", lambda _: DEMO)
    monkeypatch.setattr(capture.Telemetry, "__enter__", lambda self: self)


@pytest.mark.parametrize("encoding", ["utf-16", "utf-8-sig"])
def test_presentmon(tmp_path, monkeypatch, encoding):
    exe = tmp_path / "fake"
    monkeypatch.setattr(bench, "presentmon_exe", lambda *args: exe)

    class Proc:
        def __init__(self, args, **options):
            assert args[0] == str(exe) and args[2] == "33"
            assert "--terminate_existing_session" not in args and "--track_frame_type" in args
            assert "--no_track_display" not in args
            options["stdout"].write(csv_bytes(encoding=encoding))

        def wait(self, timeout):
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr(subprocess, "Popen", Proc)
    adapter = PresentMon(tmp_path)
    assert isinstance(adapter, CaptureAdapter)
    run = adapter.stop_capture(adapter.start_capture(DEMO, SPEC))
    assert run["metrics"]["submitted"]["samples"] == 150
    assert run["metrics"]["displayed"]["values"]["avg_fps"] == 50
    assert run["metrics"]["rendered"]["values"]["avg_fps"] is None


def test_partial_target_and_truncation(tmp_path):
    raw = tmp_path / "original"
    for i, data in enumerate((csv_bytes()[:-2], csv_bytes(pid=12), csv_bytes(duration=500))):
        raw.write_bytes(data)
        with pytest.raises(ValueError):
            normalize(tmp_path, str(i), DEMO, SPEC, raw, presentmon_rows(data))


def test_timeout_reaps_only_child(tmp_path):
    from unittest.mock import Mock
    proc = Mock()
    proc.wait.side_effect = [subprocess.TimeoutExpired("collector", 20), 1]
    proc.poll.return_value = None
    with pytest.raises(subprocess.TimeoutExpired):
        PresentMon(tmp_path).stop_capture((proc, DEMO, SPEC, 5, "trial", None))
    proc.kill.assert_called_once()
    assert proc.wait.call_count == 2


class FakeRPC:
    def __init__(self, directory, problem=""):
        self.problem = problem
        self.path = directory / "record.json"
        self.started = False
        if problem == "stale":
            self.path.write_text("stale")

    def connect(self):
        pass

    def call(self, name, **args):
        problem = self.problem
        if name == "get_osd_options":
            return dict(renderer="InGame" if problem == "hook" else "Off", isOverlayActive=False,
                        enableHookOverlay=False, enableHookFreeOverlay=False)
        if name == "get_capture_status":
            return dict(isCapturing=problem == "busy", isLocked=False, delayCountdownRunning=False)
        if name == "list_processes":
            item = dict(processName="Demo", pid=12 if problem == "pid" else 33,
                        isBlacklisted=problem == "blacklist")
            return dict(processes=[item] * (2 if problem == "ambiguous" else 1))
        if name == "start_capture":
            self.started = True
            self.tag = args["comment"]
            assert args["processName"] == "Demo" and args["captureSeconds"] == 5
            return dict(args, started=True, pid=12 if problem == "receipt" else 33)
        if name == "wait_for_capture_completion":
            if problem != "stale":
                self.path.write_text(json.dumps(native("bad" if problem == "comment" else self.tag)))
            return dict(timedOut=problem == "timeout", finalState="Stopped")
        if name == "list_records":
            if problem == "empty":
                return []
            return [dict(id=str(self.path), comment=self.tag)] * (2 if problem == "multiple" else 1)
        raise AssertionError(name)


@pytest.mark.parametrize("problem", ["", "hook", "busy", "pid", "blacklist", "ambiguous", "receipt",
                                     "stale", "timeout", "multiple", "comment", "empty"])
def test_cfx(tmp_path, problem, monkeypatch):
    rpc = FakeRPC(tmp_path, problem)
    adapter = CapFrameX(tmp_path, tmp_path, client=rpc)
    assert isinstance(adapter, CaptureAdapter)
    if problem == "empty":
        tick = iter([0, 12])
        monkeypatch.setattr("uo.capframex.time.monotonic", lambda: next(tick))
    if problem:
        with pytest.raises((ValueError, RuntimeError)):
            adapter.stop_capture(adapter.start_capture(DEMO, CFX))
        if problem in ("hook", "busy", "pid", "blacklist", "ambiguous"):
            assert not rpc.started
    else:
        run = adapter.stop_capture(adapter.start_capture(DEMO, CFX))
        assert run["receipt"]["pid"] == 33 and run["chain"] == "unreported"
        assert run["metrics"]["displayed"]["samples"] == 150


def test_untrusted_capframex_data(tmp_path):
    with pytest.raises(ValueError):
        CapFrameX(tmp_path, tmp_path.parent)
    data = native("trial")
    data["Runs"][0]["CaptureData"]["LayerIndex"][0] = 2
    with pytest.raises(ValueError, match="layers"):
        list(frame_rows(data, DEMO))
    data["Runs"][0]["CaptureData"]["TimeInSeconds"].pop()
    with pytest.raises(ValueError, match="truncated"):
        list(frame_rows(data, DEMO))


def test_pid_reuse(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "identify", lambda _: Identity(33, 101, "Demo.exe"))
    result = record.collect(tmp_path, PresentMon(tmp_path), DEMO, 5)
    assert result["status"] == "failed" and "PID reused" in result["error"]


def test_player_series(tmp_path):
    doc = loads((Path(__file__).parent / "data" / "series.json").read_text())

    class FakePM(PresentMon):
        def start_capture(self, target, spec):
            return target, spec

        def stop_capture(self, session):
            index = len(confirmed)
            raw = self.directory / f"input-{index}.csv"
            raw.write_bytes(csv_bytes(15 if confirmed[-1] == "B" else 20))
            return normalize(self.directory, str(index), *session, raw, presentmon_rows(raw.read_bytes()))

    confirmed = []

    def confirm(index, arm, change):
        confirmed.append(arm)
        value = change["after" if arm == "B" else "before"]
        return dict(source="player", readback=value, runtime=value, quality="pass", quality_source="player")

    result = record.collect(tmp_path, FakePM(tmp_path), DEMO, 5, series=doc, confirm=confirm)
    assert "".join(confirmed) == "AAABBA"
    assert result["status"] == "completed"
    analysis = loads((tmp_path / result["comparison"]).read_text())
    assert analysis["verdict"]["status"] == "benefit" and not analysis["retained"]


def test_observation_only(tmp_path, monkeypatch, capsys):
    def start(self, target, spec):
        return self

    def stop(self, session):
        return dict(id="raw", metrics=dict(submitted=dict(valid=True, values=dict(avg_fps=60))))

    monkeypatch.setattr(bench, "presentmon_exe", lambda *args: None)
    monkeypatch.setattr(PresentMon, "start_capture", start)
    monkeypatch.setattr(PresentMon, "stop_capture", stop)
    from uo.cli import main
    main(["record", "Demo.exe", "--source", "presentmon", "--rounds", "2"])
    path = tmp_path / json.loads(capsys.readouterr().out)["report"]
    result = loads(path.read_text())
    assert len(result["runs"]) == 2 and "verdict" not in result and "comparison" not in result
    assert not (path.parent / "experiment.json").exists()


def test_cancelled_before_capture(tmp_path):
    doc = loads((Path(__file__).parent / "data" / "series.json").read_text())

    def cancel(*args):
        raise KeyboardInterrupt

    result = record.collect(tmp_path, PresentMon(tmp_path), DEMO, 5, series=doc, confirm=cancel)
    assert result["status"] == "cancelled" and result["runs"] == []
    assert not (tmp_path / "experiment.json").exists()
