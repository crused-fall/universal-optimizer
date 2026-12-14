"""Offline graphics trials for one recognized Steam build. No game launch or injection tools.

    uo graphics catalog
    uo graphics prepare --archive <release.7z> --sr <nvngx_dlss.dll>
    uo graphics inspect <game>
    uo graphics lab <game> opti58
    uo graphics review <log-relative-to-runs>
    uo graphics status

Lab uses only a workspace copy. Actual deployment requires separate per-trial
permission, a one-use approval ticket, a closed game and explicit offline confirmation.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import psutil

from uo import bench, graphics_assets as assets, plan
from uo.capture import identify
from uo.experiment import _local
from uo.records import VERSION, dumps, scene_label
from uo.settings import approval_for, _digest, _id, _load, _lock, _note, _safe, _save

APP = "1903340"
BUILD = "23765773"
EXE = "SandFall-Win64-Shipping.exe"
BIN = Path("Sandfall/Binaries/Win64")
SR = Path("Sandfall/Plugins/NVIDIA/DLSS/Binaries/ThirdParty/Win64") / assets.SR
PROXY = BIN / "dxgi.dll"
CONFIG = BIN / assets.INI
EXE_HASH = "218a2478aad5b3a1674b5d7097ec1ac4f994abb95466f9da1407fcd39d639618"
PROFILES = {"opti58": "1.724", "opti625": "1.60", "rcas58": "1.724", "sr3109": None}
SWAP = "sr3109"


def _runs():
    return _safe(bench.WORKSPACE.resolve() / "runs")


def _marker():
    return _safe(_runs() / ".graphics-pending.json")


def status():
    state = _load(_marker()) if _marker().exists() else {}
    labs, damaged = [], []
    for marker in _runs().glob("*/pending.json"):
        folder = marker.parent
        if not re.fullmatch("[0-9a-f]{32}", folder.name):
            continue
        labs.append(folder.name)
        try:
            if (_load(marker).get("id") != folder.name or not _safe(folder / "copy").is_dir()
                    or _load(folder / "intent.json").get("lab") is not True):
                damaged.append(folder.name)
        except (OSError, ValueError, AttributeError):
            damaged.append(folder.name)
    return dict(status="recovery_required" if state or labs else "clear",
                id=state.get("id"), pending_labs=sorted(labs), damaged_labs=sorted(damaged))


def _closed():
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() in (EXE.lower(), "expedition33_steam.exe"):
            raise ValueError("exit Expedition 33 and its launcher")


def _file(path):
    if not path.exists() and not path.is_symlink():
        return None
    if not _safe(path).is_file() or path.stat().st_size > 512 * 1024**2:
        raise ValueError("unexpected graphics file")
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            h.update(chunk)
    return h.hexdigest()


def _identity(game):
    if (not game.is_absolute() or _safe(game).name != "Expedition 33"
            or game.parent.name != "common" or game.parent.parent.name != "steamapps"):
        raise ValueError("expected the Steam Expedition 33 directory")
    acf = _safe(game.parent.parent / f"appmanifest_{APP}.acf").read_text(encoding="utf-8-sig")
    for key, value in (("appid", APP), ("buildid", BUILD), ("installdir", game.name)):
        if re.findall(r'^\s*"' + key + r'"\s*"([^"]+)"\s*$', acf, re.M | re.I) != [value]:
            raise ValueError("unknown or changed Steam build")
    if _file(game / BIN / EXE) != EXE_HASH:
        raise ValueError("unknown executable")
    return dict(app=APP, build=BUILD, exe=EXE, sha256=EXE_HASH)


def _guard(game, report=None):
    from um.scan import Index
    identity = _identity(game)
    report = report or plan.plan(str(game))
    if (report.get("scan_incomplete") or report.get("mixed") or report.get("anti_cheat") != [] or report.get("online_warning") or report.get("layers_installed") != {}
            or Index(game).truncated or Path(report["path"]).resolve() != game):
        raise ValueError("blocked by game, layer or scan safety checks")
    if _file(game / SR) != assets.ORIGINAL:
        raise ValueError("unexpected original DLSS SR library")
    _clear_slots(game)
    return identity


def _clear_slots(game):
    directory = _safe(game / BIN)
    conflicts = plan.WRAPPABLE | set(plan.LAYERS) | {
        "plugins", "optiscaler", "optiscaler.dll", "optiscaler.log", "reshade-shaders", "mods"
    }
    if any(p.name.lower() in conflicts or p.suffix.lower() == ".asi" for p in directory.iterdir()):
        raise ValueError("existing graphics layer or conflicting file")


def inspect(game):
    info = plan.plan(str(game))
    result = dict(target=info.get("name"), upscalers=info.get("upscalers", {}),
                  layers=info.get("layers_installed", {}), anti_cheat=info.get("anti_cheat"),
                  profiles=[], write_authorized=False)
    if info.get("anti_cheat") != [] or info.get("online_warning") or info.get("layers_installed") != {}:
        return dict(result, reason="protected_or_conflicting")
    try:
        result["identity"] = _guard(game, info)
        result["sr_version"] = assets.signed_version(game / SR)
        result["profiles"] = list(PROFILES)
        result["estimated_lab_bytes"] = {key: _lab_size(game, key) for key in PROFILES}
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        result["reason"] = str(exc)
    return result


def configuration(template, profile, log):
    """Preserve the upstream INI, editing only explicit keys that occur exactly once."""
    ratio = PROFILES[profile]
    if not ratio or any(x in str(log) for x in "\r\n;#"):
        raise ValueError("invalid configuration")
    edits = {
        "Upscalers": {"Dx12Upscaler": "dlss"},
        "Inputs": {"EnableDlssInputs": "true", "EnableXeSSInputs": "false", "EnableFsr2Inputs": "false",
                   "EnableFsr3Inputs": "false", "EnableFfxInputs": "false"},
        "DLSS": {"Enabled": "true", "UseGenericAppIdWithDlss": "false"},
        "FrameGen": {"Enabled": "false", "FGInput": "nofg", "FGOutput": "nofg"},
        "Menu": {"OverlayMenu": "true"},
        "Hotfix": {"CheckForUpdate": "false", "DisableOverlays": "false"},
        "Plugins": {"LoadAsiPlugins": "false"},
        "NvApi": {"OverrideNvapiDll": "false"},
        "Spoofing": dict.fromkeys(("StreamlineSpoofing", "Dxgi", "Vulkan", "SpoofHAGS", "Registry", "User32"),
                                  "false"),
        "Log": {"LogToFile": "true", "LogLevel": "1", "LogFileName": str(log),
                "LogAsync": "true", "LogToConsole": "false"},
        "UpscaleRatio": {"UpscaleRatioOverrideEnabled": "true", "UpscaleRatioOverrideValue": ratio},
        "ProcessFilter": {"TargetProcessName": EXE},
    }
    if profile == "rcas58":
        edits.update(CAS={"Enabled": "true"}, Sharpness={"OverrideSharpness": "true", "Sharpness": "0.30"})
    lines = template.decode("utf-8-sig").splitlines()
    section = ""
    seen = set()
    for index, line in enumerate(lines):
        if line.startswith("["):
            section = line.strip("[]")
        key = line.partition("=")[0]
        if key not in edits.get(section, {}):
            continue
        if (section, key) in seen or "=" not in line:
            raise ValueError("ambiguous OptiScaler template")
        seen.add((section, key))
        lines[index] = f"{key}={edits[section][key]}"
    if len(seen) != sum(map(len, edits.values())):
        raise ValueError("unsupported OptiScaler template")
    return ("\r\n".join(lines) + "\r\n").encode("utf8")


def _plan(game, profile):
    if profile not in PROFILES:
        raise ValueError("unknown profile")
    info = _guard(game)
    if profile == SWAP:
        if (assets.signed_version(game / SR) != "310.2.1.0"
                or assets.signed_version(assets.store() / assets.SR) != assets.NEW_VERSION):
            raise ValueError("wrong signed SR release")
    pins = {k: _digest(assets.read(k)) for k in ([assets.SR] if profile == SWAP else [assets.OPT, assets.INI])}
    request = dict(version=VERSION, kind="graphics", directory=str(game), identity=info,
                   files={p.as_posix(): ("replace" if p == SR else "create") for p in _slots(profile)},
                   profile=profile, assets=pins, original_sr=assets.ORIGINAL, temporary=True)
    if profile != SWAP:
        request["template_sha256"] = _digest(configuration(assets.read(assets.INI), profile,
                                                           Path("TRIAL/OptiScaler.log")))
    return request


def proposal(game, profile):
    request = _plan(game, profile)
    return dict(request, plan_sha256=_digest(dumps(request).encode()), fingerprint=approval_for(request))


def _changes(profile, folder):
    if profile == SWAP:
        return {SR: assets.read(assets.SR)}
    return {CONFIG: configuration(assets.read(assets.INI), profile, folder / "OptiScaler.log"),
            PROXY: assets.read(assets.OPT)}


def _archive(folder, before):
    from um import backup
    home = bench.WORKSPACE.resolve() / ".local/um"
    if _safe(home) != Path(os.environ.get("UM_HOME", "")).resolve():
        raise ValueError("expected workspace UM_HOME")
    _safe(home / "backups" / ("graphics-" + folder.name))
    with contextlib.redirect_stdout(io.StringIO()):
        path = backup.create(str(before), name="graphics-" + folder.name)
    return path.relative_to(bench.WORKSPACE.resolve()).as_posix()


def _slots(profile):
    return (SR,) if profile == SWAP else (CONFIG, PROXY)


def _stage(path, trial):
    # Leave room for the deep UE plugin layout under Windows MAX_PATH.
    suffix = _digest((trial + path.name).encode())[:16]
    return _safe(path.with_name(f".uo-{suffix}.tmp"))


def _publish(path, payload, previous, trial):
    """Stage adjacent to the target and recheck before replacing the pinned original."""
    stage = _stage(path, trial)
    identity = None
    try:
        with stage.open("xb") as out:
            identity = _file_id(stage)
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
        if (_file_id(stage) != identity or _file(stage) != _digest(payload)
                or _file(path) != previous):
            raise ValueError("file changed during staging")
        if previous is None:
            # Exclusive publication. Never replace a newly appeared third-party file.
            if os.name == "nt":
                stage.rename(path)
                stage = None
            else:
                os.link(stage, path)
        else:
            os.replace(stage, path)
            stage = None
        return identity
    finally:
        if identity and stage and stage.exists():
            # POSIX publication temporarily gives our inode two links.
            current = stage.lstat()
            if [current.st_dev, current.st_ino] == identity:
                stage.unlink()


def _file_id(path):
    stat = _safe(path).stat()
    if not stat.st_ino:
        raise ValueError("file identity unavailable")
    return [stat.st_dev, stat.st_ino]


def _snapshot(folder, target, profile, payloads):
    before = folder / "before"
    before.mkdir()
    items = {}
    for rel in _slots(profile):
        previous = assets.ORIGINAL if rel == SR else None
        path = _safe(target / rel)
        if _file(path) != previous:
            raise ValueError("original target mismatch")
        if previous:
            copy = before / rel.name
            copy.write_bytes(assets.checked(path, previous))
            assets.checked(copy, previous)
        items[rel.as_posix()] = dict(before=previous, after=_digest(payloads[rel]))
    _save(before / "scope.json", items)
    return items, _archive(folder, before)


def _apply(folder, request, lab):
    trial, profile = _id(folder.name), request["profile"]
    game = Path(request["directory"])
    if lab:
        target = _safe(folder / "copy")
        (target / BIN).mkdir(parents=True)
        (target / SR).parent.mkdir(parents=True)
        (target / SR).write_bytes(assets.checked(game / SR, assets.ORIGINAL))
    else:
        target = game
        _closed()
        _identity(game)
    _clear_slots(target)
    if _file(target / SR) != assets.ORIGINAL:
        raise ValueError("original SR changed")
    payloads = _changes(profile, folder)
    items, archive = _snapshot(folder, target, profile, payloads)
    intent = dict(version=VERSION, id=trial, lab=lab, created_ns=time.time_ns(),
                  request=request, files=items, backup=archive,
                  directory_id=_file_id(target), ownership_required=True)
    _save(folder / "intent.json", intent)
    _note(folder, f"{profile} lab={lab} backup {archive} files {items}. Restore with uo graphics restore {trial}")
    marker = (folder / "pending.json") if lab else _marker()
    if marker.exists() or (folder / "OptiScaler.log").exists():
        raise ValueError("pending change or stale log")
    _save(marker, dict(id=trial, sha256=_digest(dumps(intent).encode())))
    try:
        for rel, data in payloads.items():
            if not lab:
                _closed()
            identity = _publish(_safe(target / rel), data, items[rel.as_posix()]["before"], trial)
            _save(folder / (rel.name + ".owned.json"), dict(id=trial, file_id=identity,
                                                            digest=items[rel.as_posix()]["after"]))
            _note(folder, "placed " + rel.as_posix())
        if any(_file(target / rel) != _digest(payload) for rel, payload in payloads.items()):
            raise ValueError("readback failed")
        receipt = dict(id=trial, profile=profile, status="applied", applied_ns=time.time_ns(),
                       lab=lab, hashes={rel.as_posix(): _file(target / rel) for rel in payloads})
        _save(folder / "receipt.json", receipt)
        return receipt
    except BaseException:
        restore(trial)
        raise


class GraphicsAdapter:
    """The operator selects the local path and permission. The change contains a profile only."""

    def __init__(self, game, *, lab=True, approval=None, offline=False):
        self.game = game
        self.lab, self.approval, self.offline = lab, approval, offline

    def capabilities(self, target):
        if target["exe"].casefold() != EXE.casefold() or target["build"] != BUILD:
            raise ValueError("unsupported game or build")
        return dict(scope="graphics", allowed=list(PROFILES), permission="workspace" if self.lab
                    else "explicit_temporary", timing="copy" if self.lab else "game_closed",
                    conflicts=["online", "anti_cheat", "other_layer", "pending_restore"],
                    restart=not self.lab, readable=True, writable=True, verifiable=not self.lab,
                    restorable=True, temporary=True)

    def read(self, target):
        self.capabilities(target)
        return dict(identity=_identity(self.game), sr=_file(self.game / SR),
                    proxy=_file(self.game / PROXY), config=_file(self.game / CONFIG))

    def snapshot(self, scope):
        if scope != "graphics":
            raise ValueError("wrong scope")
        if not self.lab and _marker().exists():
            raise ValueError("pending trial")
        current = self.read(dict(exe=EXE, build=BUILD))
        if current["sr"] != assets.ORIGINAL or current["proxy"] or current["config"]:
            raise ValueError("expected native graphics files")
        return current

    def validate(self, change):
        if (change["key"] != "graphics" or change["before"] != "native"
                or change["after"] not in PROFILES):
            return ["unsupported_change"]
        if not self.lab and (_marker().exists() or not self.offline or not self.approval):
            return ["pending trial or missing explicit offline approval"]
        return []

    @staticmethod
    def _original(request):
        return dict(identity=request["identity"], sr=request["original_sr"], proxy=None, config=None)

    def apply(self, change, snapshot):
        errors = self.validate(change)
        if errors:
            raise ValueError(", ".join(errors))
        if not self.lab:
            _closed()
        request = _plan(self.game, change["after"])
        if snapshot != self._original(request):
            raise ValueError("invalid or changed snapshot")
        if not self.lab:
            approval_for(request, self.approval, consume=True)
        return _execute(request, self.lab)

    def _bind(self, receipt):
        folder = _safe(_runs() / _id(receipt["id"]))
        intent = _load(folder / "intent.json")
        request = intent["request"]
        if (intent["lab"] != self.lab or request["directory"] != str(self.game)
                or receipt["profile"] != request["profile"]):
            raise ValueError("receipt outside adapter scope")
        return request

    def verify(self, receipt, evidence):
        self._bind(receipt)
        if self.lab:
            return report(receipt["id"])
        return verify(receipt["id"], evidence.get("source"))

    def restore(self, snapshot, receipt):
        request = self._bind(receipt)
        if snapshot != self._original(request):
            raise ValueError("wrong original snapshot")
        return restore(receipt["id"])


def deploy(game, profile, *, lab, approval=None, offline=False):
    adapter = GraphicsAdapter(game, lab=lab, approval=approval, offline=offline)
    return adapter.apply(dict(key="graphics", before="native", after=profile), adapter.snapshot("graphics"))


def _lab_size(game, profile):
    # Include the working copy, snapshots, ZIP, staged payload and a small journal allowance.
    original = _safe(game / SR).stat().st_size
    payload = sum(_safe(assets.store() / name).stat().st_size for name in (
        (assets.SR,) if profile == SWAP else (assets.OPT, assets.INI)) if (assets.store() / name).is_file())
    return original * (4 if profile == SWAP else 1) + payload + 2**20


def _execute(request, lab):
    profile = request["profile"]
    folder = _safe(_runs() / uuid.uuid4().hex)
    if lab:
        required = _lab_size(Path(request["directory"]), profile)
        if shutil.disk_usage(_runs() if _runs().is_dir() else bench.WORKSPACE).free < required:
            raise OSError(f"workspace lab needs approximately {required} free bytes")
    folder.mkdir(parents=True)
    receipt = _apply(folder, request, lab)
    if lab:
        try:
            target = folder / "copy"
            if profile == SWAP:
                receipt["staged_version"] = assets.signed_version(target / SR)
                if receipt["staged_version"] != assets.NEW_VERSION:
                    raise ValueError("unexpected staged library")
            else:
                if (target / CONFIG).read_bytes() != _changes(profile, folder)[CONFIG]:
                    raise ValueError("unexpected configuration")
        finally:
            report = restore(folder.name)
        receipt["estimated_lab_bytes"] = required
        receipt["restoration"] = report
        receipt["status"] = "lab_passed" if report["status"] == "restored" else "conflict"
        receipt["runtime"] = "not_run"
        _save(folder / "lab.json", receipt)
    return receipt


def _active(folder, *, cleanup=False):
    intent = _load(folder / "intent.json")
    lab = intent["lab"]
    marker = (folder / "pending.json") if lab else _marker()
    state = _load(marker)
    if (state["id"] != folder.name or intent["id"] != folder.name or intent["version"] != VERSION
            or type(lab) is not bool or state["sha256"] != _digest(dumps(intent).encode())):
        raise ValueError("invalid trial or modified intent")
    request = intent["request"]
    if (request.get("kind") != "graphics" or request["profile"] not in PROFILES
            or set(intent["files"]) != {rel.as_posix() for rel in _slots(request["profile"])}):
        raise ValueError("unrecognized operation")
    target = _safe(folder / "copy") if lab else Path(request["directory"])
    if intent.get("directory_id") and _file_id(target) != intent["directory_id"]:
        raise ValueError("trial directory changed")
    # A game update may change the EXE. Only remove our own additions on the
    # original directory, never restore a previous SR into an updated build.
    remove_only = cleanup and request["profile"] != SWAP and intent.get("ownership_required")
    if not lab and not remove_only and _identity(target) != request["identity"]:
        raise ValueError("game changed since deployment")
    return intent, target, marker


def _owned(folder, intent, target, rel):
    path = folder / (rel.name + ".owned.json")
    if not intent.get("ownership_required"):
        return False
    return (path.is_file() and _load(path) == dict(id=folder.name, file_id=_file_id(target / rel),
            digest=intent["files"][rel.as_posix()]["after"]))


def restore(trial, *, remove_owned_proxy=False):
    folder = _safe(_runs() / _id(trial))
    result = _safe(folder / "restoration.json")
    repeated = result.exists() and _load(result)["status"] == "restored"
    if repeated:
        marker = folder / "pending.json" if _load(result)["lab"] else _marker()
        if not marker.exists() or _load(marker).get("id") != trial:
            return dict(_load(result), repeated=True)
    intent, target, marker = _active(folder, cleanup=True)
    if not intent["lab"]:
        _closed()
    profile = intent["request"]["profile"]
    slots = _slots(profile)
    if remove_owned_proxy and profile == SWAP:
        raise ValueError("proxy cleanup cannot restore SR")
    conflicts = []
    for rel in slots:
        item = intent["files"][rel.as_posix()]
        if item["before"] != (assets.ORIGINAL if rel == SR else None):
            raise ValueError("invalid original digest")
        path = _safe(target / rel)
        actual = _file(path)
        if actual != item["before"] and (repeated or actual != item["after"]
                                         or not _owned(folder, intent, target, rel)):
            conflicts.append(rel.as_posix())
        stage = _stage(path, trial)
        if stage.exists():
            # A stale same-content stage alone is not proof of ownership.
            conflicts.append(stage.name)
    if (remove_owned_proxy and conflicts and not repeated and PROXY.as_posix() not in conflicts
            and _file(target / PROXY) == intent["files"][PROXY.as_posix()]["after"]
            and _owned(folder, intent, target, PROXY)):
        if not intent["lab"]:
            _closed()
        _safe(target / PROXY).unlink()
        _note(folder, "removed only the owned proxy, unresolved files preserved")
    if not conflicts:
        _note(folder, "restore started")
        for rel in reversed(slots):
            item = intent["files"][rel.as_posix()]
            path = _safe(target / rel)
            if not intent["lab"]:
                _closed()
            observed = _file(path)
            if observed == item["before"]:
                continue
            if observed != item["after"] or not _owned(folder, intent, target, rel):
                raise ValueError("restore conflict")
            if rel == SR:
                original = assets.checked(folder / "before" / rel.name, assets.ORIGINAL)
                _publish(path, original, item["after"], trial)
            else:
                path.unlink()
            _note(folder, "restored " + rel.as_posix())
        conflicts = [rel.as_posix() for rel in slots
                     if _file(target / rel) != intent["files"][rel.as_posix()]["before"]]
    report = dict(id=trial, status="conflict" if conflicts else "restored", conflicts=conflicts,
                  lab=intent["lab"], finished_ns=time.time_ns(), original_sr=_file(target / SR) == assets.ORIGINAL,
                  proxy_present=_file(target / PROXY) is not None, repeated=repeated)
    if conflicts and report["proxy_present"]:
        report["warning"] = "Proxy remains in game folder. Resolve conflict before launching."
    _save(result, report)
    _note(folder, str(report))
    if not conflicts:
        marker.unlink()
    return report


def review(path, *, windows=None):
    """Summarize historical log evidence independently of submitted or displayed frames."""
    path = _safe(path)
    if path.suffix.lower() != ".log" or not 0 < path.stat().st_size <= 256 * 1024**2:
        raise ValueError("expected an OptiScaler log up to 256 MiB")
    loaded = created = successes = failures = 0
    overlay = ratio = resolution = first = last = level = None
    largest_gap = 0.0
    coverage = [[0, None, None] for _ in (windows or [])]
    stamps = []
    for begin, end in windows or []:
        base = time.localtime(begin)
        stamps.append((base.tm_hour * 3600 + base.tm_min * 60 + base.tm_sec + begin % 1, end - begin))
    rcas = False
    flags = {b"Upscalers.Dx12Upscaler: dlss", b"Inputs.EnableDlssInputs: true",
             b"DLSS.Enabled: true", b"UpscaleRatio.UpscaleRatioOverrideEnabled: true",
             b"FrameGen.Enabled: false", b"CheckQuirks Game's Exe: " + EXE.encode()}
    required = dict(flag.split(b": ", 1) for flag in flags)
    monitored = set(required) | {b"Menu.OverlayMenu", b"UpscaleRatio.UpscaleRatioOverrideValue", b"CAS.Enabled"}
    current, segments = {}, []
    conflict = False
    digest = hashlib.sha256()
    limit = path.stat().st_size
    with path.open("rb") as log:
        while limit:
            line = log.readline(min(limit, 65536))
            if not line:
                raise ValueError("log truncated during read")
            limit -= len(line)
            digest.update(line)
            if len(line) == 65536:
                raise ValueError("unexpected log line")
            if not line.endswith(b"\n"):
                break
            if b"OptiScaler v0.9.5-final (90d9568) loaded" in line:
                loaded += 1
            if b"] LogLevel: " in line:
                level = int(line.rsplit(b":", 1)[-1])
            if b"Menu.OverlayMenu: " in line:
                overlay = line.strip().endswith(b": true")
            if b"UpscaleRatio.UpscaleRatioOverrideValue:" in line:
                ratio = line.rsplit(b":", 1)[-1].strip().decode("ascii")
            key, sep, value = line.rpartition(b"] ")[-1].strip().partition(b": ")
            if sep and key in monitored:
                if len(value) > 96:
                    raise ValueError("invalid graphics setting")
                if key in current and current[key] != value:
                    conflict = True
                current[key] = value
                if key == b"CAS.Enabled":
                    rcas = value == b"true"
            if b"IFeature::SetInitParameters Render Resolution:" in line:
                dims = re.search(rb"Render Resolution: (\d+x\d+), Display Resolution (\d+x\d+)", line)
                if dims:
                    new_resolution = [v.decode("ascii") for v in dims.groups()]
                    if resolution and resolution != new_resolution:
                        conflict = True
                    resolution = new_resolution
            if b"DLSSFeatureDx12::Init _CreateFeature result:" in line:
                if len(segments) >= 4096:
                    raise ValueError("too many initialization segments")
                config = {k.decode(): v.decode("ascii", errors="replace") for k, v in current.items()}
                segments.append(dict(config=config, resolution=resolution, successful_calls=0,
                                     created=b"NVSDK_NGX_Result_Success" in line))
                if b"NVSDK_NGX_Result_Success" in line:
                    created += 1
                else:
                    failures += 1
            if b"NVSDK_NGX_D3D12_EvaluateFeature Upscaling done:" in line:
                match = re.match(rb"\[(\d\d):(\d\d):(\d\d\.\d+)\]", line)
                if not match or not line.strip().endswith(b": true"):
                    failures += 1
                    continue
                hour, minute, second = map(float, match.groups())
                stamp = hour * 3600 + minute * 60 + second
                for i, (origin, duration) in enumerate(stamps):
                    offset = (stamp - origin) % 86400
                    if 0 <= offset <= duration:
                        entry = coverage[i]
                        entry[0] += 1
                        if entry[1] is None:
                            entry[1] = offset
                        entry[2] = offset
                if first is None:
                    first = stamp
                if last is not None:
                    largest_gap = max(largest_gap, (stamp - last) % 86400)
                last = stamp
                successes += 1
                if segments:
                    segments[-1]["successful_calls"] += 1
    if loaded != 1:
        raise ValueError("expected one OptiScaler 0.9.5 session")
    span = round((last - first) % 86400, 3) if successes else 0
    state = "loaded"
    if failures:
        state = "error_recorded"
    elif created and successes >= 100 and 10 <= span <= 6 * 3600 and largest_gap <= 2:
        state = "sustained_calls"
    elif created:
        state = "initialized_only"
    if conflict and not failures:
        state = "configuration_unknown"
    matched = all(current.get(k) == v for k, v in required.items())
    confirmed = bool(segments) and all(
        section["created"] and section["successful_calls"] and section["resolution"]
        and all(section["config"].get(k.decode()) == v.decode() for k, v in required.items())
        for section in segments)
    return dict(version=VERSION, sha256=digest.hexdigest(), state=state, overlay=overlay, ratio=ratio,
                resolution=resolution, rcas_configured=rcas, dlss_creations=created,
                expected_dlss_config=matched and confirmed and not conflict,
                config_conflict=conflict, segments=segments,
                window_coverage=[bool(count >= 2 and start <= 2 and end - begin - stop <= 2)
                                 for (count, start, stop), (begin, end) in zip(coverage, windows or [])],
                last_call_age_at_end_s=[round(duration - stop, 3) if stop is not None else None
                                        for (_, _, stop), (_, duration) in zip(coverage, stamps)],
                successful_calls=successes if successes or level in (0, 1) else None,
                failures=failures, call_span_s=span if successes else None,
                max_call_gap_s=round(largest_gap, 4) if successes > 1 else None,
                displayed_fps=None, quality="unknown", benefit="unknown")


def _modules(identity):
    rows = assets.powershell("""
    $list = (Get-Process -Id ([int]$env:UO_GRAPHICS_PID)).Modules |
        Where-Object { $_.ModuleName -in 'dxgi.dll','nvngx_dlss.dll' } |
        Select-Object -ExpandProperty FileName
    ConvertTo-Json -InputObject @($list) -Compress
    """, UO_GRAPHICS_PID=str(identity.pid))
    identity.check()
    return {Path(path) for path in rows}


def verify(trial, record=None):
    """Read live module paths and optional process-bound frame evidence. No game control."""
    from uo.decision import _rounds
    folder = _safe(_runs() / _id(trial))
    intent, target, _ = _active(folder)
    if intent["lab"]:
        raise ValueError("workspace trials have no live runtime")
    receipt = _load(folder / "receipt.json")
    identity = identify(EXE)
    if (receipt["id"] != trial or not intent["created_ns"] <= receipt["applied_ns"] <= identity.created_ns
            or Path(psutil.Process(identity.pid).exe()) != target / BIN / EXE):
        raise ValueError("wrong game instance or start time")
    profile = intent["request"]["profile"]
    for rel in _slots(profile):
        if _file(target / rel) != intent["files"][rel.as_posix()]["after"]:
            raise ValueError("trial file conflict")
    modules = _modules(identity)
    sr = target / SR
    loaded = sr in modules and (profile == SWAP or target / PROXY in modules)
    reasons = [] if loaded else ["missing_expected_module"]
    windows = []
    if record:
        from uo.settings import _ns
        obs = _rounds(record)
        if (obs["target"]["pid"] != identity.pid or obs["target"]["created_ns"] != identity.created_ns
                or obs["target"]["exe"].casefold() != EXE.casefold()):
            raise ValueError("observation belongs to another process")
        if profile != SWAP:
            for r in obs["runs"]:
                if r.get("started") and r.get("finished"):
                    windows.append((_ns(r["started"]) / 1e9, _ns(r["finished"]) / 1e9))
    out = dict(id=trial, profile=profile, pid=identity.pid, created_ns=identity.created_ns,
               modules_match=loaded, quality="unknown", benefit="unknown", reasons=reasons)
    if profile == SWAP:
        if assets.signed_version(sr) != assets.NEW_VERSION:
            reasons.append("signed_version_mismatch")
        out["activation"] = "unknown"
    else:
        if _file(sr) != assets.ORIGINAL:
            reasons.append("original_sr_changed")
        log = _safe(folder / "OptiScaler.log")
        if log.exists() and log.stat().st_mtime_ns >= identity.created_ns:
            info = out["log"] = review(log, windows=windows)
            if record and (len(windows) != len(obs["runs"]) or not all(info["window_coverage"])):
                reasons.append("log_not_covering_capture")
            if (info["state"] != "sustained_calls" or info["ratio"] != PROFILES[profile]
                    or not info["expected_dlss_config"] or not info["overlay"] or not info["resolution"]):
                reasons.append("unconfirmed_dlss_path")
            elif any(abs(int(a) - int(b) / float(PROFILES[profile])) > 2 for a, b in
                     zip(info["resolution"][0].split("x"), info["resolution"][1].split("x"))):
                reasons.append("scale_mismatch")
            if profile == "rcas58":
                reasons.append("rcas_execution_unverified")
        else:
            reasons.append("missing_or_stale_log")
    if record:
        out["record"] = record
        conditions = []
        if scene_label(obs.get("scene", "")) == "unspecified":
            conditions.append("unknown_scene")
        if any(r.get("arm") not in ("-", "A") for r in obs["runs"]):
            conditions.append("mixed_conditions")
        reasons.extend(conditions)
        out["conditions"] = "unverified" if conditions else "same_reported_scene"
        if not conditions:
            out["submitted_fps"] = [r["metrics"]["submitted"]["values"]["avg_fps"] for r in obs["runs"]]
        if (len({r.get("chain") for r in obs["runs"]}) != 1
                or obs["runs"][0].get("chain") == "unreported"):
            reasons.append("unverified_chain")
        if len(obs["runs"]) < 2 or any(not r["metrics"]["submitted"]["valid"]
                                        or r["metrics"]["submitted"]["missing"] for r in obs["runs"]):
            reasons.append("incomplete_frame_evidence")
    else:
        reasons.append("missing_observation")
    identity.check()
    out["status"] = "insufficient_evidence" if reasons else (
        "library_loaded" if profile == SWAP else "dlss_calls_observed")
    _save(folder / f"runtime-{time.time_ns()}.json", out)
    _note(folder, f"verification {out['status']} PID {identity.pid}")
    return out


def report(trial):
    folder = _safe(_runs() / _id(trial))
    intent = _load(folder / "intent.json")
    if (intent["request"]["kind"] != "graphics" or intent["id"] != trial
            or intent["request"]["profile"] not in PROFILES):
        raise ValueError("wrong graphics trial")
    state = dict(id=trial, profile=intent["request"]["profile"], lab=intent["lab"],
                 status="recovery_required", runtime="not_run", benefit="unknown")
    for filename in ("receipt.json", "lab.json", "restoration.json"):
        if (folder / filename).is_file():
            data = _load(folder / filename)
            if data["id"] != trial or data["lab"] != intent["lab"]:
                raise ValueError("wrong trial record")
            if not (state["status"] == "lab_passed" and data["status"] == "restored"):
                state["status"] = data["status"]
            if "original_sr" in data:
                state["original_sr"] = data["original_sr"]
                state.update(conflicts=data.get("conflicts", []), proxy_present=data.get("proxy_present"))
    for path in sorted(folder.glob("runtime-*.json")):
        check = _load(path)
        if check["id"] != trial:
            raise ValueError("wrong runtime record")
        state.update(runtime=check["status"], reasons=check.get("reasons", []),
                     conditions=check.get("conditions", "unknown"), modules_match=check.get("modules_match"),
                     submitted_fps=check.get("submitted_fps", []))
        log = check.get("log", {})
        state["evidence"] = {k: log[k] for k in ("state", "successful_calls", "failures",
                             "window_coverage", "call_span_s", "config_conflict") if k in log}
    return state


def _restored_lab(folder):
    if _safe(folder / "pending.json").exists():
        return False
    for name, expected in (("intent", None), ("lab", "lab_passed"), ("restoration", "restored")):
        data = _load(folder / f"{name}.json")
        if data.get("lab") is not True or data.get("id") != folder.name:
            return False
        if expected is not None and data.get("status") != expected:
            return False
        if name == "intent" and (data["request"]["kind"] != "graphics"
                                 or data["request"]["original_sr"] != assets.ORIGINAL):
            return False
        if name == "intent":
            archive = _safe(bench.WORKSPACE.resolve() / data["backup"])
            expected = bench.WORKSPACE.resolve() / ".local/um/backups" / f"graphics-{folder.name}"
            if (archive.parent != expected or archive.suffix != ".zip" or not archive.is_file()
                    or archive.stat().st_size == 0):
                return False
    return True


def cleanup_labs(*, apply=False):
    """Only remove redundant SR work copies. Never follow a path supplied by a report."""
    copies, originals, skipped = [], [], []
    for path in sorted(_runs().glob("*/lab.json")):
        folder = path.parent
        if not re.fullmatch("[0-9a-f]{32}", folder.name):
            continue
        try:
            if not _restored_lab(folder):
                skipped.append(folder.name)
                continue
            before = _safe(folder / "before" / SR.name)
            if _file(before) == assets.ORIGINAL:
                originals.append(before)
            work = _safe(folder / "copy" / SR)
            if _file(work) == assets.ORIGINAL:
                copies.append((folder, work, _file_id(work)))
            elif work.exists():
                skipped.append(folder.name)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            skipped.append(folder.name)
    # Without a verified snapshot retain one complete lab as the reference.
    anchor = originals[0] if originals else copies.pop(0)[1] if copies else None
    result = dict(applied=apply, bytes=0, trials=[], skipped=skipped)
    for folder, work, identity in copies:
        if (not _restored_lab(folder) or _file_id(work) != identity or _file(work) != assets.ORIGINAL
                or _file(anchor) != assets.ORIGINAL):
            raise ValueError("lab files changed, repeat the preview")
        size = work.stat().st_size
        if apply:
            _safe(work).unlink()
        result["bytes"] += size
        result["trials"].append(folder.name)
    return result


def command(args):
    try:
        root = _runs()
        root.mkdir(exist_ok=True)
        with _lock(root):
            action = args.action
            if action == "catalog":
                result = assets.catalog()
            elif action == "prepare":
                result = assets.prepare(args.archive, args.sr)
            elif action == "inspect":
                result = inspect(args.game.absolute())
            elif action == "plan":
                result = proposal(args.game.absolute(), args.profile)
            elif action == "lab":
                result = deploy(args.game.absolute(), args.profile, lab=True)
            elif action == "apply":
                result = deploy(args.game.absolute(), args.profile, lab=False,
                                approval=args.approve, offline=args.offline)
            elif action == "review":
                result = review(_local(root, args.log))
            elif action == "verify":
                result = verify(args.trial, args.record)
            elif action == "restore":
                result = restore(args.trial, remove_owned_proxy=args.remove_owned_proxy)
            elif action == "cleanup":
                result = cleanup_labs(apply=args.apply)
            elif action == "status":
                result = status()
            else:
                raise ValueError("unknown action")
        print(dumps(result), end="")
        if isinstance(result, dict) and result.get("status") in ("conflict", "insufficient_evidence"):
            raise SystemExit(2)
    except (ValueError, KeyError, OSError, TypeError, psutil.Error, subprocess.SubprocessError) as exc:
        bench.die(f"{exc}. Inspect graphics status before continuing.")


def register(sub):
    p = sub.add_parser("graphics", help="offline OptiScaler and signed DLSS library trials",
                       description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = p.add_subparsers(dest="action", required=True)
    actions.add_parser("catalog")
    actions.add_parser("status")
    cleanup = actions.add_parser("cleanup", help="preview duplicate SR copies in restored labs")
    cleanup.add_argument("--apply", action="store_true", help="remove verified redundant work copies")
    prepare = actions.add_parser("prepare")
    prepare.add_argument("--archive", type=Path)
    prepare.add_argument("--sr", type=Path)
    for name in ("inspect", "plan", "lab", "apply"):
        item = actions.add_parser(name)
        item.add_argument("game", type=Path)
        if name != "inspect":
            item.add_argument("profile", choices=PROFILES)
        if name == "apply":
            item.add_argument("--offline", action="store_true", required=True)
            item.add_argument("--approve", required=True, help="one-use fingerprint from the approved plan (10 min)")
    actions.add_parser("review").add_argument("log", help="relative to runs/")
    live = actions.add_parser("verify")
    live.add_argument("trial")
    live.add_argument("--record", help="timed observation ID from the same process")
    recovery = actions.add_parser("restore")
    recovery.add_argument("trial")
    recovery.add_argument("--remove-owned-proxy", action="store_true",
                          help="also remove our unchanged proxy when a configuration conflict remains")
    p.set_defaults(func=command)
