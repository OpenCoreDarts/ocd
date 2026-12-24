"""The saved calibration, drawn on a live frame — the "did a camera move?" instrument.

Unlike /calibrate/live/{cam}.jpg (a FRESH solve, wizard-only, heavy) this draws the
homography the rig is actually scoring with. If these rings sit off the metal, the
camera moved. That is the whole product claim, so the geometry is pinned here.
"""
import json
import pathlib

import pytest

import numpy as np
from PIL import Image

FIXTURE = (
    pathlib.Path(__file__).resolve().parents[2]
    / "calibration" / "testdata" / "boards" / "sample-board" / "cam0.png"
)


def _bgr_fixture():
    import cv2
    return cv2.cvtColor(np.asarray(Image.open(_require_board(FIXTURE)).convert("RGB")), cv2.COLOR_RGB2BGR)


def _monitor_serving(frame_bgr):
    """A monitor whose latest(cam) returns a fixed BGR frame for every camera."""
    from trainer.tests.conftest import StubMonitor

    class _M(StubMonitor):
        def latest(self, c=0):
            return {c: frame_bgr.copy()}
    return _M()


def _solve_and_seed(cal_root, frame_bgr, cams=(0, 1, 2), k=3):
    """Seed cal_root with a REAL solve of this frame, stamped confirmed-orientation.

    A real solve (not an identity H) is what makes "the bull lands on the bull"
    meaningful. k != 0 makes composed() differ from the raw homography.
    """
    import cv2
    from calibration.align_blueprint import align_blueprint
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    bp = align_blueprint(rgb, cam=0, try_pnp=False, overlay_root=None)
    assert bp.get("ok"), "fixture frame must solve — it is the suite's known-good board"
    for c in cams:
        d = cal_root / ("cam%d" % c)
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps({
            "camera": c,
            "homography": [float(v) for v in np.asarray(bp["H"], float).ravel()],
            "reproj_error_mm": float(bp["reproj_mm"]),
            "orientation": {"k": k, "confidence": 0.9, "resolved": True, "source": "confirmed"},
            "wires": {"n_detected": 20, "n_interpolated": 0},
        }))
    return np.asarray(bp["H"], float).reshape(3, 3)


def _rgb(b):
    import io
    return np.asarray(Image.open(io.BytesIO(b)).convert("RGB"))


def _ink_mask(rgb_img):
    """Where the overlay painted: saturated bright pixels the dimmed frame cannot have."""
    a = rgb_img.astype(int)
    return ((a.max(axis=2) - a.min(axis=2)) > 120) & (a.max(axis=2) > 200)


def test_overlay_draws_the_saved_calibration(mk_client, tmp_path):
    cal = tmp_path / "cal"
    frame = _bgr_fixture()
    _solve_and_seed(cal, frame)
    client = mk_client(monitor=_monitor_serving(frame), calibrate_out_root=str(cal))

    r = client.get("/camera/0/overlay.jpg")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-cal"] == "saved"
    assert _ink_mask(_rgb(r.content)).sum() > 2000, "overlay not drawn"


def test_overlay_puts_the_bull_where_the_saved_homography_says(mk_client, tmp_path):
    """The geometry pin. The route must draw in the SAME pixel space as the frame it
    returns: an overlay computed on a transformed image (undistorted, rescaled) still
    looks plausible, and a plausible-but-shifted overlay is the one failure this tool
    must never have — it would read as "your camera moved"."""
    from calibration.frames import composed
    cal = tmp_path / "cal"
    frame = _bgr_fixture()
    _solve_and_seed(cal, frame)
    client = mk_client(monitor=_monitor_serving(frame), calibrate_out_root=str(cal))

    r = client.get("/camera/0/overlay.jpg")
    assert r.status_code == 200
    ink = _ink_mask(_rgb(r.content))

    G = np.linalg.inv(composed(str(cal), 0))          # board mm -> pixels
    p = G @ np.array([0.0, 0.0, 1.0])                 # the bull
    bx, by = p[0] / p[2], p[1] / p[2]
    ys, xs = np.nonzero(ink)
    near = (np.abs(xs - bx) < 25) & (np.abs(ys - by) < 25)
    assert near.sum() > 20, (
        "no bull rings within 25px of the projected bull (%.0f, %.0f)" % (bx, by))


def test_overlay_returns_the_raw_frame_when_this_cam_has_no_calibration(mk_client, tmp_path):
    frame = _bgr_fixture()
    client = mk_client(monitor=_monitor_serving(frame),
                       calibrate_out_root=str(tmp_path / "empty"))
    r = client.get("/camera/0/overlay.jpg")
    assert r.status_code == 200
    assert r.headers["x-cal"] == "none"
    # Real board frames have saturated LED/ring colours that trip an ink mask; the pin is that
    # with no cal we re-encode the raw frame (same quality) rather than drawing model rings.
    raw = client.get("/camera/0.jpg")
    assert r.content == raw.content, "no-cal overlay must be the raw frame passthrough"


def test_overlay_503s_without_a_frame_and_404s_without_a_monitor(mk_client, tmp_path):
    from trainer.tests.conftest import StubMonitor

    class _Empty(StubMonitor):
        def latest(self, c=0):
            return {}
    assert mk_client(monitor=_Empty()).get("/camera/0/overlay.jpg").status_code == 503
    assert mk_client().get("/camera/0/overlay.jpg").status_code == 404


def test_overlay_undistorts_first_when_the_cal_was_solved_in_undistorted_space(
        mk_client, tmp_path, monkeypatch):
    """pixel_space:"undistorted" means the saved H expects undistorted pixels. Drawing it
    on the raw frame offsets the rings exactly like a moved camera would."""
    import calibration.undistort as U
    cal = tmp_path / "cal"
    frame = _bgr_fixture()
    _solve_and_seed(cal, frame)
    p = cal / "cam0" / "calibration.json"
    d = json.loads(p.read_text())
    d["pixel_space"] = "undistorted"
    # Full production-shaped spec — undistort_image needs image_size + newK (KeyError otherwise).
    d["undistort"] = {
        "K": [[1000, 0, 640], [0, 1000, 360], [0, 0, 1]],
        "dist": [0.01, 0, 0, 0, 0],
        "newK": [[1000, 0, 640], [0, 1000, 360], [0, 0, 1]],
        "image_size": [1280, 720],
        "alpha": 0.0,
    }
    p.write_text(json.dumps(d))

    calls = []
    real = U.undistort_image
    monkeypatch.setattr(U, "undistort_image", lambda img, spec: calls.append(1) or real(img, spec))

    r = mk_client(monitor=_monitor_serving(frame),
                  calibrate_out_root=str(cal)).get("/camera/0/overlay.jpg")
    assert r.status_code == 200
    assert r.headers["x-cal"] == "saved", "undistort must succeed so the overlay still draws"
    assert calls, "cal is stamped undistorted — the frame must be undistorted before drawing"


def test_overlay_carries_calibration_id_header(mk_client, tmp_path):
    cal = tmp_path / "cal"
    frame = _bgr_fixture()
    _solve_and_seed(cal, frame)
    from calibration.frames import calibration_id
    client = mk_client(monitor=_monitor_serving(frame), calibrate_out_root=str(cal))
    # create_app seeds st.calibration_id from the cal root when all three cams exist
    r = client.get("/camera/0/overlay.jpg")
    assert r.headers["x-calibration-id"] == calibration_id(str(cal))


def test_a_recalibration_takes_effect_without_a_restart(mk_client, tmp_path):
    """st.calibration_id moves on every calibration write — it is the cache key, so a
    recalibrated rig must not keep drawing yesterday's geometry until someone restarts it."""
    cal = tmp_path / "cal"
    frame = _bgr_fixture()
    _solve_and_seed(cal, frame)
    client = mk_client(monitor=_monitor_serving(frame), calibrate_out_root=str(cal))
    first = client.get("/camera/0/overlay.jpg").content

    # a "new calibration": same solve, rotated 12° — and a new id, as a real write produces
    from calibration.frames import calibration_id
    p = cal / "cam0" / "calibration.json"
    d = json.loads(p.read_text())
    H = np.array(d["homography"], float).reshape(3, 3)
    a = np.deg2rad(12.0)
    R = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1.0]])
    d["homography"] = [float(v) for v in (R @ H).ravel()]
    p.write_text(json.dumps(d))
    client.app.state.test_hooks["st"].calibration_id = calibration_id(str(cal))

    assert client.get("/camera/0/overlay.jpg").content != first


def test_one_broken_camera_does_not_blank_the_others(mk_client, tmp_path):
    cal = tmp_path / "cal"
    frame = _bgr_fixture()
    _solve_and_seed(cal, frame)
    (cal / "cam1" / "calibration.json").write_text("{ not json")
    client = mk_client(monitor=_monitor_serving(frame), calibrate_out_root=str(cal))

    bad = client.get("/camera/1/overlay.jpg")
    assert bad.status_code == 200 and bad.headers["x-cal"] == "none"
    good = client.get("/camera/0/overlay.jpg")
    assert good.headers["x-cal"] == "saved"
    assert _ink_mask(_rgb(good.content)).sum() > 2000

def _require_board(path):
    if not pathlib.Path(path).is_file():
        pytest.skip("sample board photo is not in this tree")
    return path

