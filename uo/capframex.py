"""CapFrameX 1.9.2 portable timed capture. Only the running loopback MCP is contacted."""
from __future__ import annotations

import http.client
import json
import time
import uuid
from pathlib import Path

from uo import bench, __version__
from uo.capture import normalize, write_new


def _stem(name):
    return name.casefold().removesuffix(".exe")


def _app_version(port):
    """Check the application serving this port without querying any capture data."""
    from uo.graphics_assets import powershell
    import subprocess
    try:
        info = powershell("""
        $owners = @(Get-NetTCPConnection -State Listen -LocalPort ([int]$env:UO_CFX_PORT) |
            Select-Object -ExpandProperty OwningProcess -Unique)
        if ($owners.Count -ne 1) { throw 'ambiguous listener' }
        # HttpListener may register the port through Windows HTTP.sys (System).
        if ($owners[0] -eq 4) {
            $instances = @(Get-Process -Name CapFrameX)
            if ($instances.Count -ne 1) { throw 'ambiguous applications' }
            $app = $instances[0]
        } else {
            $app = Get-Process -Id $owners[0]
        }
        if ($app.ProcessName -ne 'CapFrameX' -or !$app.Path) { throw 'unknown listener' }
        (Get-Item -LiteralPath $app.Path).VersionInfo.FileVersion | ConvertTo-Json -Compress
        """, UO_CFX_PORT=str(port))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise ValueError("CapFrameX listener version unconfirmed, use PresentMon or check the local app") from exc
    return info


class Loopback:
    def __init__(self, port):
        self.port = port

    def rpc(self, method, params, timeout=8):
        key = uuid.uuid4().hex
        body = dict(jsonrpc="2.0", method=method, params=params)
        if method != "notifications/initialized":
            body["id"] = key
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            client.request("POST", "/mcp", json.dumps(body).encode(),
                           {"Content-Type": "application/json", "Accept": "application/json"})
            response = client.getresponse()
            if response.status == 202 and "id" not in body:
                return
            if response.status != 200:
                raise RuntimeError(f"CapFrameX HTTP {response.status}")
            msg = json.loads(response.read(8 << 20))
            if msg.get("id") != key or "result" not in msg:
                raise RuntimeError("invalid CapFrameX MCP response")
            return msg["result"]
        finally:
            client.close()

    def connect(self):
        info = self.rpc("initialize", dict(protocolVersion="2024-11-05", capabilities={},
                                          clientInfo=dict(name="uo", version=__version__)))
        if info["serverInfo"]["name"] != "CapFrameX":
            raise ValueError("unexpected MCP server")
        if (info["serverInfo"].get("version") != "1.0.0.0" or info.get("protocolVersion") != "2024-11-05"
                or _app_version(self.port) != CapFrameX.version):
            raise ValueError("unsupported or unknown CapFrameX MCP or application version")
        self.rpc("notifications/initialized", {})

    def call(self, tool, timeout=8, **args):
        result = self.rpc("tools/call", dict(name="cfx_" + tool, arguments=args), timeout)
        value = result["content"][0]["text"]
        if result.get("isError"):
            raise RuntimeError(f"CapFrameX {tool}: {value[:250]}")
        return json.loads(value)


def frame_rows(record, target):
    """Native JSON has no PID or swap-chain address. PID comes from the start receipt."""
    if len(record["Runs"]) != 1:
        raise ValueError("expected one CapFrameX run")
    data = record["Runs"][0]["CaptureData"]
    times = data["TimeInSeconds"]
    if not times or len(data["MsBetweenPresents"]) != len(times):
        raise ValueError("empty or truncated CapFrameX data")
    for key in ("MsBetweenDisplayChange", "FrameType", "LayerIndex"):
        if data.get(key) and len(data[key]) != len(times):
            raise ValueError("inconsistent CapFrameX arrays")
    if len(set(data.get("LayerIndex") or [])) > 1:
        raise ValueError("mixed CapFrameX layers")
    for i, t in enumerate(times):
        row = dict(Application=record["Info"]["ProcessName"], ProcessID=target.pid,
                   SwapChainAddress="unreported", TimeInMs=1000 * float(t))
        for field in ("MsBetweenPresents", "MsBetweenDisplayChange", "FrameType"):
            if data.get(field):
                value = data[field][i]
                row[field] = "" if value is None else value
        yield row


class CapFrameX:
    source = "CapFrameX"
    version = "1.9.2.4"

    def __init__(self, directory, captures, port=61524, client=None):
        self.directory = directory
        self.captures = captures.resolve()
        if not self.captures.is_relative_to(bench.WORKSPACE.resolve()) or not self.captures.is_dir():
            raise ValueError("expected a workspace CapFrameX capture folder")
        self.client = client or Loopback(port)

    def start_capture(self, target, spec):
        self.client.connect()
        call = self.client.call
        osd = call("get_osd_options")
        if (osd["renderer"] != "Off" or osd["isOverlayActive"] or osd["enableHookOverlay"]
                or osd["enableHookFreeOverlay"]):
            raise ValueError("select CapFrameX overlay renderer Off before passive capture")
        status = call("get_capture_status")
        if status["isCapturing"] or status["isLocked"] or status["delayCountdownRunning"]:
            raise ValueError("CapFrameX busy")
        processes = call("list_processes", excludeBlacklisted=False)["processes"]
        matches = [p for p in processes if _stem(p["processName"]) == _stem(target.exe)]
        if len(matches) != 1 or matches[0]["pid"] != target.pid or matches[0].get("isBlacklisted"):
            raise ValueError("CapFrameX needs one eligible matching PID")
        prior = {p.name.casefold() for p in self.captures.glob("*.json")}
        name = "cfx_" + uuid.uuid4().hex
        seconds = spec["end_ms"] // 1000 + 1
        target.check()
        try:
            receipt = call("start_capture", processName=matches[0]["processName"],
                           captureSeconds=seconds, delaySeconds=0, comment=name)
            if (not receipt["started"] or receipt["pid"] != target.pid or receipt.get("comment") != name
                    or _stem(receipt["processName"]) != _stem(target.exe)):
                raise ValueError("CapFrameX start receipt mismatch")
        except BaseException:
            self.abort_capture(None)
            raise
        return target, spec, name, prior, receipt, seconds

    def abort_capture(self, session):
        # The global stop endpoint cannot identify its owner. Never interrupt another user's recording.
        status = self.client.call("get_capture_status")
        if status["isCapturing"] or status["delayCountdownRunning"] or status["isLocked"]:
            raise RuntimeError("CapFrameX still busy. Check the timed session before retrying")

    def stop_capture(self, session):
        target, spec, name, prior, receipt, seconds = session
        finished = self.client.call("wait_for_capture_completion", timeout=seconds + 25, timeoutSec=seconds + 15)
        if finished["timedOut"] or finished["finalState"] != "Stopped":
            raise RuntimeError("CapFrameX did not finish")
        # A timer can expire before the record writer finishes. Never select 'latest'.
        deadline = time.monotonic() + 10
        while True:
            records = self.client.call("list_records", filter=_stem(target.exe), limit=100)
            ids = [r["id"] for r in records if r.get("comment") == name]
            if ids:
                break
            if time.monotonic() >= deadline:
                raise ValueError("no new CapFrameX record with this capture ID")
            time.sleep(.5)
        target.check()
        path = Path(ids[0]).resolve()
        if (len(ids) != 1 or path.parent != self.captures or path.name.casefold() in prior
                or path.suffix.lower() != ".json"):
            raise ValueError("ambiguous, external or stale CapFrameX record")
        payload = path.read_bytes()
        from uo.records import strict_json
        record = strict_json(payload.decode("utf-8-sig"))
        info = record["Info"]
        if (info["Comment"] != name or _stem(info["ProcessName"]) != _stem(target.exe)
                or info["AppVersion"] != self.version):
            raise ValueError("CapFrameX file identity mismatch")
        raw = self.directory / (name + ".raw.json")
        write_new(raw, payload)
        run = normalize(self.directory, name, target, spec, raw, frame_rows(record, target))
        run.update(receipt=receipt, warnings=["swap_chain_unreported"], original=path.name)
        return run
