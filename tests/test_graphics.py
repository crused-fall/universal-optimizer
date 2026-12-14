"""Graphics safety, transactions and historical evidence with private dummy byte strings."""
import hashlib
import json
from types import SimpleNamespace

import pytest

from uo import bench, graphics as g, graphics_assets as assets, plan
from uo.serve import results

BEFORE = b"fixture-original"
AFTER = b"fixture-signed-candidate"


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def lab(monkeypatch, tmp_path):
    root = tmp_path.resolve()
    game = root / "steamapps/common/Expedition 33"
    (root / "runs").mkdir()
    (game / g.BIN).mkdir(parents=True)
    (game / g.BIN / g.EXE).write_bytes(b"offline")
    (game / g.SR).parent.mkdir(parents=True)
    (game / g.SR).write_bytes(BEFORE)
    manifest = game.parent.parent / f"appmanifest_{g.APP}.acf"
    manifest.write_text(f'"appid" "{g.APP}"\n"buildid" "{g.BUILD}"\n"installdir" "Expedition 33"\n')
    monkeypatch.setattr(bench, "WORKSPACE", root)
    monkeypatch.setenv("UM_HOME", str(root / ".local/um"))
    monkeypatch.setattr(g, "EXE_HASH", sha(b"offline"))
    monkeypatch.setattr(g, "_closed", lambda: None)
    monkeypatch.setattr(assets, "ORIGINAL", sha(BEFORE))
    monkeypatch.setattr(assets, "PINS", {assets.OPT: sha(b"proxy"), assets.INI: sha(b"ini"), assets.SR: sha(AFTER)})
    monkeypatch.setattr(assets, "system", lambda *a, **k: pytest.fail("unexpected external process"))
    monkeypatch.setattr(assets, "signed_version",
                        lambda p: "310.2.1.0" if p.read_bytes() == BEFORE else assets.NEW_VERSION)
    monkeypatch.setattr(plan, "plan", lambda _: dict(path=str(game), anti_cheat=[], layers_installed={}))
    assets.store().mkdir(parents=True)
    for file, data in ((assets.OPT, b"proxy"), (assets.INI, b"ini"), (assets.SR, AFTER)):
        (assets.store() / file).write_bytes(data)
    monkeypatch.setattr(g, "configuration", lambda data, profile, log: data + profile.encode())
    return game


def place(game, profile):
    approval = g.proposal(game, profile)["fingerprint"]
    return g.deploy(game, profile, lab=False, approval=approval, offline=True)["id"]


def test_deep_graphics_directory(lab):
    from um.scan import Index
    ix = Index(lab)
    assert g.SR.as_posix().lower() in plan.graphics_files(ix)


@pytest.mark.parametrize("profile", list(g.PROFILES))
def test_trial_is_reversible(lab, profile):
    trial = place(lab, profile)
    assert g.status()["id"] == trial
    assert results(trial)["status"] == "applied"
    intent = json.loads((g._runs() / trial / "intent.json").read_text())
    assert (bench.WORKSPACE / intent["backup"]).is_file()
    if profile == g.SWAP:
        assert (lab / g.SR).read_bytes() == AFTER and not (lab / g.PROXY).exists()
    else:
        assert (lab / g.PROXY).read_bytes() == b"proxy"
        assert (lab / g.SR).read_bytes() == BEFORE
    with pytest.raises(ValueError, match="pending"):
        g.deploy(lab, g.SWAP, lab=False, offline=True, approval="invalid")
    assert g.restore(trial)["status"] == "restored"
    assert g.restore(trial)["repeated"]
    assert (lab / g.SR).read_bytes() == BEFORE and not (lab / g.PROXY).exists()
    assert not (lab / g.CONFIG).exists()
    assert g.status()["status"] == "clear"


def test_workspace_copy_never_modifies_source(lab, monkeypatch):
    real = g._publish

    def check(path, *args):
        assert path.is_relative_to(g._runs())
        return real(path, *args)
    monkeypatch.setattr(g, "_publish", check)
    result = g.deploy(lab, g.SWAP, lab=True)
    assert result["status"] == "lab_passed" and result["runtime"] == "not_run"
    assert results(result["id"])["original_sr"]


def test_adapter_binds_build_baseline_and_receipt(lab):
    from uo.adapters import OptimizationAdapter
    adapter = g.GraphicsAdapter(lab)
    assert isinstance(adapter, OptimizationAdapter)
    with pytest.raises(ValueError, match="build"):
        adapter.capabilities(dict(exe=g.EXE, build="updated"))
    change = dict(key="graphics", before="native", after="rcas58")
    assert adapter.validate(dict(change, before="opti625"))
    snapshot = adapter.snapshot("graphics")
    with pytest.raises(ValueError, match="snapshot"):
        adapter.apply(change, dict(snapshot, sr="changed"))
    receipt = adapter.apply(change, snapshot)
    assert adapter.verify(receipt, {})["status"] == "lab_passed"
    assert adapter.restore(snapshot, receipt)["repeated"]
    with pytest.raises(ValueError, match="scope"):
        adapter.verify(dict(receipt, profile="opti58"), {})


@pytest.mark.parametrize("key,value", [("anti_cheat", ["protected"]), ("online_warning", "online"),
                                        ("layers_installed", {"other": True})])
def test_refuse_unsafe_targets(lab, monkeypatch, key, value):
    report = plan.plan(lab)
    report[key] = value
    monkeypatch.setattr(plan, "plan", lambda _: report)
    with pytest.raises(ValueError, match="blocked"):
        g.proposal(lab, "opti58")
    assert not g.inspect(lab)["profiles"]


def test_unsupported_exe_profile_and_existing_files(lab):
    with pytest.raises(ValueError):
        g.proposal(lab, "../test")
    with pytest.raises(ValueError):
        g.proposal(lab.parent, g.SWAP)
    (lab / g.CONFIG).write_bytes(b"player-data")
    with pytest.raises(ValueError, match="existing"):
        g.proposal(lab, "opti58")
    assert (lab / g.CONFIG).read_bytes() == b"player-data"
    (lab / g.BIN / g.EXE).write_bytes(b"new update")
    with pytest.raises(ValueError, match="executable"):
        g.proposal(lab, "opti58")


def test_approval_bound_to_profile_and_offline(lab):
    token = g.proposal(lab, "opti58")["fingerprint"]
    with pytest.raises(ValueError, match="offline"):
        g.deploy(lab, "opti58", lab=False, approval=token)
    with pytest.raises(ValueError, match="stale"):
        g.deploy(lab, "rcas58", lab=False, offline=True, approval=token)
    assert not g._marker().exists()


def test_detect_modified_package(lab):
    (assets.store() / assets.SR).write_bytes(b"modified payload")
    assert assets.catalog()[-1]["state"] == "mismatch"
    with pytest.raises(ValueError):
        g.proposal(lab, g.SWAP)
    with pytest.raises(ValueError):
        assets.prepare(archive=lab / g.SR)


def test_crash_and_conflict_do_not_erase_third_party_changes(lab):
    trial = place(lab, "opti58")
    folder = g._runs() / trial
    (folder / "receipt.json").unlink()
    (lab / g.CONFIG).write_bytes(b"later edits")
    assert g.restore(trial)["status"] == "conflict"
    assert (lab / g.PROXY).exists() and (lab / g.CONFIG).read_bytes() == b"later edits"
    assert g.status()["id"] == trial
    (lab / g.CONFIG).write_bytes(b"iniopti58")
    assert g.restore(trial)["status"] == "restored"
    assert g.status()["status"] == "clear"


def test_corrupt_original_refuses_restore(lab):
    trial = place(lab, g.SWAP)
    path = g._runs() / trial / "before" / g.SR.name
    path.write_bytes(b"not my original")
    with pytest.raises(ValueError, match="checksum"):
        g.restore(trial)
    assert (lab / g.SR).read_bytes() == AFTER and g.status()["id"] == trial


def test_partial_publish_failure_recovers(lab, monkeypatch):
    original = g._publish

    def interrupted(path, *args):
        if path.name == g.PROXY.name:
            raise OSError("disk full")
        return original(path, *args)
    monkeypatch.setattr(g, "_publish", interrupted)
    with pytest.raises(OSError, match="disk full"):
        place(lab, "opti58")
    assert g.status()["status"] == "clear"
    assert not (lab / g.CONFIG).exists() and not (lab / g.PROXY).exists()


def test_redirect_and_malformed_intent(lab):
    with pytest.raises(ValueError):
        g.restore("../folder")
    trial = place(lab, "opti58")
    intent = g._runs() / trial / "intent.json"
    intent.write_text(intent.read_text().replace("opti58", "opti625"))
    with pytest.raises(ValueError, match="modified"):
        g.restore(trial)
    assert (lab / g.PROXY).exists()


def test_log_states(tmp_path):
    log = tmp_path / "capture.log"
    header = ("OptiScaler v0.9.5-final (90d9568) loaded\n[I] LogLevel: 1\n"
              "Menu.OverlayMenu: true\nUpscaleRatio.UpscaleRatioOverrideValue: 1.724\n"
              "IFeature::SetInitParameters Render Resolution: 1114x627, Display Resolution 1920x1080\n"
              "DLSSFeatureDx12::Init _CreateFeature result: NVSDK_NGX_Result_Success\n")
    rows = [f"[12:34:{i / 25:09.6f}] [D] NVSDK_NGX_D3D12_EvaluateFeature Upscaling done: true\n"
            for i in range(300)]
    log.write_text(header + "".join(rows[:38]))
    assert g.review(log)["state"] == "initialized_only"
    log.write_text(header + "".join(rows))
    report = g.review(log)
    assert report["state"] == "sustained_calls" and report["successful_calls"] == 300
    assert report["displayed_fps"] is None and report["benefit"] == "unknown"
    log.write_text(header + "".join(rows[:100] + rows[230:]))
    assert g.review(log)["state"] != "sustained_calls"
    log.write_text(header.replace("LogLevel: 1", "LogLevel: 2"))
    assert g.review(log)["successful_calls"] is None
    log.write_text(header + header)
    with pytest.raises(ValueError):
        g.review(log)


def test_configuration_requires_known_template(tmp_path):
    with pytest.raises(ValueError, match="unsupported"):
        g.configuration(b"[CAS]\nEnabled=auto", "rcas58", tmp_path / "test.log")
    with pytest.raises(ValueError, match="ambiguous"):
        g.configuration(b"[CAS]\nEnabled=auto\nEnabled=true", "rcas58", tmp_path / "test.log")


def test_interrupted_release_of_marker(lab):
    trial = place(lab, g.SWAP)
    marker = g._marker().read_bytes()
    g.restore(trial)
    g._marker().write_bytes(marker)
    assert g.status()["id"] == trial
    assert g.restore(trial)["repeated"]
    assert g.status()["status"] == "clear"
    assert (lab / g.SR).read_bytes() == BEFORE


@pytest.mark.parametrize("profile,expected", [
    (g.SWAP, "library_loaded"), ("opti58", "dlss_calls_observed"), ("rcas58", "insufficient_evidence")
])
def test_verify_requires_matching_modules_pid_and_evidence(lab, monkeypatch, profile, expected):
    from uo import decision
    trial = place(lab, profile)
    folder = g._runs() / trial
    receipt = g._load(folder / "receipt.json")
    identity = SimpleNamespace(pid=777, created_ns=receipt["applied_ns"], check=lambda: None)
    monkeypatch.setattr(g, "identify", lambda _: identity)
    monkeypatch.setattr(g.psutil, "Process", lambda _: SimpleNamespace(exe=lambda: lab / g.BIN / g.EXE))
    modules = set()
    monkeypatch.setattr(g, "_modules", lambda _: modules)
    target = dict(exe=g.EXE, created_ns=identity.created_ns, pid=888)
    import datetime
    def sample(second):
        base = datetime.datetime(2026, 1, 1, 0, 1, second).astimezone()
        return dict(started=base.isoformat(), finished=(base + datetime.timedelta(seconds=5)).isoformat(),
                    arm="-", chain="demo", metrics=dict(submitted=dict(valid=True, missing=0, values=dict(avg_fps=42))))
    monkeypatch.setattr(decision, "_rounds", lambda _: dict(target=target, scene="menu", runs=[sample(0), sample(6)]))
    with pytest.raises(ValueError, match="another process"):
        g.verify(trial, "different")
    target["pid"] = identity.pid
    assert "missing_expected_module" in g.verify(trial, "pair")["reasons"]
    modules.update((lab / g.SR, lab / g.PROXY))
    assert "missing_observation" in g.verify(trial)["reasons"]
    if profile != g.SWAP:
        assert "missing_or_stale_log" in g.verify(trial, "pair")["reasons"]
        text = ("OptiScaler v0.9.5-final (90d9568) loaded\n"
                "Upscalers.Dx12Upscaler: dlss\nInputs.EnableDlssInputs: true\nDLSS.Enabled: true\n"
                "UpscaleRatio.UpscaleRatioOverrideEnabled: true\nFrameGen.Enabled: false\n"
                f"CheckQuirks Game's Exe: {g.EXE}\nMenu.OverlayMenu: true\n"
                "UpscaleRatio.UpscaleRatioOverrideValue: 1.724\n"
                "IFeature::SetInitParameters Render Resolution: 1114x627, Display Resolution 1920x1080\n"
                "DLSSFeatureDx12::Init _CreateFeature result: NVSDK_NGX_Result_Success\n")
        text += "".join(f"[00:01:{i / 25:09.6f}] NVSDK_NGX_D3D12_EvaluateFeature Upscaling done: true\n"
                        for i in range(300))
        log = folder / "OptiScaler.log"
        log.write_text(text.replace("1114x627", "960x540"))
        assert "scale_mismatch" in g.verify(trial, "pair")["reasons"]
        log.write_text(text)
    result = g.verify(trial, "pair")
    assert result["status"] == expected and result["benefit"] == result["quality"] == "unknown"
    assert g.restore(trial)["status"] == "restored"
    assert results(trial)["runtime"] == expected
