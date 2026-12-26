"""A rejected calibration never touches the calibration the board runs on.

The solver used to write over the live files, and a rejection copied the old ones back when they were
complete. When they were not, the rejected files stayed on disk and the next restart loaded them: a board
that had refused every attempt scored with geometry it had refused. A partial calibration on disk must not
trap the board either: whatever is there, the next good attempt replaces all of it.
"""
import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import trainer.routes.calibrate as calmod
from trainer.pipeline.calib import has_live_calibration

RINGS = {k: {"flips": 20, "same": 0, "colored_same": 0, "mean_score": 0.5} for k in ("triple_outer", "double_outer")}


def _seed(d, cams=(0, 1, 2), tag="old"):
    for n in cams:
        (d / ("cam%d" % n)).mkdir(parents=True, exist_ok=True)
        (d / ("cam%d" % n) / "calibration.json").write_text(json.dumps({"tag": tag}))


def _on_disk(d):
    return {n: json.loads(p.read_text()).get("tag", "new")
            for n in (0, 1, 2) if (p := d / ("cam%d" % n) / "calibration.json").exists()}


@pytest.fixture
def calibrate(tmp_path, mk_app, monkeypatch):
    """press(good): one press on Calibrate whose solves are all good, or whose Camera 2 fits badly."""
    root = tmp_path / "calib"
    fit = {}

    def solve(img, cam, out_root, overlay_root=None):
        res = {"camera": cam, "homography": np.eye(3).ravel().tolist(), "reproj_error_mm": fit[cam],
               "orientation": {"k": 0, "confidence": 1.0, "resolved": True},
               "wires": {"n_detected": 20, "n_interpolated": 0}, "rings_gate": RINGS}
        d = Path(out_root) / ("cam%d" % cam)
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(res))
        return res
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", solve)
    frames = {c: np.zeros((8, 8, 3), np.uint8) for c in (0, 1, 2)}
    app = mk_app(frames, calibrate_fn=lambda: frames, calibrate_out_root=root)
    client = TestClient(app)

    def press(good):
        fit.update({0: 2.0, 1: 2.0 if good else 25.0, 2: 2.0})
        return client.post("/calibrate")
    press.client = client                       # ty: ignore[missing-attribute]
    return root, press


def test_a_rejected_first_calibration_leaves_nothing_a_restart_could_load(calibrate):
    root, press = calibrate
    r = press(good=False)
    assert r.status_code == 422
    assert _on_disk(root) == {}
    assert not has_live_calibration(str(root))
    detail = r.json()["detail"]
    assert detail["had_previous"] is False
    assert "previous calibration" not in detail["error"]


def test_a_rejected_calibration_leaves_the_live_one_as_it_was(calibrate):
    root, press = calibrate
    _seed(root)
    r = press(good=False)
    assert r.status_code == 422
    assert _on_disk(root) == {0: "old", 1: "old", 2: "old"}
    detail = r.json()["detail"]
    assert detail["had_previous"] is True
    assert "kept the previous calibration" in detail["error"]


def test_a_partial_calibration_on_disk_does_not_trap_the_board(calibrate):
    root, press = calibrate
    _seed(root, cams=(2,))
    r = press(good=False)
    assert r.status_code == 422 and r.json()["detail"]["had_previous"] is False
    assert _on_disk(root) == {2: "old"}
    assert press(good=True).status_code == 200
    assert _on_disk(root) == {0: "new", 1: "new", 2: "new"}


def test_an_accepted_calibration_keeps_the_one_before_as_a_backup(calibrate):
    root, press = calibrate
    _seed(root)
    r = press(good=True)
    assert r.status_code == 200
    assert _on_disk(root) == {0: "new", 1: "new", 2: "new"}
    assert _on_disk(Path(r.json()["backup"])) == {0: "old", 1: "old", 2: "old"}


def test_a_new_calibration_keeps_the_files_readable_for_whoever_could_read_them(calibrate):
    root, press = calibrate
    _seed(root)
    for c in (0, 1, 2):
        (root / ("cam%d" % c) / "calibration.json").chmod(0o640)
    assert press(good=True).status_code == 200
    assert {(root / ("cam%d" % c) / "calibration.json").stat().st_mode & 0o777 for c in (0, 1, 2)} == {0o640}


def test_a_calibration_that_cannot_be_written_whole_changes_nothing(calibrate, monkeypatch):
    """Every file is written beside its place first: a full disk must not leave one new camera with two old ones."""
    root, press = calibrate
    _seed(root)
    import trainer.calib_attempt as attempt
    real, seen = attempt.write_beside, []

    def full(path, data):
        seen.append(path)
        if len(seen) == 3:
            raise OSError(28, "No space left on device")
        return real(path, data)
    monkeypatch.setattr(attempt, "write_beside", full)
    with pytest.raises(OSError):
        press(good=True)
    assert _on_disk(root) == {0: "old", 1: "old", 2: "old"}
    assert sorted(p.name for p in root.rglob("*") if p.is_file()) == ["calibration.json"] * 3


def test_per_camera_numbers_reach_the_log():
    """They used to exist only in the 422 body — once the pane closed, nothing was diagnosable."""
    recs = []
    report = [{"cam": 0, "ok": True, "reproj_mm": 3.0, "wires": 20, "interp": 0}]
    calmod._log_gate(lambda ev, **kw: recs.append((ev, kw)), False, report, calmod._gate_limits())
    assert recs == [("calibrate", {"accept": False, "cams": report, "limits": calmod._gate_limits()})]


def test_a_second_press_while_one_is_running_is_refused(calibrate, monkeypatch):
    """Two at once would mix their files. The running one is not disturbed."""
    import threading
    root, press = calibrate
    real = calmod._solve_cameras
    solving, go_on, answers = threading.Event(), threading.Event(), []

    def slow(*a, **k):
        solving.set()
        assert go_on.wait(10)
        return real(*a, **k)
    monkeypatch.setattr(calmod, "_solve_cameras", slow)
    first = threading.Thread(target=lambda: answers.append(press(good=True)))
    first.start()
    try:
        assert solving.wait(10)
        for r in (press(good=True), press.client.post("/calibrate/orientation", json={"cams": {"0": 1}})):
            assert r.status_code == 409 and "calibration is running" in r.json()["detail"]
    finally:
        go_on.set()
        first.join(10)
    assert answers[0].status_code == 200 and _on_disk(root) == {0: "new", 1: "new", 2: "new"}
    assert press(good=True).status_code == 200                # and the next one is free to run
    assert press(good=False).status_code == 422
    assert press(good=True).status_code == 200


def test_a_camera_without_a_result_stops_the_whole_attempt(tmp_path):
    """All cameras or none: two new ones beside an old one would look like a calibration."""
    import trainer.calib_attempt as attempt
    root, work = tmp_path / "live", tmp_path / "work"
    _seed(root)
    _seed(work, cams=(0, 1), tag="new")
    with pytest.raises(FileNotFoundError):
        attempt.install(str(work), str(root), (0, 1, 2))
    assert _on_disk(root) == {0: "old", 1: "old", 2: "old"}
    assert len([p for p in root.rglob("*") if p.is_file()]) == 3
