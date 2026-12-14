"""Read-only G-Assist interoperability checks, without installing any plugin.

    uo gassist probe
    uo gassist plugin-test <observation-id>
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import runpy
import struct
import subprocess
import sys
from pathlib import Path

from uo import bench
from uo.resources import resource
from uo.records import dumps
from uo.settings import _id, _safe

# Verified NVIDIA-signed binary. Recheck publisher before approving another build.
RISE_SHA256 = "859f6532c4d26672ded91246d49e40f243cca1eaaa5ef297585fce5ef257e7c3"


def backend():
    if sys.platform != "win32":
        raise OSError("G-Assist requires Windows")
    path = _safe(Path(os.environ["PROGRAMDATA"]) / "NVIDIA Corporation/nvtopps/rise/rise_mcp.exe")
    if not path.is_absolute() or hashlib.sha256(path.read_bytes()).hexdigest() != RISE_SHA256:
        raise ValueError("unrecognized G-Assist backend, verify publisher and version")
    return path


async def probe():
    from mcp import Client, StdioServerParameters

    exe = backend()
    server = StdioServerParameters(command=str(exe), cwd=exe.parent,
                                   env={k: os.environ[k] for k in ("PROGRAMDATA", "LOCALAPPDATA", "APPDATA",
                                                                  "TEMP", "TMP") if k in os.environ})
    async with Client(server, mode="legacy", read_timeout_seconds=15) as client:
        info = client.server_info
        if not info or info.name != "gassist":
            raise ValueError("unexpected MCP backend")
        tools = sorted(tool.name for tool in (await client.list_tools()).tools)
        name = "gassist_query_feature_status"
        if name not in tools:
            raise ValueError("feature query unavailable")
        status = await client.call_tool(name, {"features": ["fps_limit", "dlss", "dlss_fg"]})
        if status.is_error:
            raise ValueError("G-Assist read-only query failed")
        text = "\n".join(item.text for item in status.content if item.type == "text")
        if not text.strip():
            raise ValueError("empty feature status")
        return dict(server=info.name, version=info.version, tools=tools, scope="not_game_specific",
                    feature_status=text[:1500], game_verified=False)


def _frame(obj):
    body = json.dumps(obj).encode("utf-8")
    return struct.pack(">I", len(body)) + body


def _messages(data):
    while data:
        if len(data) < 4:
            raise ValueError("truncated plugin header")
        size, = struct.unpack(">I", data[:4])
        if not 0 < size <= min(1024 * 1024, len(data) - 4):
            raise ValueError("invalid plugin frame")
        yield json.loads(data[4:4 + size])
        data = data[4 + size:]


def plugin_test(run_id):
    from uo.decision import analyze
    root = bench.WORKSPACE.resolve()
    expected = analyze(_id(run_id))
    plugin = resource("integrations/gassist/plugin.py")
    out = _safe(root / ".local/tmp")
    out.mkdir(exist_ok=True, parents=True)
    ops = [("initialize", {"engine_version": "workspace-test"}), ("ping", {"timestamp": 42}),
           ("execute", {"function": "performance", "arguments": {"record_id": run_id}}),
           ("shutdown", {})]
    payload = b"".join(_frame(dict(jsonrpc="2.0", method=m, params=p, id=i))
                       for i, (m, p) in enumerate(ops, 1))
    proc = subprocess.run([sys.executable, "-I", "-B", str(plugin)], cwd=root,
                          input=payload, capture_output=True, timeout=45, check=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    messages = list(_messages(proc.stdout))
    replies = {r.get("id"): r for r in messages if "id" in r}
    completed = [r["params"] for r in messages if r.get("method") == "complete"
                 and r["params"]["request_id"] == 3]
    if (not replies.get(1, {}).get("result") or replies.get(2, {}).get("result") != {"timestamp": 42}
            or len(completed) != 1 or not completed[0]["success"]):
        raise ValueError("G-Assist V2 reply missing or failed")
    result = json.loads(completed[0]["data"])
    if result != {k: expected[k] for k in ("id", "basis", "fps", "low1", "status")}:
        raise ValueError("plugin answer disagrees with recorded values")
    return dict(protocol="2.0", host="workspace_simulator", initialized=True, ping=True,
                result=result, installed=False)


def command(args):
    try:
        if args.action == "prepare-sdk":
            script = resource("integrations/gassist/fetch_sdk.py")
            print(runpy.run_path(str(script))["prepare"](True))
            return
        out = asyncio.run(asyncio.wait_for(probe(), 30)) if args.action == "probe" else plugin_test(args.id)
        print(dumps(out), end="")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, TimeoutError) as exc:
        bench.die(str(exc))


def register(sub):
    p = sub.add_parser("gassist", help="test the G-Assist backend or local V2 plugin",
                       description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = p.add_subparsers(dest="action", required=True)
    actions.add_parser("probe")
    actions.add_parser("prepare-sdk", help="download and verify the pinned SDK into .local only")
    actions.add_parser("plugin-test").add_argument("id")
    p.set_defaults(func=command)
