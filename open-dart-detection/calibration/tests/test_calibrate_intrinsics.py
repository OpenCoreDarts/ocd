"""Deterministic synthetic tests for the checkerboard intrinsic-calibration pipeline.

No real images are required.  A known camera matrix is used to project a
9×6 checkerboard grid at several synthetic poses; cv2.calibrateCamera is
then called on the projected corner sets.  The recovered focal lengths must
be within 2% of the ground-truth values.

A second group of tests covers ``calibration.intrinsics.load_for_camera``:
  - Fallback to estimated intrinsics when no JSON file is present.
  - Correct loading of the canonical JSON schema written by calibrate_intrinsics.py.
"""
from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from calibration.intrinsics import (
    estimated_ov9732,
    load_for_camera,
    load_intrinsics,
)
from calibration.checkerboard.calibrate_intrinsics import (
    _build_objpoints,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_K(fx: float, fy: float, cx: float, cy: float) -> np.ndarray:
    return np.array([[fx, 0.0, cx],
                     [0.0, fy, cy],
                     [0.0, 0.0, 1.0]], dtype=np.float64)


def _synthetic_calibration_dataset(
    K_true: np.ndarray,
    dist_true: np.ndarray,
    cols: int,
    rows: int,
    n_poses: int = 20,
    img_size: tuple[int, int] = (1280, 720),
) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """Generate synthetic object/image point pairs for cv2.calibrateCamera.

    Projects the unit checkerboard grid at `n_poses` distinct camera poses and
    returns (objpoints, imgpoints) lists ready to pass directly to
    calibrateCamera.

    The poses are constructed to give good coverage: the board is placed in
    front of the camera at varying distances, tilts, and lateral positions so
    that the calibration is well-conditioned.
    """
    template = _build_objpoints(cols, rows)

    # Centre the board so that the projection centre will vary.
    # Shift the template to be roughly centred on (0,0) in world space.
    board_centre = template[:, :2].mean(axis=0)
    template_centred = template.copy()
    template_centred[:, :2] -= board_centre

    rng = np.random.default_rng(42)  # deterministic

    objpoints: list[np.ndarray] = []
    imgpoints: list[np.ndarray] = []

    w, h = img_size
    # Camera is placed along +Z looking toward the board (negative Z direction
    # in OpenCV convention means the board is in front).  We place the board
    # at z=0 in world coords and position the camera above it.
    base_z = 350.0  # mm — representative of a dart-camera distance

    for i in range(n_poses):
        # Vary pose: small rotation around X/Y/Z + lateral translation.
        rx = rng.uniform(-0.25, 0.25)   # radians
        ry = rng.uniform(-0.25, 0.25)
        rz = rng.uniform(-0.15, 0.15)
        tx = rng.uniform(-80.0, 80.0)   # mm
        ty = rng.uniform(-50.0, 50.0)
        tz = base_z + rng.uniform(-40.0, 40.0)

        rvec = np.array([rx, ry, rz], dtype=np.float64)
        tvec = np.array([tx, ty, tz], dtype=np.float64)

        pts_proj, _ = cv2.projectPoints(
            template_centred.astype(np.float32),
            rvec, tvec, K_true, dist_true,
        )
        pts_proj = pts_proj.reshape(-1, 1, 2)

        # Only keep poses where all corners fall inside the image.
        visible = np.all(
            (pts_proj[:, 0, 0] >= 0) & (pts_proj[:, 0, 0] < w) &
            (pts_proj[:, 0, 1] >= 0) & (pts_proj[:, 0, 1] < h)
        )
        if not visible:
            continue

        objpoints.append(template)  # calibrateCamera uses un-centred template
        # Re-project with the un-centred template to get consistent imgpoints.
        pts2, _ = cv2.projectPoints(
            template.astype(np.float32), rvec, tvec, K_true, dist_true,
        )
        imgpoints.append(pts2.reshape(-1, 1, 2).astype(np.float32))

    if len(objpoints) < 10:
        raise RuntimeError(
            f"Only {len(objpoints)} valid poses generated — increase n_poses."
        )
    return objpoints, imgpoints


# ---------------------------------------------------------------------------
# 1. Synthetic calibration accuracy tests
# ---------------------------------------------------------------------------

class TestSyntheticCalibration:
    """cv2.calibrateCamera recovers ground-truth fx/fy within 2%."""

    @pytest.fixture(scope="class")
    def calibration_result(self):
        """Run calibration once; share result across tests in this class."""
        cols, rows = 9, 6
        img_size = (1280, 720)
        fx_true, fy_true = 940.0, 938.0
        cx_true, cy_true = 640.0, 360.0
        K_true = _make_K(fx_true, fy_true, cx_true, cy_true)
        dist_true = np.zeros(5, dtype=np.float64)  # zero distortion

        objpoints, imgpoints = _synthetic_calibration_dataset(
            K_true, dist_true, cols, rows, n_poses=30, img_size=img_size
        )
        assert len(objpoints) >= 10, "Need at least 10 valid poses for calibration."

        rms, K_rec, dist_rec, _, _ = cv2.calibrateCamera(
            objpoints, imgpoints, img_size, None, None
        )
        return {
            "K_true": K_true,
            "K_rec": K_rec,
            "dist_true": dist_true,
            "dist_rec": dist_rec.flatten(),
            "rms": rms,
            "fx_true": fx_true,
            "fy_true": fy_true,
            "cx_true": cx_true,
            "cy_true": cy_true,
        }

    def test_fx_within_2_percent(self, calibration_result):
        """Recovered fx is within 2% of the ground-truth value."""
        r = calibration_result
        fx_rec = r["K_rec"][0, 0]
        rel_err = abs(fx_rec - r["fx_true"]) / r["fx_true"]
        assert rel_err < 0.02, (
            f"fx error {rel_err*100:.2f}% exceeds 2% tolerance "
            f"(true={r['fx_true']:.1f}, recovered={fx_rec:.1f})"
        )

    def test_fy_within_2_percent(self, calibration_result):
        """Recovered fy is within 2% of the ground-truth value."""
        r = calibration_result
        fy_rec = r["K_rec"][1, 1]
        rel_err = abs(fy_rec - r["fy_true"]) / r["fy_true"]
        assert rel_err < 0.02, (
            f"fy error {rel_err*100:.2f}% exceeds 2% tolerance "
            f"(true={r['fy_true']:.1f}, recovered={fy_rec:.1f})"
        )

    def test_rms_below_threshold(self, calibration_result):
        """RMS reprojection error on noise-free synthetic data is tiny (<0.01 px)."""
        rms = calibration_result["rms"]
        assert rms < 0.01, (
            f"Unexpected RMS {rms:.6f} px on noise-free synthetic data — "
            "suggests a bug in objpoint construction."
        )

    def test_cx_cy_close_to_truth(self, calibration_result):
        """Recovered principal point is within 10 px of the ground truth."""
        r = calibration_result
        cx_rec = r["K_rec"][0, 2]
        cy_rec = r["K_rec"][1, 2]
        assert abs(cx_rec - r["cx_true"]) < 10.0, f"cx off: {cx_rec:.1f} vs {r['cx_true']:.1f}"
        assert abs(cy_rec - r["cy_true"]) < 10.0, f"cy off: {cy_rec:.1f} vs {r['cy_true']:.1f}"

    def test_objpoint_construction(self):
        """_build_objpoints returns a (54, 3) float32 array for a 9×6 grid."""
        pts = _build_objpoints(9, 6)
        assert pts.shape == (54, 3), f"Expected (54, 3), got {pts.shape}"
        assert pts.dtype == np.float32
        # Z column is all zeros (planar board).
        assert np.all(pts[:, 2] == 0.0)
        # First point is (0,0,0); last is (8,5,0).
        assert list(pts[0, :2]) == [0.0, 0.0]
        assert list(pts[-1, :2]) == [8.0, 5.0]

    def test_calibration_with_distortion(self):
        """With mild radial distortion, fx/fy are still recovered within 2%."""
        cols, rows = 9, 6
        img_size = (1280, 720)
        fx_true, fy_true = 950.0, 948.0
        K_true = _make_K(fx_true, fy_true, 640.0, 360.0)
        # Mild barrel distortion (k1=-0.1, k2=0.05).
        dist_true = np.array([-0.1, 0.05, 0.0, 0.0, 0.0], dtype=np.float64)

        objpoints, imgpoints = _synthetic_calibration_dataset(
            K_true, dist_true, cols, rows, n_poses=40, img_size=img_size
        )
        rms, K_rec, dist_rec, _, _ = cv2.calibrateCamera(
            objpoints, imgpoints, img_size, None, None
        )
        fx_rec = K_rec[0, 0]
        fy_rec = K_rec[1, 1]

        assert abs(fx_rec - fx_true) / fx_true < 0.02, (
            f"fx error {abs(fx_rec - fx_true)/fx_true*100:.2f}% > 2% with distortion"
        )
        assert abs(fy_rec - fy_true) / fy_true < 0.02, (
            f"fy error {abs(fy_rec - fy_true)/fy_true*100:.2f}% > 2% with distortion"
        )


# ---------------------------------------------------------------------------
# 2. load_for_camera fallback and loader tests
# ---------------------------------------------------------------------------

class TestLoadForCamera:
    """load_for_camera falls back to estimates when no JSON is present."""

    def test_fallback_returns_estimated_k(self, tmp_path, monkeypatch):
        """When no calibration file exists, load_for_camera returns estimated_ov9732 K."""
        # Patch the _INTRINSICS_DIR to an empty temp directory.
        monkeypatch.setattr(
            "calibration.intrinsics._INTRINSICS_DIR", tmp_path
        )
        # Also clear the warned set so we get a fresh message (not strictly needed).
        import calibration.intrinsics as _m
        _m._ESTIMATE_WARNED.clear()

        K, dist = load_for_camera(0)
        K_est, dist_est = estimated_ov9732()

        np.testing.assert_array_equal(K, K_est)
        np.testing.assert_array_equal(dist, dist_est)

    def test_fallback_all_three_cameras(self, tmp_path, monkeypatch):
        """Fallback works for cam 0, 1, and 2."""
        monkeypatch.setattr("calibration.intrinsics._INTRINSICS_DIR", tmp_path)
        import calibration.intrinsics as _m
        _m._ESTIMATE_WARNED.clear()

        K_est, dist_est = estimated_ov9732()
        for cam in range(3):
            K, dist = load_for_camera(cam)
            np.testing.assert_array_equal(K, K_est)
            np.testing.assert_array_equal(dist, dist_est)

    def test_loads_real_file_when_present(self, tmp_path, monkeypatch):
        """When a calibration JSON exists, load_for_camera returns its values."""
        monkeypatch.setattr("calibration.intrinsics._INTRINSICS_DIR", tmp_path)
        import calibration.intrinsics as _m
        _m._ESTIMATE_WARNED.clear()

        fx_real, fy_real = 955.3, 952.7
        cx_real, cy_real = 638.1, 361.4
        dist_real = [-0.08, 0.04, 0.001, -0.002, 0.0]

        calib_data = {
            "intrinsic_matrix": [[fx_real, 0.0, cx_real],
                                  [0.0, fy_real, cy_real],
                                  [0.0, 0.0, 1.0]],
            "distortion_coef": dist_real,
            "rms_reproj_px": 0.45,
            "image_size": [1280, 720],
            "n_frames": 22,
            "pattern": "9x6",
        }
        (tmp_path / "cam1.json").write_text(json.dumps(calib_data))

        K, dist = load_for_camera(1)

        assert abs(K[0, 0] - fx_real) < 1e-9, f"fx mismatch: {K[0,0]} vs {fx_real}"
        assert abs(K[1, 1] - fy_real) < 1e-9, f"fy mismatch: {K[1,1]} vs {fy_real}"
        assert abs(K[0, 2] - cx_real) < 1e-9, f"cx mismatch: {K[0,2]} vs {cx_real}"
        assert abs(K[1, 2] - cy_real) < 1e-9, f"cy mismatch: {K[1,2]} vs {cy_real}"
        np.testing.assert_allclose(dist, dist_real, atol=1e-12)

    def test_fallback_does_not_override_real_file(self, tmp_path, monkeypatch):
        """Cam 0 with a real file + cam 1 without both behave independently."""
        monkeypatch.setattr("calibration.intrinsics._INTRINSICS_DIR", tmp_path)
        import calibration.intrinsics as _m
        _m._ESTIMATE_WARNED.clear()

        fx_cam0 = 960.0
        calib_data = {
            "intrinsic_matrix": [[fx_cam0, 0.0, 640.0],
                                  [0.0, fx_cam0, 360.0],
                                  [0.0, 0.0, 1.0]],
            "distortion_coef": [0.0, 0.0, 0.0, 0.0, 0.0],
            "rms_reproj_px": 0.3,
            "image_size": [1280, 720],
            "n_frames": 25,
            "pattern": "9x6",
        }
        (tmp_path / "cam0.json").write_text(json.dumps(calib_data))

        K0, _ = load_for_camera(0)
        K1, _ = load_for_camera(1)  # no file → estimated

        assert abs(K0[0, 0] - fx_cam0) < 1e-9
        K_est, _ = estimated_ov9732()
        np.testing.assert_array_equal(K1, K_est)

    def test_a_writable_data_dir_is_read_before_the_package_path(self, tmp_path, monkeypatch):
        """A packaged board writes intrinsics under its data dir, not the install tree."""
        package = tmp_path / "package"
        data = tmp_path / "data"
        package.mkdir()
        (data / "intrinsics").mkdir(parents=True)
        monkeypatch.setattr("calibration.intrinsics._INTRINSICS_DIR", package)
        monkeypatch.setenv("DT_DATA_DIR", str(data))
        monkeypatch.delenv("DT_OUT_DIR", raising=False)
        import calibration.intrinsics as _m
        _m._ESTIMATE_WARNED.clear()

        fx_data, fx_pkg = 970.0, 910.0
        def _doc(fx):
            return {
                "intrinsic_matrix": [[fx, 0.0, 640.0], [0.0, fx, 360.0], [0.0, 0.0, 1.0]],
                "distortion_coef": [0.0, 0.0, 0.0, 0.0, 0.0],
            }
        (package / "cam0.json").write_text(json.dumps(_doc(fx_pkg)))
        (data / "intrinsics" / "cam0.json").write_text(json.dumps(_doc(fx_data)))

        K, _ = load_for_camera(0)
        assert abs(K[0, 0] - fx_data) < 1e-9


# ---------------------------------------------------------------------------
# 3. load_intrinsics schema tests
# ---------------------------------------------------------------------------

class TestLoadIntrinsics:
    """load_intrinsics handles both the canonical and legacy JSON schemas."""

    def test_canonical_schema(self, tmp_path):
        """Canonical 'intrinsic_matrix' / 'distortion_coef' keys are loaded correctly."""
        data = {
            "intrinsic_matrix": [[800.0, 0.0, 320.0],
                                  [0.0, 800.0, 240.0],
                                  [0.0, 0.0, 1.0]],
            "distortion_coef": [-0.1, 0.05, 0.0, 0.0, 0.0],
            "rms_reproj_px": 0.55,
            "image_size": [640, 480],
            "n_frames": 20,
            "pattern": "9x6",
        }
        p = tmp_path / "cam0.json"
        p.write_text(json.dumps(data))
        K, dist = load_intrinsics(p)
        assert K.shape == (3, 3)
        assert abs(K[0, 0] - 800.0) < 1e-9
        assert len(dist) == 5

    def test_legacy_schema(self, tmp_path):
        """Legacy 'K' / 'dist' keys are also accepted."""
        data = {
            "K": [[700.0, 0.0, 320.0],
                  [0.0, 700.0, 240.0],
                  [0.0, 0.0, 1.0]],
            "dist": [0.0, 0.0, 0.0, 0.0, 0.0],
        }
        p = tmp_path / "cam0.json"
        p.write_text(json.dumps(data))
        K, dist = load_intrinsics(p)
        assert abs(K[0, 0] - 700.0) < 1e-9
