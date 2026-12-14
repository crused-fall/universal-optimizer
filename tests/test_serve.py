"""MCP tests use the real SDK and workspace fixtures, never a real game or live profile."""
import asyncio
import json
import sys

import pytest
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver.exceptions import ToolError

from test_settings import apply, lab, observation
from uo import decision, gassist, limits, serve, settings


def unpack(result):
    assert not result.is_error
    return result.structured_content or json.loads(result.content[0].text)


def test_stdio_roundtrip():
    async def session():
        params = StdioServerParameters(command=sys.executable, args=["-I", "-B", "-m", "uo", "serve"])
        async with Client(params, mode="legacy", read_timeout_seconds=15) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert {"uo_discover_game", "uo_get_capabilities", "uo_analyze_performance",
                    "uo_create_plan", "uo_run_experiment", "uo_get_results",
                    "uo_commit_changes", "uo_restore"} <= names
            report = unpack(await client.call_tool("uo_run_experiment", {"record_id": "demo"}))
            assert report["synthetic"] and report["verdict"]["status"] == "benefit"
            assert not report["retained"]
            for name, args in (("uo_restore", {"trial": "x"}),
                               ("uo_commit_changes", dict(trial="x", observation="y", baseline="z")),
                               ("uo_capture", dict(pid=1, seconds=35, scene="play")),
                               ("uo_apply_limit", dict(scope="nvapi", fps=40)),
                               ("uo_run_experiment", dict(action="verify", record_id="x"))):
                response = await client.call_tool(name, args)
                assert response.is_error and "grant" in response.content[0].text
    asyncio.run(session())


def test_permission_is_bound_expiring_and_one_use(monkeypatch):
    grant = serve.Permission("restore", ["one"])
    with pytest.raises(ToolError):
        grant.take("restore", "other")
    assert grant.take("restore", "one") == ("one",)
    with pytest.raises(ToolError):
        grant.take("restore", "one")
    grant = serve.Permission("restore", ["one"])
    monkeypatch.setattr(serve.time, "monotonic", lambda: grant.expires + 2)
    with pytest.raises(ToolError):
        grant.take("restore", "one")


def test_verified_retention_and_explicit_reversal(lab, monkeypatch):
    trials, adapter = lab
    monkeypatch.setattr(settings.time, "time_ns", lambda: 100 * 10**9)
    trial = apply(trials, adapter)
    monkeypatch.setattr(settings.time, "time_ns", lambda: 200 * 10**9)
    base = observation(trials.root, 10, 20)
    sample = observation(trials.root, 110, 25)
    with pytest.raises(ValueError):
        trials.retain(trial, base, sample, approved=())
    assert trials.marker.exists()
    assert trials.retain(trial, base, sample, approved=(trial, base, sample))["status"] == "retained"
    assert not trials.marker.exists() and adapter.read(limits.TARGET)["value"] == 40
    assert serve.results(trial)["status"] == "retained"
    assert trials.restore(trial)["status"] == "restored"
    assert adapter.read(limits.TARGET)["value"] == 80
    learned = decision.learn(trial, sample)
    assert decision.learn(trial, sample) == learned and learned["benefit"] == "unknown"
    assert decision.findings()[0]["id"] == trial


def test_keep_rejected_when_unverified(lab, monkeypatch):
    trials, adapter = lab
    monkeypatch.setattr(settings.time, "time_ns", lambda: 100 * 10**9)
    trial = apply(trials, adapter)
    monkeypatch.setattr(settings.time, "time_ns", lambda: 200 * 10**9)
    ids = trial, observation(trials.root, 10, 20), observation(trials.root, 110, 28)
    with pytest.raises(ValueError, match="unverified"):
        trials.retain(*ids, approved=ids)
    assert trials.status()["id"] == trial


def test_recompute_both_bases_and_refuse_edited_summary(lab):
    trials, _ = lab
    name = observation(trials.root, 10, 20)
    path = trials.root / name / "observation.json"
    data = json.loads(path.read_text())
    data["retained"] = False
    for r in data["runs"]:
        r.update(load={"nvml_gpu0_pct": 98}, arm="-")
    path.write_text(json.dumps(data))
    assert decision.analyze(name)["fps"] == [50.0, 50.0]
    assert decision.analyze(name, "rendered")["status"] == "insufficient_evidence"
    assert decision.analyze(name, "displayed")["status"] == "insufficient_evidence"
    data["runs"][0]["metrics"]["submitted"]["values"]["avg_fps"] = 400
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="edited"):
        decision.analyze(name)


def test_official_plugin_framing():
    body = dict(jsonrpc="2.0", method="ping", id=2)
    packet = gassist._frame(body)
    assert list(gassist._messages(packet * 2)) == [body, body]
    for broken in (packet[:3], packet[:-1], b"\x00\x00\x00\x00"):
        with pytest.raises(ValueError):
            list(gassist._messages(broken))


def test_granted_mcp_flow_on_private_copy_only(lab):
    trials, adapter = lab
    token = settings.inspect(adapter, "40")["fingerprint"]

    async def run():
        server = serve.make_server(serve.Permission("apply", ("game", "40", token)))
        async with Client(server) as client:
            wrong = await client.call_tool("uo_apply_limit", dict(scope="game", fps=41))
            assert wrong.is_error and adapter.read(limits.TARGET)["value"] == 80
            receipt = unpack(await client.call_tool("uo_apply_limit", dict(scope="game", fps=40)))
            assert receipt["status"] == "applied" and adapter.read(limits.TARGET)["value"] == 40
            assert (await client.call_tool("uo_restore", dict(trial=receipt["id"]))).is_error
        async with Client(serve.make_server(serve.Permission("restore", (receipt["id"],)))) as client:
            restored = unpack(await client.call_tool("uo_restore", dict(trial=receipt["id"])))
            assert restored["status"] == "restored" and restored["exact"]

    asyncio.run(run())
    assert adapter.read(limits.TARGET)["value"] == 80 and not trials.marker.exists()
