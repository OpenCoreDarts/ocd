"""Bed taxonomy: finer than the scoring ring — singles split inner/outer, misses keep their sector.
Score is a lossy projection (D1 and S2 both score 2; inner- and outer-single-20 are the SAME score,
sector and ring); bed identity is the honest unit of 'was the model right'. Views only — games never
branch on bed."""
from calibration.board_model import bed_at, bed_identity


def test_radial_bands_at_and_past_each_boundary():
    # sector 20 is straight up (+y); walk one ray outward. Boundaries are INCLUSIVE inward (<=),
    # matching score_at.
    assert bed_at(0, 3.0) == "bull"
    assert bed_at(0, 6.35) == "bull"
    assert bed_at(0, 10.0) == "25"
    assert bed_at(0, 15.9) == "25"
    assert bed_at(0, 50.0) == "single_inner"
    assert bed_at(0, 99.0) == "single_inner"
    assert bed_at(0, 103.0) == "triple"
    assert bed_at(0, 107.0) == "triple"
    assert bed_at(0, 130.0) == "single_outer"
    assert bed_at(0, 162.0) == "single_outer"
    assert bed_at(0, 166.0) == "double"
    assert bed_at(0, 170.0) == "double"
    assert bed_at(0, 171.0) == "miss"


def test_inner_and_outer_single_20_are_different_beds():
    assert bed_identity(0, 50.0) == ("single_inner", 20)
    assert bed_identity(0, 130.0) == ("single_outer", 20)


def test_miss_keeps_its_sector():
    # straight DOWN is sector 3 -> a wild low throw is miss-3, not just MISS
    assert bed_identity(0, -180.0) == ("miss", 3)


def test_bull_and_25_have_no_sector():
    assert bed_identity(0.0, 1.0) == ("bull", None)
    assert bed_identity(0.0, 10.0) == ("25", None)


def test_d1_vs_s2_have_different_bed_identity():
    # the example: both score 2 points, only one is the dart that was thrown.
    # sector 1 is one wedge clockwise of 20 (18 deg): direction (sin18, cos18).
    import math
    dx, dy = math.sin(math.radians(18)), math.cos(math.radians(18))
    d1 = bed_identity(166 * dx, 166 * dy)          # double ring, sector 1
    # sector 2's wedge centre is at 8 wedges clockwise of 20
    ang = math.radians(90 - 8 * 18)
    s2 = bed_identity(130 * math.cos(ang), 130 * math.sin(ang))
    assert d1 == ("double", 1)
    assert s2 == ("single_outer", 2)
    assert d1 != s2
