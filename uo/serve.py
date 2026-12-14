"""Local MCP server for Universal Optimizer. Stdio only, read-only by default.

    uo serve
    uo serve --allow-restore <trial-id>

One startup grant at most, bound to exactly one operation. Never forward client
arguments as shell commands, arbitrary file paths or executable names.
"""
from __future__ import annotations

import argparse
import threading
import time
import uuid
from typing import Any, Literal

from uo import bench, decision, settings
from uo.capture import PresentMon, identify
from uo.settings import Trials, _id, _load, _lock, _safe


class Permission:
    """Issued only by the local process owner. Never constructed from an MCP request."""

    def __init__(self, operation=None, values=()):
        self.operation = operation
        self.values = tuple(values)
        self.expires = time.monotonic() + 600
        self.lock = threading.Lock()

    def take(self, name, *values):
        from mcp.server.mcpserver.exceptions import ToolError
        with self.lock:
            if name != self.operation or self.values != values or time.monotonic() >= self.expires:
                raise ToolError("operation requires a matching local one-use grant")
            self.operation = None
            return self.values


def _trial(action, *args, **kwargs):
    root = decision.root()
    with _lock(root):
        return action(Trials(root), *args, **kwargs)


def results(record_id):
    if record_id == "demo":
        return decision.replay(record_id)
    folder = _safe(decision.root() / _id(record_id))
    if (folder / "quality.json").is_file():
        from uo.quality import classify
        review = _load(folder / "quality.json")
        if review["id"] != record_id or review["kind"] != "quality":
            raise ValueError("invalid review")
        return dict(review, status=classify(review))
    if (folder / "plan.json").is_file():
        return decision.replay(record_id)
    if (folder / "observation.json").is_file():
        return dict(submitted=decision.analyze(record_id), displayed=decision.analyze(record_id, "displayed"))
    intent = _load(folder / "intent.json")
    if intent.get("request", {}).get("kind") == "graphics":
        from uo.graphics import report
        return report(record_id)
    if intent["id"] != record_id or intent["kind"] != "limit":
        raise ValueError("unsupported record")
    pending = Trials(decision.root()).status().get("id") == record_id
    status = "recovery_required" if pending else "unknown"
    for name in ("receipt", "retention", "restoration"):
        if (folder / f"{name}.json").is_file():
            status = _load(folder / f"{name}.json")["status"]
    return dict(id=record_id, change=intent["plan"]["change"], status=status, pending=pending,
                verifications=[dict(observation=v["observation"]["id"], status=v["status"], reasons=v["reasons"])
                               for v in (_load(p) for p in sorted(folder.glob("verification-*.json")))])


def make_server(grant=None):
    from mcp.server import MCPServer
    from mcp.types import ToolAnnotations

    grant = grant or Permission()
    app = MCPServer("universal-optimizer", version="1.0.0", log_level="WARNING",
                    instructions="Prefer read-only evidence. A proposal does not grant permission.")
    read = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    mutate = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

    @app.tool(annotations=read)
    def uo_discover_game(game: str = "") -> dict[str, Any]:
        """Find catalog games and matching active processes without launching them."""
        return decision.discover(game)

    @app.tool(annotations=read)
    def uo_get_capabilities(game: str) -> dict[str, Any]:
        """Return supported adapters and constraints, not a live write authorization."""
        return decision.capabilities(game)

    @app.tool(annotations=read)
    def uo_query_compatibility(game: str = "", build: str = "", driver: str = "",
                               hardware: str = "", scope: str = "") -> dict[str, Any]:
        """Query versioned local evidence. Partial matches do not imply compatibility."""
        return dict(decision.library(game, build, driver, hardware, scope), local=decision.findings(game))

    @app.tool(annotations=read)
    def uo_analyze_performance(record_id: str, basis: str = "submitted") -> dict[str, Any]:
        """Recompute a workspace observation by ID using submitted, displayed or rendered intervals."""
        return decision.analyze(record_id, basis)

    @app.tool(annotations=read)
    def uo_create_plan(record_id: str, fps: float, min_low: float = 0, basis: str = "submitted",
                       min_gain_pct: float = 0, require_quality: bool = True, max_latency_ms: float | None = None,
                       cap: float | None = None, build: str = "", driver: str = "", hardware: str = "",
                       scope: str = "") -> dict[str, Any]:
        """Propose at most one player-controlled test. No changes are applied."""
        return decision.propose(record_id, fps, min_low, basis, min_gain_pct=min_gain_pct,
                                require_quality=require_quality, max_latency_ms=max_latency_ms, cap=cap,
                                build=build, driver=driver, hardware=hardware, scope=scope)

    @app.tool(annotations=mutate)
    def uo_run_experiment(record_id: str, action: Literal["replay", "verify"] = "replay",
                          baseline: str = "", observation: str = "") -> dict[str, Any]:
        """Replay a recorded series or 'demo'. Verify a pending trial only with a matching local grant."""
        if action == "replay":
            return decision.replay(record_id)
        grant.take("verify", record_id, baseline, observation)
        return _trial(Trials.verify, record_id, baseline, observation)

    @app.tool(annotations=mutate)
    def uo_capture(pid: int, seconds: int, scene: str) -> dict[str, Any]:
        """Two passive PresentMon rounds bound to the locally approved game process, duration and scene."""
        from uo.record import collect
        identity = grant.values[0] if grant.operation == "capture" else None
        grant.take("capture", identity if identity and identity.pid == pid else None, seconds, scene)
        identity.check()
        folder = decision.root() / uuid.uuid4().hex
        folder.mkdir(parents=True)
        report = collect(folder, PresentMon(folder), identity, seconds, rounds=2, scene=scene)
        return dict(id=folder.name, status=report["status"])

    @app.tool(annotations=mutate)
    def uo_apply_limit(scope: Literal["game", "nvapi"], fps: int) -> dict[str, Any]:
        """Apply one locally approved temporary HELLDIVERS 2 limit after the game exits."""
        fingerprint = grant.values[2] if grant.operation == "apply" else None
        grant.take("apply", scope, str(fps), fingerprint)
        return _trial(Trials.apply, settings.ADAPTERS[scope](), str(fps), fingerprint)

    @app.tool(annotations=read)
    def uo_get_results(record_id: str) -> dict[str, Any]:
        """Read a trial, quality review, verified observation or recomputed series by ID."""
        return results(record_id)

    @app.tool(annotations=read)
    def uo_graphics_catalog() -> dict[str, Any]:
        """List locally verified graphics assets and pending trials. Deployment is CLI only."""
        from uo import graphics
        return dict(assets=graphics.assets.catalog(), recovery=graphics.status(),
                    offline_game=graphics.EXE, build=graphics.BUILD, profiles=list(graphics.PROFILES))

    @app.tool(annotations=read)
    def uo_recovery_status() -> dict[str, Any]:
        """Return the pending trial ID without modifying settings."""
        from uo import graphics
        state = Trials(decision.root()).status()
        other = graphics.status()
        return dict(status=state["status"] if other["status"] == "clear" else other["status"],
                    id=state.get("id"), graphics=other)

    @app.tool(annotations=mutate)
    def uo_commit_changes(trial: str, baseline: str, observation: str) -> dict[str, Any]:
        """Keep one already-applied and verified limit only with explicit separate approval. No Git operations."""
        approved = grant.take("keep", trial, baseline, observation)
        return _trial(Trials.retain, trial, baseline, observation, approved=approved)

    @app.tool(annotations=mutate)
    def uo_restore(trial: str) -> dict[str, Any]:
        """Restore one explicitly approved trial after exit. Refuse conflicts."""
        grant.take("restore", trial)
        return _trial(Trials.restore, trial)

    return app


def permission(args):
    for name in ("keep", "verify", "restore", "capture", "apply"):
        values = getattr(args, "allow_" + name)
        if not values:
            continue
        if name == "capture":
            pid, seconds, scene = values
            if not pid.isdecimal() or not 12 <= int(seconds) <= 300 or not 1 <= len(scene) <= 96:
                raise ValueError("expected PID, 12..300 seconds and a scene")
            values = (identify(pid), int(seconds), scene)
        elif name == "apply":
            scope, fps, fingerprint = values
            if scope not in settings.ADAPTERS or settings.inspect(
                    settings.ADAPTERS[scope](), fps)["fingerprint"] != fingerprint:
                raise ValueError("unapproved or stale change")
        else:
            values = tuple(_id(k) for k in values)
        return Permission(name, values)
    return Permission()


def serve(args):
    try:
        make_server(permission(args)).run(transport="stdio")
    except (ValueError, OSError) as exc:
        bench.die(str(exc))


def register(sub):
    p = sub.add_parser("serve", help="local MCP server over stdio",
                       description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    grants = p.add_mutually_exclusive_group()
    grants.add_argument("--allow-restore", nargs=1, metavar="TRIAL")
    grants.add_argument("--allow-apply", nargs=3, metavar=("SCOPE", "FPS", "FINGERPRINT"))
    grants.add_argument("--allow-capture", nargs=3, metavar=("PID", "SECONDS", "SCENE"))
    for name in ("keep", "verify"):
        grants.add_argument("--allow-" + name, nargs=3, metavar=("TRIAL", "BASELINE", "OBSERVATION"))
    p.set_defaults(func=serve)
