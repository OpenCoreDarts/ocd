import numpy as np
from calibration.board_model import DOUBLE_OUTER_MM
from calibration.homography import (solve_from_detected_wires,
                                     model_ring_points, ray_ellipse_point)


def test_model_ring_points_on_the_outer_double_are_on_its_radius():
    pts = model_ring_points(DOUBLE_OUTER_MM)
    assert pts.shape == (20, 2)
    assert np.allclose(np.linalg.norm(pts, axis=1), 170.0, atol=1e-6)


def test_ray_ellipse_point_axis_aligned_circle():
    e = {"center": (0.0, 0.0), "axes": (200.0, 200.0), "angle": 0.0}  # radius-100 circle
    p = ray_ellipse_point((0.0, 0.0), 0.0, e)            # +x ray
    assert abs(p[0] - 100.0) < 1e-6 and abs(p[1]) < 1e-6
    p2 = ray_ellipse_point((0.0, 0.0), np.pi / 2, e)     # +y ray
    assert abs(p2[0]) < 1e-6 and abs(p2[1] - 100.0) < 1e-6


def test_solve_recovers_known_homography_under_unknown_rotation():
    md = model_ring_points(170.0)
    mt = model_ring_points(107.0)
    A = np.array([[2.0, 0.1, 640.0], [0.05, 1.9, 360.0], [0.0, 0.0, 1.0]])  # board-mm -> pixel
    def to_px(pts):
        ph = np.c_[pts, np.ones(len(pts))]
        q = (A @ ph.T).T
        return q[:, :2] / q[:, 2:3]
    bull_px = to_px(np.zeros((1, 2)))[0]
    shift = 7
    triple_px = np.roll(to_px(mt), shift, axis=0)
    double_px = np.roll(to_px(md), shift, axis=0)
    H, err = solve_from_detected_wires(bull_px, triple_px, double_px)
    assert err < 1.0, err


def test_solve_survives_dropping_any_one_wire():
    """A single miss must not break correspondence.

    With 20 perfect points the fit is ~0 mm. Dropping any one wire and solving on the
    remaining 19 must stay small — the old fill-then-index path jumped to tens of mm.
    """
    md = model_ring_points(170.0)
    mt = model_ring_points(107.0)
    A = np.array([[2.0, 0.1, 640.0], [0.05, 1.9, 360.0], [0.0, 0.0, 1.0]])
    def to_px(pts):
        ph = np.c_[pts, np.ones(len(pts))]
        q = (A @ ph.T).T
        return q[:, :2] / q[:, 2:3]
    bull_px = to_px(np.zeros((1, 2)))[0]
    shift = 3
    triple_px = np.roll(to_px(mt), shift, axis=0)
    double_px = np.roll(to_px(md), shift, axis=0)
    _, err_full = solve_from_detected_wires(bull_px, triple_px, double_px)
    assert err_full < 1.0, err_full
    for i in range(20):
        keep = [j for j in range(20) if j != i]
        _, err = solve_from_detected_wires(bull_px, triple_px[keep], double_px[keep])
        assert err < 1.0, (i, err)
