"""Lifted calibration/drift helpers."""
import json

from trainer.pipeline.calib import cal_root, has_live_calibration, orientation_unconfirmed


def test_cal_root_never_falls_back_to_the_repo_pin(tmp_path):
    assert cal_root(None, str(tmp_path)) == str(tmp_path / "calibration")
    assert cal_root(tmp_path / "explicit", str(tmp_path)) == str(tmp_path / "explicit")


def test_has_live_calibration_needs_all_three(tmp_path):
    root = tmp_path / "calibration"
    assert has_live_calibration(str(root)) is False
    for n in (0, 1, 2):
        d = root / f"cam{n}"
        d.mkdir(parents=True)
        (d / "calibration.json").write_text("{}")
    assert has_live_calibration(str(root)) is True
    (root / "cam1" / "calibration.json").unlink()
    assert has_live_calibration(str(root)) is False


def test_orientation_unconfirmed_names_the_unconfirmed_cam(tmp_path):
    root = tmp_path / "calibration"
    for n, src in ((0, "confirmed"), (1, None), (2, "confirmed")):
        d = root / f"cam{n}"
        d.mkdir(parents=True)
        ori = {"k": 0, "source": src} if src else {"k": 0}
        (d / "calibration.json").write_text(json.dumps({"orientation": ori}))
    assert orientation_unconfirmed(str(root)) == [1]
