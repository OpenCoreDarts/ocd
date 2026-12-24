"""Named board landmarks + scoring through H (calibration/landmarks.py)."""
import math

import numpy as np

from calibration.board_model import DOUBLE_OUTER_MM, SECTOR_ORDER
from calibration.homography import BOUNDARY_DEG
from calibration.landmarks import (
    anchors_from_blueprint,
    cross_cam_agreement,
    named_landmarks,
    score_points_through_H,
)


def _identity_H():
    """pixel (x,y) == board mm (x,y) — only for unit tests, not physical."""
    return np.eye(3, dtype=float)


def test_named_landmarks_include_bull_and_20_1_wire():
    names = {L["name"] for L in named_landmarks()}
    assert "bull" in names
    # BOUNDARY_DEG[0] = 81° sits between sector 20 and 1
    assert "D-wire 20/1" in names
    assert "T-wire 20/1" in names
    assert "D-wire 11/14" in names or any("11" in n and "14" in n for n in names)


def test_score_perfect_identity_is_ok():
    H = _identity_H()
    bull = (0.0, 0.0)
    dbl = [
        (DOUBLE_OUTER_MM * math.cos(math.radians(d)),
         DOUBLE_OUTER_MM * math.sin(math.radians(d)))
        for d in BOUNDARY_DEG
    ]
    sc = score_points_through_H(H, bull_px=bull, double_px=dbl)
    assert sc["bull"]["err_mm"] < 0.1
    assert sc["bull"]["ok"]
    assert sc["double"]["n"] == 20
    assert sc["double"]["n_ok"] == 20
    assert sc["double"]["median_abs_r_err_mm"] < 0.1


def test_score_catches_bull_offset():
    H = _identity_H()
    sc = score_points_through_H(H, bull_px=(12.0, 0.0), double_px=[])
    assert sc["bull"]["err_mm"] == 12.0
    assert sc["bull"]["ok"] is False


def test_score_catches_radial_bias_on_double():
    """All double detections 10 mm too far out."""
    H = _identity_H()
    r = DOUBLE_OUTER_MM + 10.0
    dbl = [
        (r * math.cos(math.radians(d)), r * math.sin(math.radians(d)))
        for d in BOUNDARY_DEG
    ]
    sc = score_points_through_H(H, bull_px=(0, 0), double_px=dbl)
    assert sc["double"]["median_abs_r_err_mm"] == 10.0
    assert sc["double"]["n_ok"] == 0  # over RADIAL_OK_MM


def test_cross_cam_flags_sector_scale_disagreement():
    # cam0 bull at origin, cam2 bull 40 mm away — fail CROSS_CAM_OK_MM
    per = {
        0: score_points_through_H(_identity_H(), bull_px=(0, 0), double_px=[]),
        2: score_points_through_H(_identity_H(), bull_px=(40, 0), double_px=[]),
    }
    # force board_mm from the score (bull already set)
    cross = cross_cam_agreement(per)
    bull = next(L for L in cross["landmarks"] if L["name"] == "bull")
    assert bull["max_pair_mm"] >= 39.0
    assert bull["ok"] is False


def test_anchors_from_blueprint_serialisable():
    bp = {
        "ok": True,
        "bull": (100.5, 200.25),
        "phase_deg": 0.3,
        "n_junctions": 14,
        "junction_residual_mean": 0.4,
        "double_source": "junctions",
        "method": "blueprint_wire_x_junction_ellipse",
        "wire_angles_rad": [0.1, 0.2],
        "double_px": np.array([[1.0, 2.0], [3.0, 4.0]]),
        "triple_px": np.array([[5.0, 6.0]]),
    }
    anc = anchors_from_blueprint(bp)
    assert anc is not None
    assert anc["schema"] == 1
    assert anc["bull_px"] == [100.5, 200.25]
    assert anc["double_px"] == [[1.0, 2.0], [3.0, 4.0]]
    # JSON-round-trip
    import json
    json.dumps(anc)


def test_wire_20_1_is_first_boundary():
    """Document the naming: BOUNDARY_DEG[0] is the 20/1 wire."""
    assert SECTOR_ORDER[0] == 20 and SECTOR_ORDER[1] == 1
    L = next(x for x in named_landmarks() if x["name"] == "D-wire 20/1")
    assert abs(L["boundary_deg"] - BOUNDARY_DEG[0]) < 1e-9
    assert abs(math.hypot(L["x_mm"], L["y_mm"]) - DOUBLE_OUTER_MM) < 1e-9
