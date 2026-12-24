"""Synthetic geometry tests for 3D dart-line triangulation.

A known 3D dart axis (contact point on the board plane + direction toward
the cameras) is projected into synthetic cameras; per-view 2D lines are
back-projected to planes and intersected; the recovered z=0 contact point
must match the ground truth to < 1 mm.
"""
import cv2
import numpy as np

from calibration.board_model import score_at
from calibration.intrinsics import estimated_ov9732
from calibration.triangulate import back_project_line, triangulate_dart_line


def _make_camera(rvec, tvec, K):
    R, _ = cv2.Rodrigues(np.asarray(rvec, dtype=np.float64))
    t = np.asarray(tvec, dtype=np.float64).reshape(3, 1)
    return R, t


def _project_line(contact, axis_dir, rvec, tvec, K, dist):
    """Project two points of the 3D dart axis into a camera -> 2D (point, dir)."""
    p3d = np.array([contact + 30.0 * axis_dir, contact + 120.0 * axis_dir])
    px, _ = cv2.projectPoints(p3d, np.asarray(rvec, dtype=np.float64),
                              np.asarray(tvec, dtype=np.float64), K, dist)
    px = px.reshape(2, 2)
    d = px[1] - px[0]
    return px[0], d / np.linalg.norm(d)


# Shared synthetic rig (mirrors test_triangulate.py poses).
_RIG = [
    (np.array([np.radians(15.0), 0.0, 0.0]), np.array([0.0, 0.0, 400.0])),
    (np.array([np.radians(10.0), np.radians(-5.0), 0.0]), np.array([80.0, -50.0, 420.0])),
    (np.array([np.radians(14.0), np.radians(4.0), 0.0]), np.array([-40.0, 20.0, 390.0])),
]


def _planes_for(contact, axis_dir, K, dist, cams=(0, 1, 2)):
    planes = []
    for i in range(3):
        if i not in cams:
            planes.append(None)
            continue
        rvec, tvec = _RIG[i]
        R, t = _make_camera(rvec, tvec, K)
        pt2d, dir2d = _project_line(contact, axis_dir, rvec, tvec, K, dist)
        planes.append(back_project_line(K, dist, R, t, pt2d, dir2d))
    return planes


class TestLineTriangulation:
    def test_recovers_outer_contact_point(self):
        """A D19-region contact with an angled dart is recovered to < 1 mm."""
        K, dist = estimated_ov9732()
        contact = np.array([-50.0, -158.0, 0.0])           # outer board, lower-left
        axis_dir = np.array([0.25, 0.15, -1.0])
        axis_dir /= np.linalg.norm(axis_dir)               # toward the cameras (z<0 side)

        # min_angle_deg=5: the synthetic rig's baselines sit near the production
        # 10° gate; geometry validation is decoupled from gate tuning (the gate
        # has its own test below).
        res = triangulate_dart_line(_planes_for(contact, axis_dir, K, dist), min_angle_deg=5.0)
        assert res is not None
        point_3d, spread, n_pairs = res
        err = float(np.linalg.norm(point_3d - contact))
        assert err < 1.0, f"contact error {err:.3f} mm (recovered {point_3d})"
        assert spread < 0.1, f"noise-free spread should be ~0, got {spread:.4f}"
        # The cam1-cam2 planes are nearly co-planar for this dart (0.85°
        # dihedral) and are correctly dropped by the conditioning gate, so
        # only 2 of the 3 pairs contribute.
        assert n_pairs == 2

    def test_two_cameras_suffice(self):
        K, dist = estimated_ov9732()
        contact = np.array([0.0, 103.0, 0.0])              # T20 centreline
        axis_dir = np.array([-0.1, 0.3, -1.0])
        axis_dir /= np.linalg.norm(axis_dir)

        res = triangulate_dart_line(
            _planes_for(contact, axis_dir, K, dist, cams=(0, 1)), min_angle_deg=5.0
        )
        assert res is not None
        point_3d, _, n_pairs = res
        assert n_pairs == 1
        assert float(np.linalg.norm(point_3d - contact)) < 1.0
        assert score_at(float(point_3d[0]), float(point_3d[1])) == "T20"

    def test_fewer_than_two_planes_returns_none(self):
        K, dist = estimated_ov9732()
        contact = np.array([0.0, 103.0, 0.0])
        axis_dir = np.array([0.0, 0.3, -1.0])
        axis_dir /= np.linalg.norm(axis_dir)
        planes = _planes_for(contact, axis_dir, K, dist, cams=(0,))
        assert triangulate_dart_line(planes) is None

    def test_near_parallel_planes_rejected(self):
        """Two planes meeting below the angle gate yield no usable pair."""
        n = np.array([0.0, 1.0, 0.0])
        n2 = np.array([0.0, np.cos(np.radians(3.0)), np.sin(np.radians(3.0))])
        planes = [(np.array([0.0, 0.0, -400.0]), n),
                  (np.array([100.0, 0.0, -400.0]), n2),
                  None]
        assert triangulate_dart_line(planes, min_angle_deg=10.0) is None
