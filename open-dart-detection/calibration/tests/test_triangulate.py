"""Synthetic, deterministic geometry test for calibration.triangulate.

No real images are loaded.  Two cameras are constructed from scratch with
known intrinsics and known poses, a known 3D board point is projected to
both cameras, and the triangulation is verified to recover the original
point within 1 mm and score it correctly.
"""
import cv2
import numpy as np
import pytest

from calibration.board_model import score_at, TRIPLE_INNER_MM, TRIPLE_OUTER_MM
from calibration.intrinsics import estimated_ov9732
from calibration.triangulate import triangulate_point


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_camera(rvec: np.ndarray, tvec: np.ndarray, K: np.ndarray):
    """Build a projection matrix P = K [R | t] from rvec/tvec."""
    R, _ = cv2.Rodrigues(rvec)
    P = K @ np.hstack([R, tvec.reshape(3, 1)])
    return R, tvec.reshape(3, 1), P


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestTriangulationGeometry:
    """Verify cv2.triangulatePoints round-trip on synthetic camera geometry."""

    def test_triple_20_recovery(self):
        """A point in T20 territory (r=103 mm, top of board) is recovered within 1 mm."""
        K, dist = estimated_ov9732()

        # Known 3D board point: on the T20 triple-ring centreline, straight up.
        r = (TRIPLE_INNER_MM + TRIPLE_OUTER_MM) / 2.0   # 103 mm
        board_pt = np.array([[0.0, r, 0.0]], dtype=np.float64)

        # Camera 0: slightly tilted (15° down around X), 400 mm above board.
        rvec0 = np.array([np.radians(15.0), 0.0, 0.0], dtype=np.float64)
        tvec0 = np.array([0.0, 0.0, 400.0], dtype=np.float64)
        _, _, P0 = _make_camera(rvec0, tvec0, K)

        # Camera 1: slightly off to the side (10° down, 5° right), 420 mm above.
        rvec1 = np.array([np.radians(10.0), np.radians(-5.0), 0.0], dtype=np.float64)
        tvec1 = np.array([80.0, -50.0, 420.0], dtype=np.float64)
        _, _, P1 = _make_camera(rvec1, tvec1, K)

        # Project the board point to both cameras (zero distortion → dist=zeros).
        px0, _ = cv2.projectPoints(board_pt, rvec0, tvec0, K, dist)
        px1, _ = cv2.projectPoints(board_pt, rvec1, tvec1, K, dist)

        # Only pass the two cameras that have observations.
        point_3d, spread = triangulate_point(
            [P0, P1],
            [px0.reshape(2).tolist(), px1.reshape(2).tolist()],
            K, dist,
        )

        # The recovered point should be within 1 mm of the truth.
        err = float(np.linalg.norm(point_3d - board_pt.flatten()))
        assert err < 1.0, (
            f"Triangulation error {err:.3f} mm exceeds 1 mm threshold; "
            f"recovered={point_3d}, expected={board_pt.flatten()}"
        )

        # It should score as T20.
        label = score_at(float(point_3d[0]), float(point_3d[1]))
        assert label == "T20", (
            f"Expected 'T20' but got '{label}' for point {point_3d}"
        )

    def test_bull_recovery(self):
        """A point at the bull (0,0) is recovered within 1 mm and scores BULL."""
        K, dist = estimated_ov9732()

        board_pt = np.array([[0.0, 0.0, 0.0]], dtype=np.float64)

        rvec0 = np.array([np.radians(12.0), 0.0, 0.0], dtype=np.float64)
        tvec0 = np.array([0.0, 0.0, 380.0], dtype=np.float64)
        _, _, P0 = _make_camera(rvec0, tvec0, K)

        rvec1 = np.array([np.radians(12.0), np.radians(8.0), 0.0], dtype=np.float64)
        tvec1 = np.array([-60.0, 0.0, 390.0], dtype=np.float64)
        _, _, P1 = _make_camera(rvec1, tvec1, K)

        px0, _ = cv2.projectPoints(board_pt, rvec0, tvec0, K, dist)
        px1, _ = cv2.projectPoints(board_pt, rvec1, tvec1, K, dist)

        point_3d, _ = triangulate_point(
            [P0, P1],
            [px0.reshape(2).tolist(), px1.reshape(2).tolist()],
            K, dist,
        )

        err = float(np.linalg.norm(point_3d - board_pt.flatten()))
        assert err < 1.0, f"Bull recovery error {err:.3f} mm > 1 mm"

        label = score_at(float(point_3d[0]), float(point_3d[1]))
        assert label == "BULL", f"Expected 'BULL', got '{label}'"

    def test_spread_is_zero_with_perfect_geometry(self):
        """With noise-free projected pixels, cross-pair spread should be very small."""
        K, dist = estimated_ov9732()

        board_pt = np.array([[50.0, 80.0, 0.0]], dtype=np.float64)

        rvec0 = np.array([np.radians(10.0), 0.0, 0.0], dtype=np.float64)
        tvec0 = np.array([0.0, 0.0, 400.0], dtype=np.float64)
        _, _, P0 = _make_camera(rvec0, tvec0, K)

        rvec1 = np.array([np.radians(8.0), np.radians(-6.0), 0.0], dtype=np.float64)
        tvec1 = np.array([70.0, -30.0, 410.0], dtype=np.float64)
        _, _, P1 = _make_camera(rvec1, tvec1, K)

        rvec2 = np.array([np.radians(14.0), np.radians(4.0), 0.0], dtype=np.float64)
        tvec2 = np.array([-40.0, 20.0, 390.0], dtype=np.float64)
        _, _, P2 = _make_camera(rvec2, tvec2, K)

        px0, _ = cv2.projectPoints(board_pt, rvec0, tvec0, K, dist)
        px1, _ = cv2.projectPoints(board_pt, rvec1, tvec1, K, dist)
        px2, _ = cv2.projectPoints(board_pt, rvec2, tvec2, K, dist)

        point_3d, spread = triangulate_point(
            [P0, P1, P2],
            [px0.reshape(2).tolist(), px1.reshape(2).tolist(), px2.reshape(2).tolist()],
            K, dist,
        )

        # With perfect geometry the spread should be negligible (<0.1 mm).
        assert spread < 0.1, f"Unexpected spread {spread:.4f} mm with noise-free input"

    def test_requires_at_least_two_cameras(self):
        """triangulate_point raises ValueError with fewer than 2 observations."""
        K, dist = estimated_ov9732()
        rvec0 = np.array([np.radians(10.0), 0.0, 0.0], dtype=np.float64)
        tvec0 = np.array([0.0, 0.0, 400.0], dtype=np.float64)
        _, _, P0 = _make_camera(rvec0, tvec0, K)

        with pytest.raises(ValueError, match="at least 2"):
            triangulate_point([P0], [[640.0, 360.0]], K, dist)
