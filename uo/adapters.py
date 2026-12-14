"""Independent protocols for capture, file import and settings. No system backends here."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from uo.records import CaptureSpec, Change, Evidence, MeasuredRun, Round, Target

if TYPE_CHECKING:
    from uo.capture import Identity


@runtime_checkable
class CaptureAdapter(Protocol):
    source: str
    version: str

    def start_capture(self, target: Identity, spec: CaptureSpec) -> object: ...
    def stop_capture(self, session: object) -> MeasuredRun: ...


@runtime_checkable
class ImportAdapter(Protocol):
    def load(self, source: Path, metadata: Round) -> MeasuredRun: ...


@runtime_checkable
class OptimizationAdapter(Protocol):
    def capabilities(self, target: Target) -> dict: ...
    def read(self, target: Target) -> dict: ...
    def snapshot(self, scope: str) -> dict: ...
    def validate(self, change: Change) -> list[str]: ...
    def apply(self, change: Change, snapshot: dict) -> dict: ...
    def verify(self, receipt: dict, evidence: Evidence) -> dict: ...
    def restore(self, snapshot: dict, receipt: dict) -> dict: ...


def verify_evidence(expected: str, evidence: Evidence) -> dict:
    readback, runtime = evidence.get("readback"), evidence.get("runtime")
    return dict(requested=expected, readback=readback, runtime=runtime,
                source=evidence.get("source"), verified=expected == readback == runtime
                and bool(evidence.get("source")))


class MemorySettings:
    """One synthetic setting. The original value and its origin form a single state."""

    def __init__(self, key: str, value: str, allowed: tuple[str, ...], origin="inherited"):
        self.key, self.allowed = key, allowed
        self.state = dict(value=value, origin=origin)

    def capabilities(self, target: Target) -> dict:
        return dict(scope=self.key, allowed=list(self.allowed), permission="memory", conflicts=[],
                    timing="between_runs", restart=False, readable=True, writable=True,
                    verifiable=True, restorable=True)

    def read(self, target: Target) -> dict:
        return self.state.copy()

    def snapshot(self, scope: str) -> dict:
        if scope != self.key:
            raise ValueError("wrong scope")
        return self.state.copy()

    def validate(self, change: Change) -> list[str]:
        if change["key"] != self.key or change["after"] not in self.allowed:
            return ["unsupported_change"]
        return [] if self.state["value"] == change["before"] else ["baseline_conflict"]

    def apply(self, change: Change, snapshot: dict) -> dict:
        if self.validate(change) or self.state != snapshot:
            raise ValueError("setting changed after snapshot")
        self.state = dict(value=change["after"], origin="simulation")
        return dict(scope=self.key, expected=self.state.copy())

    def verify(self, receipt: dict, evidence: Evidence) -> dict:
        return verify_evidence(receipt["expected"]["value"], evidence)

    def restore(self, snapshot: dict, receipt: dict) -> dict:
        if receipt["scope"] != self.key or self.state not in (snapshot, receipt["expected"]):
            return dict(status="conflict", observed=self.state.copy())
        self.state = snapshot.copy()
        return dict(status="restored", observed=self.state.copy())
