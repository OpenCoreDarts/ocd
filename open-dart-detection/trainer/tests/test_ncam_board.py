"""A board with four cameras, from the setting to the status page: every part follows the camera list the
board was started with. What lies on disk never adds or removes a camera."""
import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from calibration.frames import calibration_id
from calibration.tests.synthetic_rig import pictures, ring, write_calibration
from trainer import capture, frames_io, telemetry
from trainer.board_model import BoardModel
from trainer.server import create_app
from trainer.throw_source import CalibratedCameras, ModelThrowSource

FOUR = (0, 1, 2, 3)
QUARTERS = (45, 135, 225, 315)


def _app(tmp_path, cams=FOUR, **kw):
    n = [0]

    def ts():
        n[0] += 1
        return str(n[0])
    return create_app(str(tmp_path), capture_fn=kw.pop("capture_fn", dict), ts_fn=ts, cams=cams, **kw)


# ---- which cameras a board has -------------------------------------------------------------------

@pytest.mark.parametrize("spec,want", [
    ("0:/dev/video0,1:/dev/video2,2:/dev/video4", (0, 1, 2)),
    ("0:/a,1:/b,2:/c,3:/d", FOUR),
    ("3:/d,0:/a,1:/b", (0, 1, 3)),
    ("0:/a,1:/b", (0, 1)),
    ("0:/a", (0, 1, 2)),        # one camera cannot place a dart: the board waits for the calibration of three
    ("", (0, 1, 2)),
])
def test_the_camera_list_is_the_device_setting(spec, want):
    assert capture.board_cams(capture.parse_device_spec(spec)) == want


# ---- what it scores with -------------------------------------------------------------------------

def test_a_four_camera_board_scores_without_the_three_camera_model(tmp_path):
    cams = ring(*QUARTERS)
    cal = write_calibration(tmp_path / "cal", cams)
    bm = BoardModel(cal, "/model/file.onnx", "", True, cams=FOUR)
    installed = bm.installed()
    assert installed is not None
    source, version = installed
    assert isinstance(source, CalibratedCameras) and source.source == "model"
    assert version == "unknown", "a dart must not be stamped with a model that never saw it"
    H, ud = source.geometry_for_refiner()
    assert sorted(H) == list(FOUR) and all(np.allclose(H[c], cams[c].H) for c in FOUR) and set(ud) == set(FOUR)
    Hc, _, phi = source.geometry_for_shadow()
    assert sorted(Hc) == list(FOUR) and phi == 0.0
    write_calibration(tmp_path / "cal", {3: ring(300)[0]})
    source.reload()
    assert not np.allclose(source.geometry_for_refiner()[0][3], cams[3].H)
    assert not bm.follows_registry


def test_a_board_that_only_takes_taps_stays_one(tmp_path):
    cal = write_calibration(tmp_path / "cal", ring(*QUARTERS))
    assert BoardModel(cal, "", "", True, cams=FOUR).installed() is None


def test_three_cameras_keep_their_model(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(ModelThrowSource, "__init__", lambda self, w, cal_dir=None: seen.append((w, cal_dir)))
    f = tmp_path / "m.onnx"
    f.write_bytes(b"x")
    bm = BoardModel("cal", str(f), "", True)
    installed = bm.installed()
    assert installed is not None and isinstance(installed[0], ModelThrowSource)
    assert seen == [(str(f), "cal")] and bm.follows_registry


def test_a_dart_no_model_could_place_is_kept_without_a_position(tmp_path):
    p = CalibratedCameras(write_calibration(tmp_path, ring(*QUARTERS)), FOUR).propose({}, {})
    assert p.contact_mm is None and p.no_position and p.confidence == 0.0


# ---- provenance ----------------------------------------------------------------------------------

def test_the_calibration_id_covers_all_four(tmp_path):
    root = tmp_path / "calibration"
    write_calibration(root, ring(*QUARTERS))
    st = _app(tmp_path).state.ctx.st
    assert st.calibration_id == calibration_id(root, FOUR) != calibration_id(root)


def test_without_the_fourth_calibration_the_board_is_not_calibrated(tmp_path):
    write_calibration(tmp_path / "calibration", ring(90, 198, 324))
    c = TestClient(_app(tmp_path))
    s = c.get("/status").json()
    assert s["calibration"]["id"] is None and s["camera_ids"] == [0, 1, 2, 3]


def test_a_leftover_fourth_folder_means_nothing_to_a_three_camera_board(tmp_path):
    root = tmp_path / "calibration"
    write_calibration(root, ring(90, 198, 324))
    want = calibration_id(root)
    write_calibration(root, {3: ring(10)[0]}, confirmed=False)
    s = TestClient(_app(tmp_path, cams=(0, 1, 2))).get("/status").json()
    assert s["calibration"]["id"] == want and s["camera_ids"] == [0, 1, 2]
    assert s["calibration"]["orientation_confirmed"]


# ---- calibrating ---------------------------------------------------------------------------------

def _solver(cams):
    def solve(img, cam, out_root=None, **kw):
        write_calibration(out_root, {cam: cams[cam]}, confirmed=False)
        return {"reproj_error_mm": 0.4, "wires": {"n_detected": 20, "n_interpolated": 0},
                "rings_gate": {k: {"flips": 20, "same": 0, "mean_score": 0.5} for k in ("triple_outer", "double_outer")}, "orientation": {"k": 0, "confidence": 1.0, "resolved": True},
                "pixel_space": "raw"}
    return solve


def test_calibrate_confirm_and_score_ready(tmp_path, monkeypatch):
    cams = ring(*QUARTERS)
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", _solver(cams))
    app = _app(tmp_path, capture_fn=lambda: pictures(cams))
    ctx = app.state.ctx
    ctx.board_model = BoardModel(ctx.cal_root, "/model/file.onnx", "", False, cams=FOUR)
    c = TestClient(app)
    r = c.post("/calibrate", json={})
    assert r.status_code == 200, r.text
    assert [rep["cam"] for rep in r.json()["cams"]] == [0, 1, 2, 3] and r.json()["reloaded"] is True
    assert ctx.st.throw_source.source == "model" and c.get("/status").json()["has_model"] is True
    assert c.get("/status").json()["calibration"]["orientation_unconfirmed_cams"] == [0, 1, 2, 3]

    shown = c.get("/calibrate/orientation/preview", params={"k3": 7}).json()["cams"]
    assert sorted(shown) == ["0", "1", "2", "3"] and shown["3"]["k"] == 7 and shown["2"]["k"] != 7

    r = c.post("/calibrate/orientation", json={"cams": {str(n): 0 for n in FOUR}})
    assert r.status_code == 200 and r.json()["orientation_confirmed"] is True
    assert r.json()["calibration_id"] == calibration_id(ctx.cal_root, FOUR)


def test_the_uploaded_calibration_has_every_camera(tmp_path):
    from trainer.routes.calibrate import sync_calibration
    write_calibration(tmp_path / "calibration", ring(*QUARTERS))
    ctx = _app(tmp_path).state.ctx
    sent = []

    class Central:
        configured = True

        def post_calibration(self, body):
            sent.append(body)
    ctx.submitter = Central()
    sync_calibration(ctx, "startup")
    assert sorted(sent[0]["cams"]) == ["0", "1", "2", "3"] and sent[0]["calibration_id"] == ctx.st.calibration_id


# ---- the health report and the moved-camera check ------------------------------------------------

def test_the_health_report_has_four_angles_and_four_gaps(tmp_path):
    root = write_calibration(tmp_path, ring(45, 135, 225, 300))
    g = telemetry.camera_geometry(root, FOUR)
    assert g["azimuth_deg"] == {"0": 45.0, "1": 135.0, "2": 225.0, "3": 300.0}
    assert g["gaps_deg"] == [90.0, 90.0, 75.0, 105.0] and sorted(g["reproj_mm"]) == ["0", "1", "2", "3"]


def test_the_moved_camera_check_looks_at_the_fourth_camera(tmp_path):
    cams = ring(*QUARTERS)
    write_calibration(tmp_path / "calibration", cams)
    app = _app(tmp_path)
    fit = app.state.pipe.camera_fit
    res = fit.process("round-1", pictures(cams), 1000.0)
    assert sorted(res["cams"]) == ["0", "1", "2", "3"]
    s = fit.status()
    assert s["cams"]["3"]["azimuth"] == pytest.approx(315.0, abs=0.2)


# ---- pictures ------------------------------------------------------------------------------------

def _throw_with_pictures(tmp_path, cams=FOUR) -> Path:
    import cv2
    d = tmp_path / "throw-01"
    d.mkdir()
    for c in cams:
        cv2.imwrite(str(d / ("cam%d.png" % c)), np.full((8, 8, 3), 40 + c, np.uint8))
        (d / frames_io.flight_name(c)).write_bytes(b"x")
        (d / frames_io.burst_name(c, 0)).write_bytes(b"x")
    (d / "label.json").write_text(json.dumps({"score": "S1"}))
    return d


def test_switching_photos_off_clears_the_fourth_camera_too(tmp_path):
    d = _throw_with_pictures(tmp_path)
    paths = frames_io.picture_paths(d)
    assert {p.name for p in paths if p.is_file()} == {p.name for p in d.iterdir()} - {"label.json"}
    assert d / "label.json" not in paths


def test_the_upload_has_the_fourth_picture(tmp_path):
    from trainer.central_client import build_throw_upload
    files, _ = build_throw_upload({}, str(_throw_with_pictures(tmp_path)), jpeg3=False)
    assert sorted(f[1][0] for f in files) == ["cam0.median", "cam1.median", "cam2.median", "cam3.median"]
