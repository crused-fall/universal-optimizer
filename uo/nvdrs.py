"""Narrow x64 Windows binding to the NVIDIA driver settings API.

Public ABI from NVIDIA/nvapi (nvapi.h, nvapi_interface.h, NvApiDriverSettings.h).
Only the existing, single-application HELLDIVERS 2 profile is writable.
"""
from __future__ import annotations

import ctypes as c
import sys
from contextlib import contextmanager
from pathlib import Path

EXE = "helldivers2.exe"
PROFILE = "HELLDIVERS 2"
FRL = 0x10835002
U, H, W, DATA = c.c_uint32, c.c_void_p, c.c_wchar * 2048, c.c_ubyte * 4100
REF = c.byref


class Application(c.Structure):
    _fields_ = [("version", U), ("pre", U), ("name", W), ("friendly", W), ("launcher", W)]


class Profile(c.Structure):
    _fields_ = [("version", U), ("name", W), ("gpu", U), ("pre", U), ("apps", U), ("settings", U)]


class Setting(c.Structure):
    _pack_ = 4
    _fields_ = [("version", U), ("name", W), ("id", U), ("kind", U), ("location", U),
                ("pre", U), ("valid", U), ("default", DATA), ("data", DATA)]


def _v1(cls):
    return cls(c.sizeof(cls) | 0x10000)


def check_profile(name, apps, matched, handle, base, global_profile):
    if (not handle or not base or not global_profile or handle in (base, global_profile)
            or name != PROFILE or apps != 1 or matched.casefold() != EXE):
        raise ValueError("not the dedicated HELLDIVERS 2 profile")


def decode(setting):
    if setting.id != FRL or setting.kind != 0 or setting.location not in range(4):
        raise ValueError("unexpected FRL setting")
    origin = "inherited" if setting.location else ("predefined" if setting.pre else "user")
    return dict(origin=origin, value=int.from_bytes(setting.data[:4], "little"),
                location=setting.location, predefined=bool(setting.pre),
                default=int.from_bytes(setting.default[:4], "little") if setting.valid else None)


def _api():
    if sys.platform != "win32" or c.sizeof(H) != 8 or c.sizeof(Setting) != 12320:
        raise OSError("NVAPI requires Windows x64")
    system = c.create_unicode_buffer(32768)
    if not 0 < c.windll.kernel32.GetSystemDirectoryW(system, len(system)) < len(system):
        raise OSError("system directory unavailable")
    query = c.CDLL(str(Path(system.value) / "nvapi64.dll")).nvapi_QueryInterface
    query.argtypes, query.restype = [U], H

    def call(index, signature, *args, missing=False):
        ptr = query(index)
        if not ptr:
            raise OSError(f"missing NVAPI function {index:#x}")
        code = c.CFUNCTYPE(c.c_int, *signature)(ptr)(*args)
        if missing and code == -160:  # NVAPI_SETTING_NOT_FOUND
            return False
        if code:
            raise OSError(f"NVAPI {index:#x} returned {code}")
        return True

    return call


class _Session:
    def __init__(self, call, session):
        self.call, self.session = call, session
        self.profile, self.base, self.global_profile = H(), H(), H()
        app, info = _v1(Application), _v1(Profile)
        call(0xEEE566B2, [H, H, H, H], session, c.create_unicode_buffer(EXE, 2048),
             REF(self.profile), REF(app))
        call(0x61CD6FD6, [H, H, H], session, self.profile, REF(info))
        call(0xDA8466A0, [H, H], session, REF(self.base))
        call(0x617BFF9F, [H, H], session, REF(self.global_profile))
        check_profile(info.name, info.apps, app.name, self.profile.value, self.base.value,
                      self.global_profile.value)
        driver = U()
        call(0x2926AAAD, [H, H], REF(driver), c.create_string_buffer(64))
        self.driver = driver.value

    def _get(self, profile):
        setting = _v1(Setting)
        if not self.call(0x73BF8338, [H, H, U, H], self.session, profile, FRL, REF(setting), missing=True):
            return dict(origin="absent", value=None)
        return decode(setting)

    def read(self):
        return dict(profile=PROFILE, exe=EXE, driver=self.driver, base=self._get(self.base),
                    global_frl=self._get(self.global_profile), **self._get(self.profile))

    def set(self, state):
        args = self.session, self.profile
        if state["origin"] == "user":
            value = state["value"]
            if type(value) is not int or not 0 <= value <= 1023:
                raise ValueError("invalid FRL value")
            setting = _v1(Setting)
            setting.id = FRL
            setting.data[:4] = value.to_bytes(4, "little")
            self.call(0x577DD202, [H, H, H], *args, REF(setting))
        elif state["origin"] == "predefined":
            self.call(0x53F0381E, [H, H, U], *args, FRL)
        elif state["origin"] in ("absent", "inherited"):
            self.call(0xE4A26362, [H, H, U], *args, FRL)
        else:
            raise ValueError("unknown FRL origin")

    def save(self):
        self.call(0xFCBC7E14, [H], self.session)


@contextmanager
def session():
    call = _api()
    call(0x0150E828, [])
    handle = H()
    try:
        call(0x0694D52E, [H], REF(handle))
        try:
            call(0x375DBD6B, [H], handle)
            yield _Session(call, handle)
        finally:
            call(0xDAD9CFF8, [H], handle)
    finally:
        call(0xD22BDD7E, [])
