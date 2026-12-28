from itertools import combinations

import cv2
import numpy as np
import pytest

from calibration.board_model import DOUBLE_OUTER_MM, TRIPLE_OUTER_MM
from calibration.homography import (reproj_error_mm, solve_from_detected_wires,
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


def _board_seen_from_the_side(missing, noise, seed=0):
    """Bull, triple and double points in the picture, without the wires in `missing`."""
    rng = np.random.default_rng(seed)
    view = np.array([[2.1, 0.3, 640.0], [-0.2, 1.7, 360.0], [2e-4, 5e-4, 1.0]])

    def to_px(pts):
        q = (view @ np.c_[pts, np.ones(len(pts))].T).T
        return q[:, :2] / q[:, 2:3] + rng.normal(0, noise, (len(pts), 2))
    keep = [i for i in range(20) if i not in missing]
    return (to_px(np.zeros((1, 2))), np.roll(to_px(model_ring_points(TRIPLE_OUTER_MM)), 7, axis=0)[keep],
            np.roll(to_px(model_ring_points(DOUBLE_OUTER_MM)), 7, axis=0)[keep])


def _try_everything(bull, triple, double):
    """Every way to leave wires out with every turn of the board: slow, and the answer to match."""
    img, best = np.vstack([bull, triple, double]), (None, 1e18)
    for miss in combinations(range(20), 20 - len(double)):
        kept = [i for i in range(20) if i not in miss]
        for k in range(20):
            model = np.vstack([np.zeros((1, 2))] + [np.roll(model_ring_points(r), k, axis=0)[kept]
                                                    for r in (TRIPLE_OUTER_MM, DOUBLE_OUTER_MM)])
            H, _ = cv2.findHomography(img, model, method=0)
            if H is not None and reproj_error_mm(H, img, model) < best[1]:
                best = (H, reproj_error_mm(H, img, model))
    return best


@pytest.mark.parametrize("missing", [(), (4,), (0, 1), (3, 12), (0, 19)])
@pytest.mark.parametrize("noise", [0.0, 1.0, 6.0])
def test_the_short_search_finds_the_very_same_answer(missing, noise):
    seen = _board_seen_from_the_side(missing, noise, seed=len(missing))
    H, err = solve_from_detected_wires(*seen)
    H_all, err_all = _try_everything(*seen)
    assert (H.tobytes(), err) == (H_all.tobytes(), err_all)


def test_sixteen_wires_do_not_keep_a_small_board_busy(monkeypatch):
    """Trying all 96,900 cases took a desktop more than ten seconds, for one camera."""
    fits, real = [], cv2.findHomography
    monkeypatch.setattr(cv2, "findHomography", lambda *a, **k: fits.append(1) or real(*a, **k))
    H, err = solve_from_detected_wires(*_board_seen_from_the_side((3, 9, 10, 17), 1.0))
    assert H is not None and err < 2.0
    assert len(fits) < 5000
