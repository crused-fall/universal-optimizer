import hashlib
import json
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from uo import bench
from uo.cli import main


@pytest.fixture
def capture_env(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "WORKSPACE", tmp_path)
    exe = tmp_path / ".local" / "tools" / "PresentMon.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"fixture only")
    monkeypatch.setenv("PRESENTMON", str(exe))
    monkeypatch.setenv("PATH", str(exe.parent))
    monkeypatch.setattr(bench, "find_process", lambda _: SimpleNamespace(pid=42, name=lambda: "game"))
    monkeypatch.setattr(bench, "sample_process", lambda *_: {})
    child = MagicMock()
    child.poll.return_value = child.returncode = 0
    popen = MagicMock()
    popen.return_value.__enter__.return_value = child
    monkeypatch.setattr(bench.subprocess, "Popen", popen)
    out = tmp_path / "result.json"
    cli = ["bench", "42", "-o", str(out)]
    opts = ["--presentmon", str(exe), "--presentmon-sha256", hashlib.sha256(exe.read_bytes()).hexdigest()]
    return SimpleNamespace(exe=exe, out=out, cli=cli, opts=opts, child=child, popen=popen)


def test_no_implicit_capture(capture_env):
    c = capture_env
    main(c.cli)
    c.popen.assert_not_called()
    assert "CPU and memory only" in json.loads(c.out.read_text())["notes"][0]


@pytest.mark.parametrize("problem", ["missing-hash", "missing-path", "modified", "outside"])
def test_untrusted_tool_is_rejected(capture_env, problem):
    c = capture_env
    opts = c.opts
    if problem == "missing-hash":
        opts = opts[:2]
    elif problem == "missing-path":
        opts = opts[2:]
    elif problem == "modified":
        c.exe.write_bytes(b"changed")
    else:
        opts[1] = str(c.exe.rename(c.out.parent / "elsewhere.exe"))
    with pytest.raises(SystemExit):
        main(c.cli + opts)
    c.popen.assert_not_called()
    assert not c.out.exists()


@pytest.mark.parametrize("suffix", [".csv", ".json"])
def test_preserve_existing_files(capture_env, suffix):
    c = capture_env
    existing = c.out.with_suffix(suffix)
    existing.write_bytes(b"keep me")
    with pytest.raises(SystemExit):
        main(c.cli + c.opts)
    c.popen.assert_not_called()
    assert existing.read_bytes() == b"keep me"


def test_capture_stdout(capture_env):
    c = capture_env

    def emit(timeout):
        c.popen.call_args.kwargs["stdout"].write(b"MsBetweenPresents,MsGPUBusy\n10,9\n10,8\n")

    c.child.wait.side_effect = emit
    main(c.cli + c.opts)
    cmd = c.popen.call_args.args[0]
    assert cmd[0] == str(c.exe)
    assert "--output_stdout" in cmd and "--stop_existing_session" not in cmd
    assert json.loads(c.out.read_text())["frames"]["avg_fps"] == 100


def test_timeout_reaps_only_our_child(capture_env):
    c = capture_env
    c.child.wait.side_effect = [subprocess.TimeoutExpired("PresentMon", 30), 1]
    c.child.poll.return_value = None
    main(c.cli + c.opts)
    c.child.kill.assert_called_once()
    assert c.child.wait.call_count == 2
    assert "PresentMon timed out" in json.loads(c.out.read_text())["notes"]


def test_concurrent_json_creation(capture_env, monkeypatch):
    c = capture_env

    def competing_writer(*args):
        c.out.write_text("unrelated data")
        return {}

    monkeypatch.setattr(bench, "sample_process", competing_writer)
    with pytest.raises(SystemExit):
        main(c.cli)
    assert c.out.read_text() == "unrelated data"
