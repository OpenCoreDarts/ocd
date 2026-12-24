"""board_coords — pure-Python board geometry for party games.

Pins constants against calibration.board_model so the vendored leaf cannot drift
from the authoritative board model. Tests may import calibration; board_coords
itself must not.
"""
from __future__ import annotations

import ast
import math
from pathlib import Path

import calibration.board_model as bm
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
