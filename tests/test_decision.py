"""Phase four: evidence, planning and screenshot gates. No private captures."""
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from uo import bench, decision, quality
from uo.experiment import experiment
from uo.records import loads
from uo.replay import CSVImport
from uo.serve import results

DATA = Path(__file__).parent / "data"


def test_catalog_boundaries():
    args = ("helldivers2.exe", "27243501", "621.47", "RTX 4070 Laptop")
    assert decision.library(*args, "mission")["entries"][0]["match"] == "exact"
    assert decision.library(*args, "menu")["entries"][0]["match"] == "different"
    assert decision.library("NMS.exe")["entries"][0]["match"] == "partial"
    assert not decision.library("nonsense")["entries"]
    assert not decision.capabilities("NMS.exe")["supported_limits"]
    for row in decision.library()["entries"]:
        assert (DATA.parents[1] / "knowledge/notes" / row["note"]).is_file()


@pytest.fixture
def baseline(monkeypatch):
    record = dict(exe="Demo.exe", reasons=[], fps=[52, 50], low1=[30, 34],
                  load_hint="inconclusive", spread_pct=4)
    monkeypatch.setattr(decision, "analyze", lambda *a: record)
    return record


def test_proposal_and_series(baseline):
    plan = decision.propose("id", 60, min_gain_pct=5)
    assert plan["change"]["key"] == "shadow_quality"
    assert plan["threshold_pct"] == 5 and not plan["retained"]
    doc = loads((DATA / "series.json").read_text())
    with pytest.raises(ValueError):
        decision.series(plan, doc)
    doc["change"]["key"] = "shadow_quality"
    output = decision.series(plan, doc)
    assert output["kind"] == "series" and output["goal"]["min_fps"] == 60
    assert output["goal"]["min_gain_pct"] == 5
    assert decision.propose("id", 45)["status"] == "goal_met"
    assert decision.propose("id", 60, 40)["change"]["key"] == "effects_quality"
    assert not decision.propose("id", 60, cap=52)["change"]
    baseline["load_hint"] = "high_device_load"
    assert decision.propose("id", 60)["change"]["key"] == "render_scale"
    baseline["reasons"] = ["unknown_scene"]
    assert not decision.propose("id", 60)["change"]


@pytest.mark.parametrize("fps", [float("nan"), 0, -2, True, 1001])
def test_bad_goals(fps):
    with pytest.raises(ValueError):
        decision.propose("id", fps)


def test_no_path_or_failed_run(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "WORKSPACE", tmp_path)
    with pytest.raises(ValueError):
        decision.analyze("../record")
    folder = tmp_path / "runs" / ("0" * 32)
    folder.mkdir(parents=True)
    (folder / "observation.json").write_text(json.dumps(dict(version=1, id=folder.name,
        kind="observation", status="failed", retained=False, runs=[])))
    with pytest.raises(ValueError):
        decision.analyze(folder.name)


@pytest.fixture
def images(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "WORKSPACE", tmp_path.resolve())
    runs = tmp_path / "runs"
    runs.mkdir()
    x = np.random.default_rng(5).integers(0, 245, size=(128, 128), dtype=np.uint8)
    for name, data in (("a", x), ("b", x + 1), ("c", x.T), ("d", x[:90]), ("e", x * 0)):
        Image.fromarray(data).save(runs / (name + ".png"))
    return runs


@pytest.mark.parametrize("file,reason", [("a", "duplicate_image"), ("c", "view_mismatch"),
                                         ("d", "resolution_mismatch"), ("e", "insufficient_detail")])
def test_mismatched_quality(images, file, reason):
    r = quality.compare("a.png", file + ".png", same_view=True, **dict.fromkeys(quality.ASPECTS, "pass"))
    assert r["status"] == "unknown" and reason in r["reasons"]
    with pytest.raises(ValueError):
        quality.compare("../a.png", "b.png")


def test_quality_evidence_overrides_synthetic_pass(images):
    pair = "a.png", "b.png"
    assert not quality.compare(*pair)["comparable"]
    review = quality.compare(*pair, same_view=True)
    assert review["status"] == "unknown" and review["luma_ssim"] > .9
    assert results(quality.save(review)["id"])["status"] == "unknown"
    plan = loads((DATA / "replay.json").read_text())
    for item in plan["rounds"]:
        if item["arm"] == "B":
            item["evidence"]["quality_review"] = review

    def check():
        return experiment(plan, DATA, CSVImport(plan["target"], plan["capture"]))["verdict"]["status"]

    assert check() == "insufficient_evidence"
    review.update(quality.compare(*pair, same_view=True, **dict.fromkeys(quality.ASPECTS, "pass")))
    assert check() == "benefit"
    review["observations"]["ghosting"] = "fail"
    assert check() == "regression"
