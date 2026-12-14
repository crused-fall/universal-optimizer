"""Workspace-only NVIDIA V2 plugin. One fixed, read-only MCP call."""
import json
import os
import re
import sys
from pathlib import Path

from uo.resources import WORKSPACE as ROOT

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fetch_sdk import prepare

tmp = ROOT / ".local/tmp"
if tmp.resolve() != tmp or not tmp.is_dir():
    raise RuntimeError("missing workspace temporary directory")
os.chdir(tmp)
os.environ["TEMP"] = os.environ["TMP"] = str(tmp)
sys.path.insert(0, prepare())

from gassist_sdk import Plugin
from gassist_sdk.mcp import MCPClient, StdioTransport

# SDK logging is initialized relative to the private temp directory.
os.chdir(ROOT)
plugin = Plugin(name="uo", version="1.0.0", description="Read one local recording")


@plugin.command("performance")
def performance(record_id: str):
    """Read submitted FPS and low frame rate for one known recording."""
    if not isinstance(record_id, str) or not re.fullmatch("[a-f0-9]{32}", record_id):
        raise ValueError("invalid recording ID")
    transport = StdioTransport([sys.executable, "-I", "-B", "-m", "uo", "serve"])
    client = MCPClient(transport=transport, timeout=15)
    try:
        if not client.connect():
            raise RuntimeError("no MCP connection")
        result = client.call_tool("uo_analyze_performance", {"record_id": record_id})
        if result.get("id") != record_id or result.get("basis") != "submitted":
            raise ValueError("invalid observation response")
        return json.dumps({key: result[key] for key in ("id", "basis", "fps", "low1", "status")})
    finally:
        client.disconnect()


if __name__ == "__main__":
    plugin.run()
