"""board_coords — pure-Python board geometry for party games.

Pins constants against calibration.board_model so the vendored leaf cannot drift
from the authoritative board model. Tests may import calibration; board_coords
itself must not.
"""
from __future__ import annotations

import ast
import math
from pathlib import Path

import calibration.board_geometry as bg
import calibration.board_model as bm
import pytest
from trainer.games.base import Throw
from trainer.games import board_coords as bc


_CONST_NAMES = (
    "INNER_BULL_MM",
    "OUTER_BULL_MM",
    "TRIPLE_INNER_MM",
    "TRIPLE_OUTER_MM",
    "DOUBLE_INNER_MM",
    "DOUBLE_OUTER_MM",
    "SECTOR_ORDER",
)


def test_constants_match_board_model():
    for name in _CONST_NAMES:
        ours, theirs = getattr(bc, name), getattr(bm, name)
        # board_model keeps SECTOR_ORDER as a list; we use a tuple — same content.
        if name == "SECTOR_ORDER":
            assert list(ours) == list(theirs), name
        else:
            assert ours == theirs, name


def test_board_coords_is_pure_python_leaf():
    """No numpy / cv2 / calibration imports — vendored standalone into dataset."""
    src = Path(bc.__file__).read_text()
    tree = ast.parse(src)
    forbidden = {"numpy", "np", "cv2", "calibration"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                assert root not in forbidden, f"import {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.module is None:
                continue
            root = node.module.split(".", 1)[0]
            assert root not in forbidden, f"from {node.module}"


def test_is_inner_single_true_inside_triple_wire():
    # Just inside the inner triple wire (r = 99.0).
    t = Throw("S20", 20, "single", x=0.0, y=98.0)
    assert bc.is_inner_single(t) is True


def test_is_inner_single_false_on_outer_single():
    # Outer single sits between triple outer (107) and double inner (162).
    t = Throw("S20", 20, "single", x=0.0, y=134.5)
    assert bc.is_inner_single(t) is False


def test_is_inner_single_false_without_coords():
    t = Throw("S20", 20, "single")  # x/y None — synthetic / manual
    assert bc.is_inner_single(t) is False


def test_is_inner_single_false_for_non_single_rings():
    for ring, score in (("triple", "T20"), ("double", "D20"), ("bull", "BULL"),
                        ("25", "25"), ("miss", "MISS")):
        t = Throw(score, 20 if ring not in ("bull", "25", "miss") else None,
                  ring, x=0.0, y=50.0)
        assert bc.is_inner_single(t) is False, ring


def test_is_inner_single_boundary_at_triple_inner():
    t = Throw("S20", 20, "single", x=0.0, y=bc.TRIPLE_INNER_MM)
    assert bc.is_inner_single(t) is True
    just_out = Throw("S20", 20, "single", x=0.0, y=bc.TRIPLE_INNER_MM + 0.01)
    assert bc.is_inner_single(just_out) is False


def test_bed_center_bull():
    assert bc.bed_center_mm("BULL") == (0.0, 0.0)


def test_bed_center_radii():
    # Sector 20 sits at +90° → (0, r). cos(π/2) is ~1e-16, so tolerate float noise.
    for label, r in (("D20", 166.0), ("T20", 103.0), ("S20", 134.5)):
        x, y = bc.bed_center_mm(label)
        assert abs(x - 0.0) < 1e-9
        assert abs(y - r) < 1e-9


def test_bed_center_sector_angles():
    # Sector 6 is index 5 → angle = 90 - 5*18 = 0° → (r, 0).
    x, y = bc.bed_center_mm("T6")
    assert abs(x - 103.0) < 1e-9
    assert abs(y - 0.0) < 1e-9

    # Sector 3 is index 10 → angle = 90 - 180 = -90° → (0, -r).
    x, y = bc.bed_center_mm("D3")
    assert abs(x - 0.0) < 1e-9
    assert abs(y - (-166.0)) < 1e-9


def test_bed_center_matches_angle_formula():
    for n in bc.SECTOR_ORDER:
        idx = list(bc.SECTOR_ORDER).index(n)
        ang = math.radians(90.0 - idx * 18.0)
        for prefix, r in (("D", 166.0), ("T", 103.0), ("S", 134.5)):
            x, y = bc.bed_center_mm(f"{prefix}{n}")
            assert abs(x - r * math.cos(ang)) < 1e-9
            assert abs(y - r * math.sin(ang)) < 1e-9


_RING_RADII = (
    bm.INNER_BULL_MM,
    bm.OUTER_BULL_MM,
    bm.TRIPLE_INNER_MM,
    bm.TRIPLE_OUTER_MM,
    bm.DOUBLE_INNER_MM,
    bm.DOUBLE_OUTER_MM,
)


def _xy(radius: float, angle_deg: float) -> tuple[float, float]:
    ang = math.radians(angle_deg)
    return (radius * math.cos(ang), radius * math.sin(ang))


def _score_grid() -> list[tuple[float, float]]:
    """Origin, ring radii ±0.01, sector centres, wire angles ±0.001°, ±180°, outside."""
    pts: list[tuple[float, float]] = [(0.0, 0.0)]
    radii: list[float] = []
    for r in _RING_RADII:
        radii.extend((r - 0.01, r, r + 0.01))
    radii.extend((3.0, 11.0, 50.0, 103.0, 134.5, 166.0, 180.0, 200.0))
    for i in range(20):
        centre = 90.0 - i * 18.0
        for r in radii:
            pts.append(_xy(r, centre))
            pts.append(_xy(r, centre + 180.0))
        wire = 81.0 - i * 18.0
        for delta in (-0.001, 0.0, 0.001):
            for r in radii:
                pts.append(_xy(r, wire + delta))
                pts.append(_xy(r, wire + delta + 180.0))
    pts.extend(((0.0, 200.0), (200.0, 0.0), (-180.0, 40.0), (0.0, -190.0)))
    return pts


def test_sector_at_matches_board_model_on_the_grid():
    for x, y in _score_grid():
        assert bc.sector_at(x, y) == bm.sector_at(x, y), (x, y)


def test_score_at_matches_board_model_on_the_grid():
    for x, y in _score_grid():
        assert bc.score_at(x, y) == bm.score_at(x, y), (x, y)


def test_score_parts_at_matches_board_geometry_on_the_grid():
    for x, y in _score_grid():
        assert bc.score_parts_at(x, y) == bg.score_parts(x, y), (x, y)


def test_aim_mm_bull_and_outer_bull_are_the_origin():
    assert bc.aim_mm("BULL") == (0.0, 0.0)
    assert bc.aim_mm("25") == (0.0, 0.0)


def test_bed_center_mm_still_rejects_outer_bull():
    with pytest.raises(ValueError):
        bc.bed_center_mm("25")


def test_aim_mm_delegates_scoring_beds_to_bed_center():
    for label in ("T20", "D16", "S9", "S1"):
        assert bc.aim_mm(label) == bc.bed_center_mm(label)


def test_min_wire_dist_near_zero_on_ring_and_radial_wires():
    # Triple-inner ring on the 20 centre line.
    assert bc.min_wire_dist_mm(0.0, bm.TRIPLE_INNER_MM) == pytest.approx(0.0, abs=1e-9)
    # Radial wire between 20 and 1, outside the outer bull.
    x, y = _xy(103.0, 81.0)
    assert bc.min_wire_dist_mm(x, y) == pytest.approx(0.0, abs=1e-9)


def test_min_wire_dist_clear_of_wires_at_t20_centre():
    x, y = bc.bed_center_mm("T20")
    assert abs(x - 0.0) < 1e-9 and abs(y - 103.0) < 1e-9
    assert bc.min_wire_dist_mm(x, y) > 0.5


def test_min_wire_dist_ignores_radial_wires_inside_outer_bull():
    # On the 20/1 wire but inside the outer bull: only ring distance counts.
    x, y = _xy(10.0, 81.0)
    nearest_ring = min(abs(10.0 - r) for r in _RING_RADII)
    assert bc.min_wire_dist_mm(x, y) == pytest.approx(nearest_ring, abs=1e-9)
    assert bc.min_wire_dist_mm(x, y) > 0.5


def test_a_miss_beside_the_board_is_as_far_as_the_nearest_wire_end():
    """The sector wires end at the outer double ring: past it, a miss in line with one is not on it."""
    for off in (5.0, 30.0, 55.0):
        r = bm.DOUBLE_OUTER_MM + off
        a = math.radians(81.0)
        assert bc.min_wire_dist_mm(r * math.cos(a), r * math.sin(a)) == pytest.approx(off, abs=1e-6)
