"""Undistort helpers: identity when dist=0; points match image remap; cal stamps space."""
import json

import numpy as np
import pytest

from calibration.undistort import (
    build_undistort_spec,
    distortion_is_meaningful,
    map_pixel_to_board,
    undistort_image,
    undistort_points,
)
from calibration.tests.conftest import requires_certified


def test_zero_dist_builds_no_spec():
    K = np.eye(3)
    assert build_undistort_spec(K, np.zeros(5), (1280, 720)) is None
    assert not distortion_is_meaningful(np.zeros(5))


def test_undistort_points_agree_with_image_remap():
    """undistortPoints and image remap share the same newK lattice (spot check)."""
    K = np.array([[800.0, 0, 640.0], [0, 800.0, 360.0], [0, 0, 1.0]])
    dist = np.array([-0.15, 0.05, 0.0, 0.0, 0.0])  # mild barrel
    spec = build_undistort_spec(K, dist, (1280, 720), alpha=0.0)
    assert spec is not None
    # Paint fat markers so bilinear remap still finds them after warp.
    img = np.zeros((720, 1280, 3), np.uint8)
    samples = [(400, 200), (900, 500), (640, 360)]
    for i, (x, y) in enumerate(samples):
        cv2 = __import__("cv2")
        cv2.circle(img, (x, y), 4, (200, 50, 50), -1)
    und = undistort_image(img, spec)
    pts_u = undistort_points(np.array(samples, float), spec)
    for i, (xu, yu) in enumerate(pts_u):
        xi, yi = int(round(xu)), int(round(yu))
        assert 0 <= xi < 1280 and 0 <= yi < 720, (i, xu, yu)
        patch = und[max(0, yi - 3):yi + 4, max(0, xi - 3):xi + 4, 0]
        assert patch.max() > 20, (i, xu, yu, int(patch.max()))


def test_map_pixel_identity_without_spec():
    H = np.array([[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]])
    assert map_pixel_to_board(H, 10.0, 20.0, None) == pytest.approx((10.0, 20.0))


@requires_certified
def test_calibrate_defaults_to_raw_even_when_coeffs_present(tmp_path, monkeypatch):
    """Product path prefers raw: checkerboard poly is off by default for board calibrate."""
    from calibration.autocalibrate import calibrate_camera_from_image
    from calibration.io_util import averaged_empty_board
    from calibration.undistort import spec_for_camera

    if spec_for_camera(0) is None:
        pytest.skip("no real distortion coeffs for cam0 in this checkout")
    monkeypatch.setattr("calibration.io_util.CALIB_OUT", tmp_path)
    img = averaged_empty_board(0)
    res = calibrate_camera_from_image(img, 0, out_root=tmp_path, overlay_root=tmp_path)
    assert res["pixel_space"] == "raw"
    assert "undistort" not in res
    assert res.get("undistort_gate", {}).get("reason") == "prefer_raw"
    saved = json.loads((tmp_path / "cam0" / "calibration.json").read_text())
    assert saved["pixel_space"] == "raw"


@requires_certified
def test_prepare_board_image_gates_inflating_undistort():
    """If opt-in undistort inflates the board, fall back to raw."""
    from calibration.undistort import prepare_board_image
    from calibration.io_util import averaged_empty_board

    img = averaged_empty_board(0)
    work, space, spec, gate = prepare_board_image(img, 0, use_undistort=False)
    assert space == "raw" and spec is None
    assert gate.get("reason") == "prefer_raw"
    # Opt-in: may apply or gate; either way must return a usable image.
    work2, space2, _spec2, gate2 = prepare_board_image(img, 0, use_undistort=True)
    assert work2 is not None and work2.shape == img.shape
    assert space2 in ("raw", "undistorted")
    if space2 == "raw" and gate2.get("reason") == "board_inflated":
        assert gate2.get("triple_axis_scale", 1.0) > 1.15
