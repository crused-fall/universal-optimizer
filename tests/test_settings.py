"""No live driver, player config, elevation or running game required."""
import contextlib
import json
import uuid
from datetime import datetime, timezone

import pytest

from uo import bench, limits, nvdrs, settings
from uo.adapters import OptimizationAdapter
from uo.capture import Identity, normalize, presentmon_rows, spec_for
from uo.limits import DriverLimit, GameLimit, TARGET, config
from uo.settings import Trials, inspect

CFG = b"unrelated = 99\r\nframerate_limit_enabled = true\r\nframerate_limit = 80  \r\n"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    monkeypatch.setattr(bench, "WORKSPACE", tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("UM_HOME", str(tmp_path / ".local" / "um"))
    monkeypatch.setattr(limits, "closed", lambda: None)
    monkeypatch.setattr(settings, "_peer", lambda _: dict(origin="absent", value=None))
    monkeypatch.setattr(nvdrs, "_api", lambda: pytest.fail("no driver access"))
    adapter = GameLimit()
    adapter.path.parent.mkdir(parents=True)
    adapter.path.write_bytes(CFG)
    root = tmp_path / "runs"
    root.mkdir()
    return Trials(root), adapter


def apply(trials, adapter, fps="40"):
    assert isinstance(adapter, OptimizationAdapter)
    return trials.apply(adapter, fps, inspect(adapter, fps)["fingerprint"])["id"]


@pytest.mark.parametrize("bad", [CFG * 2, CFG.replace(b"true", b"false"), CFG.replace(b"80", b"80.0"),
                                 CFG.replace(b"80", b"00"), b"", CFG.replace(b"80", b"80\nframerate_limit=42")])
def test_config_rejects_ambiguous_values(bad):
    with pytest.raises(ValueError):
        config(bad)


def test_scoped_restore_and_idempotence(lab):
    trials, adapter = lab
    trial = apply(trials, adapter)
    assert adapter.data() == CFG.replace(b"80", b"40")
    folder = trials.root / trial
    intent = json.loads((folder / "intent.json").read_text())
    assert (bench.WORKSPACE / intent["backup"]).is_file()
    assert trials.status()["id"] == trial
    with pytest.raises(ValueError, match="pending"):
        apply(trials, adapter, "41")
    with pytest.raises(ValueError):
        trials.restore("../other")
    result = trials.restore(trial)
    assert result["exact"] and trials.status()["status"] == "clear"
    assert adapter.data() == CFG
    adapter.path.write_bytes(CFG + b"other=1\n")
    assert trials.restore(trial)["repeated"]
    assert adapter.data().endswith(b"other=1\n")


def test_player_changes_and_crash(lab):
    trials, adapter = lab
    trial = apply(trials, adapter)
    (trials.root / trial / "receipt.json").unlink()
    adapter.path.write_bytes(config(adapter.data(), 50))
    restart = Trials(trials.root)
    assert restart.restore(trial)["status"] == "conflict"
    assert adapter.read(TARGET)["value"] == 50
    assert restart.status()["id"] == trial
    adapter.path.write_bytes(config(adapter.data(), 40) + b"other = 82\n")
    assert not restart.restore(trial)["exact"]
    assert adapter.data() == CFG + b"other = 82\n"


def test_no_unauthorized_or_stale_write(lab):
    trials, adapter = lab
    shown = inspect(adapter, "40")
    with pytest.raises(ValueError):
        trials.apply(adapter, "36", shown["fingerprint"])
    with pytest.raises(ValueError):
        inspect(adapter, "100")
    with pytest.raises(ValueError):
        adapter.read(dict(exe="other.exe"))
    adapter.path.write_bytes(CFG + b"\n")
    with pytest.raises(ValueError):
        trials.apply(adapter, "40", shown["fingerprint"])
    assert not trials.marker.exists() and adapter.data() == CFG + b"\n"


def test_other_limiter_masks_trial(lab, monkeypatch):
    trials, adapter = lab
    monkeypatch.setattr(settings, "_peer", lambda _: dict(origin="inherited", value=36))
    with pytest.raises(ValueError, match="mask"):
        apply(trials, adapter, "40")
    assert adapter.data() == CFG


def test_running_and_tampered_intent_blocked(lab, monkeypatch):
    trials, adapter = lab
    with monkeypatch.context() as m:
        def busy():
            raise ValueError("busy")
        m.setattr(limits, "closed", busy)
        with pytest.raises(ValueError, match="busy"):
            apply(trials, adapter)
        assert not trials.marker.exists()
    trial = apply(trials, adapter)
    path = trials.root / trial / "intent.json"
    path.write_text(path.read_text().replace('"value": 80', '"value": 60'))
    with pytest.raises(ValueError, match="intent"):
        trials.restore(trial)
    assert adapter.read(TARGET)["value"] == 40


def test_partial_failure_recovers(lab, monkeypatch):
    trials, adapter = lab
    real = adapter.apply

    def fail(*args):
        real(*args)
        raise OSError("interrupted after save")

    monkeypatch.setattr(adapter, "apply", fail)
    with pytest.raises(OSError, match="after save"):
        apply(trials, adapter)
    assert adapter.data() == CFG and not trials.marker.exists()


@pytest.mark.parametrize("changes", [{"apps": 2}, {"name": "Global"}, {"handle": 1}, {"handle": 2},
                                     {"handle": 0}, {"matched": "different.exe"}])
def test_no_global_or_shared_profile(changes):
    info = dict(name=nvdrs.PROFILE, apps=1, handle=3, base=1, global_profile=2, matched=nvdrs.EXE)
    nvdrs.check_profile(**info)
    with pytest.raises(ValueError):
        nvdrs.check_profile(**dict(info, **changes))


@pytest.mark.parametrize("origin,value", [("user", 0), ("user", 71), ("predefined", 77),
                                          ("absent", None), ("inherited", 120)])
def test_driver_round_trip(lab, monkeypatch, origin, value):
    original = dict(origin=origin, value=value)
    saved = [original]

    class Driver:
        def read(self):
            return self.state.copy()

        def set(self, state):
            self.state = state.copy()

        def save(self):
            saved.append(self.state)

    @contextlib.contextmanager
    def session():
        driver = Driver()
        driver.state = saved[-1]
        yield driver

    monkeypatch.setattr(nvdrs, "session", session)
    trials, _ = lab
    trial = apply(trials, DriverLimit())
    assert saved == [original, dict(origin="user", value=40)]
    assert trials.restore(trial)["exact"] and saved[-1] == original


@pytest.mark.parametrize("origin,code", [("absent", 0xE4A26362), ("inherited", 0xE4A26362),
                                         ("predefined", 0x53F0381E), ("user", 0x577DD202)])
def test_driver_only_operates_on_limit(origin, code):
    s = object.__new__(nvdrs._Session)
    s.session, s.profile = 1, 2
    calls = []

    def call(index, sig, session, profile, arg):
        calls.append((index, session, profile, arg if isinstance(arg, int) else arg._obj.id))

    s.call = call
    s.set(dict(origin=origin, value=100))
    assert calls == [(code, 1, 2, nvdrs.FRL)]


def observation(root, start, interval, scene="mission"):
    def iso(seconds):
        return datetime.fromtimestamp(seconds, timezone.utc).isoformat()

    folder = root / uuid.uuid4().hex
    folder.mkdir()
    spec = spec_for("PresentMon", "2.6.1", 12)
    target = Identity(42, (start - 1) * 10**9, nvdrs.EXE)
    runs = []
    for i in range(2):
        name = "pm_" + uuid.uuid4().hex
        raw = folder / (name + ".raw.csv")
        header = "Application,ProcessID,SwapChainAddress,TimeInMs,MsBetweenPresents\n"
        raw.write_bytes((header + "".join(f"{nvdrs.EXE},42,0x1,{t+i},{interval}\n"
                                         for t in range(0, 12000, interval))).encode())
        result = normalize(folder, name, target, spec, raw, presentmon_rows(raw.read_bytes()))
        result.update(started=iso(start + i * 13), finished=iso(start + i * 13 + 12))
        runs.append(result)
    report = dict(version=1, kind="observation", status="completed", id=folder.name, scene=scene,
                  target=vars(target), started=iso(start), finished=iso(start + 26), capture=spec, runs=runs)
    (folder / "observation.json").write_text(json.dumps(report))
    return folder.name


def test_readback_is_not_runtime(lab, monkeypatch):
    trials, adapter = lab
    monkeypatch.setattr(settings.time, "time_ns", lambda: 100 * 10**9)
    trial = apply(trials, adapter)
    receipt = json.loads((trials.root / trial / "receipt.json").read_text())
    assert not adapter.verify(receipt, {})["verified"]
    monkeypatch.setattr(settings.time, "time_ns", lambda: 200 * 10**9)
    base = observation(trials.root, 10, 20)
    sample = observation(trials.root, 110, 25)
    assert trials.verify(trial, base, sample)["verified"]
    weak = observation(trials.root, 110, 28)
    assert "outside_3pct_band" in trials.verify(trial, base, weak)["reasons"]
    assert not trials.verify(trial, observation(trials.root, 10, 25), sample)["verified"]
    with pytest.raises(ValueError):
        trials.verify(trial, base, observation(trials.root, 110, 25, "ship"))
    with pytest.raises(ValueError):
        trials.verify(trial, base, base)
    adapter.path.write_bytes(CFG)
    assert trials.verify(trial, base, sample)["reasons"] == ["readback_conflict"]
    next((trials.root / sample).glob("*.raw.csv")).write_bytes(b"truncated")
    with pytest.raises(ValueError, match="stale"):
        trials.verify(trial, base, sample)
