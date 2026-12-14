"""Pinned graphics assets. Read data only, never load libraries or run installers."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from uo import bench
from uo.settings import _digest, _safe

ARCHIVE = "77e3ed76bed04e1fb32bacb5a72799ff172f3da22ed5231c0cf3e84fe6761662"
OPT = "OptiScaler.dll"
INI = "OptiScaler.ini"
SR = "nvngx_dlss.dll"
OPT_VERSION = "0.9.5"
NEW_VERSION = "310.9.16.0"
ORIGINAL = "139f682991c40b36695f0e9d8993901d276e0e7b1eefd5e5c88d74ae714020d4"
PINS = {
    OPT: "e2300905b2b7e6e14c8c4b02c0c555c4582fafc92a2e36e117ce027b7e259d59",
    INI: "4f3314dc1fc4ecad800b2ce99c2adf972eda3954504dc3a273487ddaab75924d",
    SR: "d00b5b0ab29c3ca101b70c3a5ecb3a01b7ef33766a3383a28a18623083e6123e",
}
SR_BLOB = "23c4672e4a31ef303e8f98ff4f0d146bd1718ccf"


def checked(path, expected):
    path = _safe(path)
    if not path.is_file() or path.stat().st_size > 128 * 1024**2:
        raise ValueError("invalid asset")
    data = path.read_bytes()
    if _digest(data) != expected:
        raise ValueError(f"checksum mismatch for {path.name}")
    return data


def system(name, *args, **kwargs):
    if sys.platform != "win32":
        raise OSError("Windows graphics tooling required")
    exe = Path(os.environ["SystemRoot"]) / "System32" / name
    return subprocess.run([str(exe), *args], check=True, timeout=60, capture_output=True,
                          creationflags=subprocess.CREATE_NO_WINDOW, **kwargs).stdout


def powershell(script, **env):
    output = system("WindowsPowerShell/v1.0/powershell.exe", "-NoProfile", "-NonInteractive",
                    "-Command", "$ErrorActionPreference='Stop';"
                    "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);" + script,
                    env={**os.environ, **env, "PSModulePath": str(Path(os.environ["SystemRoot"])
                             / "System32/WindowsPowerShell/v1.0/Modules")})
    return json.loads(output.decode("utf-8-sig"))


def signed_version(path):
    data = powershell("""
    $file=Get-Item -LiteralPath $env:UO_GRAPHICS_FILE
    $sig=Get-AuthenticodeSignature -LiteralPath $file.FullName
    $v=$file.VersionInfo
    [pscustomobject]@{valid=($sig.Status -eq 'Valid');name=$sig.SignerCertificate.Subject;
        version=(@($v.FileMajorPart,$v.FileMinorPart,$v.FileBuildPart,$v.FilePrivatePart) -join '.')
    } | ConvertTo-Json -Compress
    """, UO_GRAPHICS_FILE=str(_safe(path)))
    if not data["valid"] or not data["name"].startswith("CN=NVIDIA Corporation,"):
        raise ValueError("expected a valid NVIDIA signature")
    return data["version"]


def store():
    return _safe(bench.WORKSPACE.resolve() / ".local/tools/graphics-v1")


def read(name):
    return checked(store() / name, PINS[name])


def catalog():
    result = []
    for name, expected in PINS.items():
        path = _safe(store() / name)
        state = "missing"
        if path.exists():
            try:
                read(name)
                state = "verified"
            except ValueError:
                state = "mismatch"
        result.append(dict(file=name, version=NEW_VERSION if name == SR else OPT_VERSION,
                           sha256=expected, state=state))
    return result


def prepare(archive=None, sr=None):
    """Import only recognized releases. No network, registry, installer or user-selected commands."""
    if not archive and not sr:
        raise ValueError("choose a local OptiScaler archive or NVIDIA SR library")
    data = {}
    folder = store()
    folder.mkdir(parents=True, exist_ok=True)
    if archive:
        # 7z requires a seekable handle. Hash and extract using the same open file.
        with _safe(Path(archive).absolute()).open("rb") as stream:
            if _digest(stream.read(80 * 1024**2)) != ARCHIVE:
                raise ValueError("not the pinned upstream archive")
            for name in (OPT, INI):
                stream.seek(0)
                data[name] = system("tar.exe", "-xOf", "-", name, stdin=stream)
    if sr:
        path = Path(sr).absolute()
        if path.name.lower() != SR:
            raise ValueError("expected the DLSS Super Resolution library")
        raw = checked(path, PINS[SR])
        oid = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
        if oid != SR_BLOB or signed_version(path) != NEW_VERSION:
            raise ValueError("wrong NVIDIA release")
        data[SR] = raw
    for name, payload in data.items():
        if _digest(payload) != PINS[name]:
            raise ValueError(f"unrecognized {name}")
        path = _safe(folder / name)
        if not path.exists():
            with path.open("xb") as out:
                out.write(payload)
                out.flush()
                os.fsync(out.fileno())
        read(name)
    return catalog()
