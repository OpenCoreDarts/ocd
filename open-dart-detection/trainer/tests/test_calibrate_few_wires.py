"""A camera that sees 16 or 17 wires goes live when its rings and the colours at its wires agree, everywhere the
board asks: Calibrate, the live view and the check whether something moved."""
import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import trainer.routes.calibrate as calmod
from trainer import params

RINGS = {"triple_outer": {"flips": 20, "same": 0, "colored_same": 0, "mean_score": 0.5},
         "double_outer": {"flips": 20, "same": 0, "colored_same": 0, "mean_score": 0.5}}
AGREE = {"triple": 20, "double": 19}
SLIPPED = {"triple": 18, "double": 16}


def _solver(wires, colors):
    def solve(img, cam, out_root, overlay_root=None):
        res = {"camera": cam, "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1], "reproj_error_mm": 1.8,
               "orientation": {"k": 0, "confidence": 0.9, "resolved": True},
               "wires": {"n_detected": wires, "n_interpolated": 0}, "rings_gate": RINGS}
        if colors is not None:
            res["wire_colors"] = colors
        d = Path(out_root) / ("cam%d" % cam)
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(res))
        return res
    return solve


def _frames():
    return {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}


def _calibrate(tmp_path, mk_app, monkeypatch, wires, colors):
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", _solver(wires, colors))
    root = tmp_path / "calib"
    app = mk_app(_frames, calibrate_fn=_frames, calibrate_out_root=root)
    return TestClient(app).post("/calibrate"), root


@pytest.mark.parametrize("wires", [16, 17])
def test_16_or_17_wires_go_live_when_rings_and_colours_agree(tmp_path, mk_app, monkeypatch, wires):
    r, root = _calibrate(tmp_path, mk_app, monkeypatch, wires, AGREE)
    assert r.status_code == 200, r.text
    assert all((root / ("cam%d" % c) / "calibration.json").is_file() for c in (0, 1, 2))


@pytest.mark.parametrize("wires, colors", [(17, SLIPPED), (17, None), (15, AGREE)])
def test_otherwise_the_missing_wires_still_refuse_it(tmp_path, mk_app, monkeypatch, wires, colors):
    r, root = _calibrate(tmp_path, mk_app, monkeypatch, wires, colors)
    assert r.status_code == 422
    assert [c["why"]["code"] for c in r.json()["detail"]["cams"]] == ["wires"] * 3
    assert not (root / "cam0" / "calibration.json").exists()


def test_the_log_says_which_sign_was_missing():
    why = calmod.camera_reject_reason({"cam": 1, "ok": True, "reproj_mm": 1.8, "wires": 17, "interp": 0,
                                       "rings_gate": RINGS, "wire_colors": SLIPPED})
    assert why is not None and why["code"] == "wires"
    assert "18/20" in why["text"] and "16/20" in why["text"] and str(params._CAL_CONFIRM_FLIPS) in why["text"]


def test_the_double_check_can_be_switched_off(monkeypatch):
    cam = {"cam": 1, "ok": True, "reproj_mm": 1.8, "wires": 17, "interp": 0, "rings_gate": RINGS, "wire_colors": AGREE}
    assert calmod.camera_reject_reason(cam) is None
    monkeypatch.setattr(params, "_CAL_MIN_WIRES_CONFIRMED", params._CAL_MIN_WIRES)
    assert calmod.camera_reject_reason(cam) is not None


def _live(mk_app, monkeypatch, colors):
    monkeypatch.setattr("calibration.align_blueprint.align_blueprint",
                        lambda rgb, **k: {"ok": True, "H": np.eye(3), "reproj_mm": 1.8, "n_wires": 17, "work_image": rgb})
    monkeypatch.setattr("calibration.align_blueprint.project_model_overlay", lambda img, H: img)
    monkeypatch.setattr("calibration.wire_color_check.check_homography_colors", lambda img, H: {
        "rings": {k: {"flips": 20, "same": 0, "mean_score": 0.5, "details": []} for k in RINGS},
        "radial": {k: {"flips": v} for k, v in colors.items()}})

    class Monitor:
        def latest(self, cam=None):
            f = _frames()
            return f if cam is None else {cam: f[cam]}

        def start(self): ...
        def stop(self): ...
    return TestClient(mk_app(_frames, calibrate_fn=_frames, monitor=Monitor())).get("/calibrate/live/0.jpg")


def test_the_live_view_turns_green_by_the_same_rule(mk_app, monkeypatch):
    assert _live(mk_app, monkeypatch, AGREE).headers["x-cal-ok"] == "1"


def test_the_live_view_stays_red_by_the_same_rule(mk_app, monkeypatch):
    r = _live(mk_app, monkeypatch, SLIPPED)
    assert (r.headers["x-cal-ok"], r.headers["x-cal-why"]) == ("0", "wires")


@pytest.mark.parametrize("colors, judged", [(AGREE, True), (SLIPPED, False)])
def test_a_board_calibrated_with_17_wires_can_still_be_checked_for_drift(tmp_path, monkeypatch, colors, judged):
    from trainer.pipeline.calib import drift_from_frames
    solve = _solver(17, colors)
    for c in (0, 1, 2):
        solve(None, c, out_root=tmp_path)
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", solve)
    monkeypatch.setattr("calibration.frames.drift_deg", lambda a, b, cam: 0.1)
    out = drift_from_frames(str(tmp_path), _frames(), (0, 1, 2), "id")
    assert out["ok"] is judged
    if not judged:
        assert "17 wires" in out["reason"]
