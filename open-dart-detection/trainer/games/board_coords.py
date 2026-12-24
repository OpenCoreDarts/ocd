"""Pure-Python dartboard geometry for party games.

Mirrors `calibration.board_model` radii / sector order so Golf (inner vs outer
single) and Closest to the Pin (bed centres) can reason in board-mm without
importing numpy, cv2, or calibration.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trainer.games.base import Throw

# Keep in lockstep with calibration.board_model — pinned by test_board_coords.
INNER_BULL_MM = 6.35
OUTER_BULL_MM = 15.9
TRIPLE_INNER_MM = 99.0
TRIPLE_OUTER_MM = 107.0
DOUBLE_INNER_MM = 162.0
DOUBLE_OUTER_MM = 170.0
SECTOR_ORDER = (20, 1, 18, 4, 13, 6, 10, 15, 2, 17, 3, 19, 7, 16, 8, 11, 14, 9, 12, 5)

_DOUBLE_MID_MM = (DOUBLE_INNER_MM + DOUBLE_OUTER_MM) / 2  # 166.0
_TRIPLE_MID_MM = (TRIPLE_INNER_MM + TRIPLE_OUTER_MM) / 2  # 103.0
_SINGLE_MID_MM = (TRIPLE_OUTER_MM + DOUBLE_INNER_MM) / 2  # 134.5 (outer single)


def is_inner_single(t: Throw) -> bool:
    """True iff the throw is a single inside the triple wire (r ≤ TRIPLE_INNER_MM).

    Missing coordinates default to outer single (False) — synthetic / manual
    throws without x/y must not invent an inner hit.
    """
    if t.ring != "single" or t.x is None or t.y is None:
        return False
    return math.hypot(float(t.x), float(t.y)) <= TRIPLE_INNER_MM


def bed_center_mm(label: str) -> tuple[float, float]:
    """Board-mm centre of a scoring bed labelled BULL / D<n> / T<n> / S<n>.

    Convention matches board_model: x right, y up, sector 20 at +90°.
    ``S<n>`` uses the outer-single mid-radius (between triple outer and double
    inner) — the pin targets Golf / Pin Sniper care about.
    """
    if label == "BULL":
        return (0.0, 0.0)
    if len(label) < 2 or label[0] not in "DTS":
        raise ValueError(f"unknown bed label: {label!r}")
    try:
        sector = int(label[1:])
    except ValueError as e:
        raise ValueError(f"unknown bed label: {label!r}") from e
    try:
        idx = SECTOR_ORDER.index(sector)
    except ValueError as e:
        raise ValueError(f"unknown bed label: {label!r}") from e
    radius = {"D": _DOUBLE_MID_MM, "T": _TRIPLE_MID_MM, "S": _SINGLE_MID_MM}[label[0]]
    ang = math.radians(90.0 - idx * 18.0)
    return (radius * math.cos(ang), radius * math.sin(ang))
