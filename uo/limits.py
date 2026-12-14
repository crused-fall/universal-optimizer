"""Game and driver frame-limit adapters. Each writes one allowlisted scalar."""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path

import psutil

from uo import nvdrs
from uo.adapters import verify_evidence

TARGET = {"exe": nvdrs.EXE}
LIMITS = tuple(str(i) for i in range(30, 61))


def closed():
    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").casefold() in (nvdrs.EXE, "start_protected_game.exe"):
            raise ValueError("exit the game and its launcher first")


def label(state):
    return str(state["value"]) if state["value"] is not None else "absent"


class Limiter:
    def _target(self, target):
        if target["exe"].casefold() != nvdrs.EXE:
            raise ValueError("unexpected application")

    def capabilities(self, target):
        self._target(target)
        return dict(scope=self.key, allowed=list(LIMITS), permission="explicit_temporary",
                    conflicts=["other_limiter", "pending_restore"], timing="game_closed",
                    restart=True, readable=True, writable=True, verifiable=True, restorable=True)

    def snapshot(self, scope):
        if scope != self.key:
            raise ValueError("wrong scope")
        return self.read(TARGET)

    def validate(self, change):
        if change["key"] != self.key or change["after"] not in LIMITS:
            return ["unsupported_change"]
        if change["before"] != label(self.read(TARGET)):
            return ["baseline_conflict"]
        if change["after"] == change["before"]:
            return ["unchanged"]
        return []

    def apply(self, change, snapshot):
        closed()
        if self.validate(change) or snapshot != self.snapshot(self.key):
            raise ValueError("invalid change or stale snapshot")
        expected = self.expected(snapshot, int(change["after"]))
        self.write(snapshot, expected)
        if getattr(self, "on_committed", None):
            self.on_committed()
        if self.read(TARGET) != expected:
            raise ValueError("fresh readback mismatch")
        return dict(scope=self.key, expected=expected)

    def verify(self, receipt, evidence):
        if receipt["scope"] != self.key:
            raise ValueError("wrong receipt")
        state = self.read(TARGET)
        result = verify_evidence(label(receipt["expected"]), dict(evidence, readback=label(state)))
        result["verified"] &= self.matches(state, receipt["expected"])
        return result

    def matches(self, observed, expected):
        return observed == expected

    def restore(self, snapshot, receipt):
        closed()
        current = self.read(TARGET)
        if receipt["scope"] != self.key:
            raise ValueError("wrong receipt")
        if not self.matches(current, snapshot):
            if not self.matches(current, receipt["expected"]):
                return dict(status="conflict", observed=current)
            self.write(current, snapshot)
        latest = self.read(TARGET)
        return dict(status="restored" if self.matches(latest, snapshot) else "conflict",
                    observed=latest, exact=latest == snapshot)


def _field(data, key, pattern):
    prefix = rb"^[ \t]*" + key + rb"[ \t]*="
    found = list(re.finditer(prefix, data, re.M))
    if len(found) != 1:
        raise ValueError("missing or duplicate limit field")
    match = re.match(rb"[ \t]*(" + pattern + rb")[ \t]*\r?$", data[found[0].end():], re.M)
    if not match:
        raise ValueError("unexpected limit syntax")
    return match[1], found[0].end() + match.start(1)


def config(data, value=None):
    if _field(data, b"framerate_limit_enabled", b"true|false")[0] != b"true":
        raise ValueError("game's frame limiter is disabled")
    old, start = _field(data, b"framerate_limit", rb"[1-9][0-9]{1,2}")
    if not 30 <= int(old) <= 999:
        raise ValueError("unrecognized limit")
    if value is not None:
        if type(value) is not int or not 30 <= value <= 999:
            raise ValueError("invalid limit")
        return data[:start] + str(value).encode("ascii") + data[start + len(old):]
    return dict(value=int(old), origin="game", sha256=hashlib.sha256(data).hexdigest())


class GameLimit(Limiter):
    key = "game"

    def __init__(self):
        root = Path(os.environ["APPDATA"])
        self.path = root / "Arrowhead" / "Helldivers2" / "user_settings.config"

    def data(self):
        path = self.path
        if (not path.is_absolute() or path.resolve(strict=True) != path or not path.is_file()
                or path.stat().st_nlink != 1 or path.stat().st_size > 1024 * 1024):
            raise ValueError("unsafe game config path")
        return path.read_bytes()

    def read(self, target):
        self._target(target)
        return config(self.data())

    def peer(self):
        data = self.data()
        if _field(data, b"framerate_limit_enabled", b"true|false")[0] == b"false":
            return dict(origin="disabled", value=None)
        return config(data)

    def expected(self, snapshot, value):
        data = self.data()
        if config(data) != snapshot:
            raise ValueError("game file changed")
        return config(config(data, value))

    def matches(self, observed, expected):
        # The game may rewrite unrelated fields on exit. Never overwrite them.
        return observed["value"] == expected["value"] and observed["origin"] == expected["origin"]

    def write(self, current, desired):
        data = self.data()
        if current != config(data):
            raise ValueError("game config conflict")
        new = config(data, desired["value"])
        stream = tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=".uo-", delete=False)
        tmp = Path(stream.name)
        try:
            with stream:
                stream.write(new)
                stream.flush()
                os.fsync(stream.fileno())
            closed()
            if self.data() != data:
                raise ValueError("game config changed during write")
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)


class DriverLimit(Limiter):
    key = "nvapi"

    def read(self, target):
        self._target(target)
        with nvdrs.session() as driver:
            return driver.read()

    def expected(self, snapshot, value):
        # Round-trip in a discarded session. No DRS SaveSettings on this path.
        closed()
        with nvdrs.session() as driver:
            if driver.read() != snapshot:
                raise ValueError("profile changed")
            driver.set(dict(origin="user", value=value))
            staged = driver.read()
            if staged["origin"] != "user" or staged["value"] != value:
                raise ValueError("FRL staging failed")
            driver.set(snapshot)
            if driver.read() != snapshot:
                raise ValueError("cannot reproduce original FRL state")
            return staged

    def write(self, current, desired):
        with nvdrs.session() as driver:
            if driver.read() != current:
                raise ValueError("profile conflict")
            driver.set(desired)
            if driver.read() != desired:
                raise ValueError("FRL staging mismatch")
            closed()
            driver.save()
