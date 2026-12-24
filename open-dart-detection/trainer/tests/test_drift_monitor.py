"""Passive cross-camera agreement drift monitor (TODO continuous-drift prototype).

Per-throw board-mm tips from each camera should agree. A drifted camera is the
odd one out, persistently, across a rolling window. Never auto-recalibrates —
it only names the camera and asks for a drift check.
"""
import numpy as np
from fastapi.testclient import TestClient


def test_module_is_importable():
    from trainer import drift_monitor  # noqa: F401


def test_tips_from_pixels_uses_the_shipped_homography_map():
    from calibration.undistort import map_pixel_to_board
    from trainer.drift_monitor import tips_from_pixels

    # Identity H: board-mm == pixels. A 2x scale on cam1 must show up in the result.
    H0 = np.eye(3)
    H1 = np.array([[2.0, 0, 0], [0, 2.0, 0], [0, 0, 1.0]], float)
    H2 = np.eye(3)
    pixels = {0: (10.0, 20.0), 1: (10.0, 20.0), 2: (10.0, 20.0)}
    Hs = {0: H0, 1: H1, 2: H2}
    tips = tips_from_pixels(pixels, Hs)
    assert tips[0] == map_pixel_to_board(H0, 10.0, 20.0)
    assert tips[1] == map_pixel_to_board(H1, 10.0, 20.0)
    assert tips[2] == map_pixel_to_board(H2, 10.0, 20.0)
    assert tips[1][0] == 2 * tips[0][0]


def test_residuals_name_the_odd_camera():
    from trainer.drift_monitor import residuals_mm, odd_camera

    tips = {
        0: (0.0, 0.0),
        1: (0.4, 0.1),
        2: (30.0, 0.0),  # cam2 walked off
    }
    res = residuals_mm(tips)
    assert set(res) == {0, 1, 2}
    assert res[2] > res[0] and res[2] > res[1]
    assert odd_camera(res) == 2


def test_agreed_cameras_have_near_zero_residual():
    from trainer.drift_monitor import residuals_mm

    tips = {0: (5.0, 5.0), 1: (5.1, 4.9), 2: (4.95, 5.05)}
    res = residuals_mm(tips)
    assert max(res.values()) < 1.0


def test_monitor_ignores_a_one_off_and_flags_a_persistent_cam():
    from trainer.drift_monitor import DriftMonitor

    mon = DriftMonitor(window=5, warn_mm=8.0, min_hits=4)
    good = {0: (0.0, 0.0), 1: (0.2, 0.0), 2: (0.0, 0.2)}
    spike = {0: (0.0, 0.0), 1: (0.2, 0.0), 2: (40.0, 0.0)}
    out = mon.observe(spike)
    assert out["flagged"] is None
    assert out["nudge"] is None
    for _ in range(4):
        out = mon.observe(spike)
    assert out["flagged"] == 2
    assert "cam 2" in out["nudge"].lower() or "cam2" in out["nudge"].lower()
    # a later clean window clears the flag
    for _ in range(5):
        out = mon.observe(good)
    assert out["flagged"] is None


def test_status_exposes_agreement_when_the_monitor_is_armed(tmp_path, monkeypatch):
    """On by default (0.11.82): the snapshot is on /status."""
    monkeypatch.setenv("DT_DRIFT_MONITOR", "1")
    # params is already imported in many modules; set the flag the shipped reader uses.
    import trainer.params as params
    monkeypatch.setattr(params, "DRIFT_MONITOR", True, raising=False)

    from trainer.server import create_app

    f = np.zeros((720, 1280, 3), np.uint8)
    frames = {0: f.copy(), 1: f.copy(), 2: f.copy()}
    app = create_app(str(tmp_path), capture_fn=lambda: frames, ts_fn=lambda: "1")
    # The composition root must have installed a monitor on the pipeline/session.
    # create_app stores the pipeline on ctx; /status reads game_view.
    cl = TestClient(app)
    d = cl.get("/status").json()
    agr = (d.get("calibration") or {}).get("agreement")
    assert agr is not None
    assert "flagged" in agr
    assert agr.get("enabled") is True


# ---- what the monitor may and may not do ----

def test_two_cameras_cannot_name_an_odd_one_and_add_no_hit():
    """With two tips the median is their midpoint, so both get the same residual: there is no
    odd camera. One board logged 37.0/37.0 and 8.01/8.01 samples, and each one
    counted as a hit for BOTH cameras — that is what tipped two flags on a board that had
    not moved. A two-camera sample is still logged, but it never builds a flag."""
    from trainer.drift_monitor import DriftMonitor

    mon = DriftMonitor(window=8, warn_mm=8.0, min_hits=4)
    out = None
    for _ in range(6):
        out = mon.observe({0: (0.0, 0.0), 1: (40.0, 0.0)})
    assert out is not None
    assert out["per_cam_mm"] == {"0": 20.0, "1": 20.0}       # still logged
    assert out["odd_camera"] is None
    assert out["flagged"] is None
    assert mon.snapshot()["flagged"] is None


# The seven drift_observe samples a board logged right after its 17:39 recalibration
# (the post-recalibration event log). Nothing moved: camera_fit held every camera at
# its calibrated fit. The monitor flagged cam 0 on the fourth, carried by a two-camera sample.
_RIG_A_POST_RECAL = [
    {"0": 9.26, "1": 17.0, "2": 14.23},
    {"0": 10.84, "1": 27.41, "2": 13.98},
    {"0": 37.0, "1": 37.0},
    {"0": 14.51, "1": 3.54, "2": 1.67},
    {"0": 0.17, "1": 0.27, "2": 20.96},
    {"0": 1.36, "1": 1.36},
    {"0": 6.88, "1": 56.05, "2": 4.24},
]


def test_a_freshly_calibrated_board_raises_no_flag(monkeypatch):
    """Replays the residuals above through the monitor's own counting (observe() recomputes
    residuals from tips, so the hit bookkeeping is driven directly)."""
    from trainer import drift_monitor
    from trainer.drift_monitor import DriftMonitor

    mon = DriftMonitor()
    rows = iter(_RIG_A_POST_RECAL)
    monkeypatch.setattr(drift_monitor, "residuals_mm",
                        lambda _tips: {int(k): v for k, v in next(rows).items()})
    flags = [mon.observe({})["flagged"] for _ in _RIG_A_POST_RECAL]
    assert flags == [None] * len(_RIG_A_POST_RECAL)


def test_a_camera_that_walked_off_is_still_flagged_through_two_camera_samples():
    """The two-camera rule must not blind the monitor: a persistent three-camera outlier is
    flagged even with two-camera samples between its hits."""
    from trainer.drift_monitor import DriftMonitor

    mon = DriftMonitor(window=8, warn_mm=8.0, min_hits=4)
    moved = {0: (0.0, 0.0), 1: (0.5, 0.0), 2: (30.0, 0.0)}
    pair = {0: (0.0, 0.0), 1: (0.5, 0.0)}
    out = None
    for tips in (moved, pair, moved, pair, moved, moved):
        out = mon.observe(tips)
    assert out is not None and out["flagged"] == 2


def test_the_monitor_thresholds_are_per_rig_tunables():
    """Tunings are config, not constants: window / warn mm / hits come from DT_* with today's
    values as defaults."""
    import importlib
    import trainer.params as params

    assert (params.DRIFT_WINDOW, params.DRIFT_WARN_MM, params.DRIFT_MIN_HITS) == (8, 8.0, 4)
    from trainer.drift_monitor import maybe_build
    mon = maybe_build(True)
    assert mon is not None
    assert (mon.window, mon.warn_mm, mon.min_hits) == (8, 8.0, 4)
    try:
        import os
        os.environ.update({"DT_DRIFT_WINDOW": "12", "DT_DRIFT_WARN_MM": "15",
                           "DT_DRIFT_MIN_HITS": "6"})
        importlib.reload(params)
        mon = maybe_build(True)
        assert mon is not None
        assert (mon.window, mon.warn_mm, mon.min_hits) == (12, 15.0, 6)
    finally:
        for k in ("DT_DRIFT_WINDOW", "DT_DRIFT_WARN_MM", "DT_DRIFT_MIN_HITS"):
            os.environ.pop(k, None)
        importlib.reload(params)
