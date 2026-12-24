import numpy as np

import cv2

from calibration.board_model import score_at
from calibration.intrinsics import estimated_ov9732
from calibration.board_space_solver import backproject_line_to_board, intersect_board_lines, solve_contact


def test_backproject_line_maps_board_line_back_to_itself():
    # A: board-mm -> pixel (a non-trivial affine homography).
    # H = inverse maps pixel -> board-mm (the convention solve_from_detected_wires uses).
    A = np.array([[2.0, 0.1, 640.0],
                  [0.05, 1.9, 360.0],
                  [0.0, 0.0, 1.0]])
    H = np.linalg.inv(A)

    b0 = np.array([-50.0, 30.0])      # two points on a known board-mm line
    b1 = np.array([80.0, 30.0])

    def to_px(p):
        q = A @ np.array([p[0], p[1], 1.0])
        return q[:2] / q[2]

    px0, px1 = to_px(b0), to_px(b1)
    line_pt = px0
    line_dir = (px1 - px0) / np.linalg.norm(px1 - px0)

    p0, p1 = backproject_line_to_board(H, line_pt, line_dir)

    d_orig = (b1 - b0) / np.linalg.norm(b1 - b0)
    d_rec = (p1 - p0) / np.linalg.norm(p1 - p0)
    # recovered direction is parallel to the original board line
    assert abs(abs(float(d_rec @ d_orig)) - 1.0) < 1e-9
    # recovered point lies on the original board line (perp distance ~ 0)
    n = np.array([-d_orig[1], d_orig[0]])
    assert abs(float(n @ (p0 - b0))) < 1e-6


def test_intersect_two_board_lines():
    l1 = (np.array([-10.0, 5.0]), np.array([10.0, 5.0]))   # board line y = 5
    l2 = (np.array([3.0, -10.0]), np.array([3.0, 10.0]))   # board line x = 3
    res = intersect_board_lines([l1, l2], min_angle_deg=10.0)
    assert res is not None
    contact, spread, n_pairs = res
    assert np.allclose(contact, [3.0, 5.0], atol=1e-9)
    assert n_pairs == 1
    assert spread == 0.0          # single pair -> no spread


def test_fewer_than_two_lines_returns_none():
    l1 = (np.array([-10.0, 5.0]), np.array([10.0, 5.0]))
    assert intersect_board_lines([l1], min_angle_deg=10.0) is None


def test_near_parallel_lines_rejected():
    l1 = (np.array([-10.0, 0.0]), np.array([10.0, 0.0]))                 # along +x
    slope = 20.0 * np.tan(np.radians(3.0))
    l2 = (np.array([-10.0, 1.0]), np.array([10.0, 1.0 + slope]))         # ~3 deg from +x
    assert intersect_board_lines([l1, l2], min_angle_deg=10.0) is None


# Synthetic rig (mirrors calibration/tests/test_line_triangulate.py poses).
_RIG = [
    (np.array([np.radians(15.0), 0.0, 0.0]), np.array([0.0, 0.0, 400.0])),
    (np.array([np.radians(10.0), np.radians(-5.0), 0.0]), np.array([80.0, -50.0, 420.0])),
    (np.array([np.radians(14.0), np.radians(4.0), 0.0]), np.array([-40.0, 20.0, 390.0])),
]


def _board_homography(rvec, tvec, K):
    """pixel -> board-mm homography for the z=0 board plane."""
    R, _ = cv2.Rodrigues(np.asarray(rvec, dtype=np.float64))
    t = np.asarray(tvec, dtype=np.float64).reshape(3, 1)
    G = K @ np.hstack([R[:, 0:1], R[:, 1:2], t])    # board-mm -> pixel
    return np.linalg.inv(G)


def _pixel_line(contact, axis_dir, rvec, tvec, K, dist):
    p3d = np.array([contact + 30.0 * axis_dir, contact + 120.0 * axis_dir])
    px, _ = cv2.projectPoints(p3d, np.asarray(rvec, dtype=np.float64),
                              np.asarray(tvec, dtype=np.float64), K, dist)
    px = px.reshape(2, 2)
    d = px[1] - px[0]
    return px[0], d / np.linalg.norm(d)


def _views(contact, axis_dir, cams=(0, 1, 2)):
    K, dist = estimated_ov9732()
    views = []
    for i in range(3):
        if i not in cams:
            views.append(None)
            continue
        rvec, tvec = _RIG[i]
        H = _board_homography(rvec, tvec, K)
        pt, dirv = _pixel_line(contact, axis_dir, rvec, tvec, K, dist)
        views.append({
            "H": H,
            "line": {"point": pt.tolist(), "dir": dirv.tolist(), "confidence": 1.0},
            "tip": None,
        })
    return views


def test_recovers_d19_contact_to_sub_mm():
    contact = np.array([-50.0, -158.0, 0.0])            # outer board, lower-left (D19 region)
    axis = np.array([0.25, 0.15, -1.0])
    axis /= np.linalg.norm(axis)
    res = solve_contact(_views(contact, axis), min_angle_deg=5.0)
    assert res is not None and res["method"] == "lines"
    err = float(np.linalg.norm(np.array(res["contact"]) - contact[:2]))
    assert err < 1.0, f"contact error {err:.3f} mm"
    assert res["n_pairs"] >= 1                          # the ~0.86 deg pair is dropped
    assert res["spread_mm"] < 0.1                       # noise-free -> ~0
    assert score_at(res["contact"][0], res["contact"][1]) == "D19"


def test_gate_fail_no_tips_returns_none():
    # two near-parallel (~3 deg) board-space lines, no tips -> gate fails -> None.
    eye = np.eye(3)                                      # H = identity: pixel == board-mm
    slope = 20.0 * np.tan(np.radians(3.0))
    v0 = {"H": eye, "line": {"point": [-10.0, 0.0], "dir": [20.0, 0.0], "confidence": 1.0}, "tip": None}
    v1 = {"H": eye, "line": {"point": [-10.0, 1.0], "dir": [20.0, slope], "confidence": 1.0}, "tip": None}
    assert solve_contact([v0, v1, None], min_angle_deg=10.0) is None


def test_gate_fail_falls_back_to_tip():
    eye = np.eye(3)
    slope = 20.0 * np.tan(np.radians(3.0))
    v0 = {"H": eye, "line": {"point": [-10.0, 0.0], "dir": [20.0, 0.0], "confidence": 1.0}, "tip": [12.0, 34.0]}
    v1 = {"H": eye, "line": {"point": [-10.0, 1.0], "dir": [20.0, slope], "confidence": 1.0}, "tip": [14.0, 36.0]}
    res = solve_contact([v0, v1, None], min_angle_deg=10.0)
    assert res is not None and res["method"] == "tip"
    assert np.allclose(res["contact"], [13.0, 35.0])    # mean of the two tips (H = identity)


def test_two_views_score_t20():
    contact = np.array([0.0, 103.0, 0.0])               # T20 centreline
    axis = np.array([-0.1, 0.3, -1.0])
    axis /= np.linalg.norm(axis)
    res = solve_contact(_views(contact, axis, cams=(0, 1)), min_angle_deg=5.0)
    assert res is not None
    assert score_at(res["contact"][0], res["contact"][1]) == "T20"


def test_single_view_uses_tip_fallback():
    K, dist = estimated_ov9732()
    contact = np.array([0.0, 103.0, 0.0])
    rvec, tvec = _RIG[0]
    H = _board_homography(rvec, tvec, K)
    px, _ = cv2.projectPoints(contact.reshape(1, 3), np.asarray(rvec, dtype=np.float64),
                              np.asarray(tvec, dtype=np.float64), K, dist)
    tip = px.reshape(2)
    views = [{"H": H, "line": None, "tip": tip.tolist()}, None, None]
    res = solve_contact(views)
    assert res is not None and res["method"] == "tip"
    assert float(np.linalg.norm(np.array(res["contact"]) - contact[:2])) < 1.0


def test_no_usable_views_returns_none():
    assert solve_contact([None, None, None]) is None
