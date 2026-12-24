import json

from calibration.autocalibrate import calibrate_camera
from calibration.tests.conftest import requires_certified


@requires_certified
def test_calibrate_cam0_writes_valid_json(tmp_path, monkeypatch):
    # The repo's data/calibration/ is the PINNED legacy training anchor and must never be
    # mutated by tests (the solver's orientation gauge is nondeterministic, so a rewrite
    # can silently rotate the frame — see calibration/frames.py LEGACY_EXPECTED_ID).
    # Redirect calibration.json (out_root) AND the stage overlays (io_util.CALIB_OUT).
    monkeypatch.setattr("calibration.io_util.CALIB_OUT", tmp_path)
    res = calibrate_camera(0, out_root=tmp_path)
    assert res["camera"] == 0
    assert len(res["homography"]) == 9
    # Junction blueprint: multi-radius LS is typically ~1–4 mm.
    assert res["reproj_error_mm"] < 8.0, res["reproj_error_mm"]
    assert "orientation" in res and "resolved" in res["orientation"]
    assert res.get("pixel_space") == "raw"
    assert res.get("blueprint", {}).get("double_source") == "junctions"
    rg = res.get("rings_gate") or {}
    assert rg.get("double_outer", {}).get("flips", 0) >= 16
    assert rg.get("triple_outer", {}).get("flips", 0) >= 16
    out = tmp_path / "cam0" / "calibration.json"
    assert out.exists()
    saved = json.loads(out.read_text())
    assert saved["homography"] == res["homography"]
    assert saved.get("pixel_space") == res.get("pixel_space")
    assert (tmp_path / "cam0" / "overlays" / "stage2_wires.png").exists()
    # Fit-time bull + wire∩ring pixels stamped for /calibrate/verify
    anc = saved.get("anchors")
    assert isinstance(anc, dict), saved.keys()
    assert anc.get("schema") == 1
    assert anc.get("bull_px") and len(anc["bull_px"]) == 2
    assert anc.get("double_px") and len(anc["double_px"]) >= 12

