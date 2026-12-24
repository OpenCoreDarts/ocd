"""Single source of dartboard geometry for the trainer, the labeling tool and the tablet UI
(moved here from labeling).

Re-exports the constants/scoring from calibration.board_model so the server
(scoring) and the client SVG (rendering + tap->score) use IDENTICAL geometry —
no ad-hoc normalized ratios (which would drift at ring boundaries).
"""
from __future__ import annotations

from typing import Literal

from calibration.board_model import (
    INNER_BULL_MM, OUTER_BULL_MM, TRIPLE_INNER_MM, TRIPLE_OUTER_MM,
    DOUBLE_INNER_MM, DOUBLE_OUTER_MM, SECTOR_ORDER, score_at, sector_at,
)

# The ring names games.base.Ring accepts (calibration stays free of any trainer import, so the
# Literal is spelled here too; a ring outside it would be a ring no game can score).
Ring = Literal["triple", "double", "single", "bull", "25", "miss"]
_PREFIX_RING: dict[str, Ring] = {"T": "triple", "D": "double", "S": "single"}


def geometry_dict() -> dict:
    """Board geometry served at GET /board-geometry and used by the client."""
    return {
        "inner_bull_mm": INNER_BULL_MM,
        "outer_bull_mm": OUTER_BULL_MM,
        "triple_inner_mm": TRIPLE_INNER_MM,
        "triple_outer_mm": TRIPLE_OUTER_MM,
        "double_inner_mm": DOUBLE_INNER_MM,
        "double_outer_mm": DOUBLE_OUTER_MM,
        "sector_order": list(SECTOR_ORDER),
    }


def score_parts(x_mm: float, y_mm: float) -> tuple[str, int, Ring]:
    """(score, sector, ring) for a board-mm contact point.

    ring in {bull, 25, single, triple, double, miss}.

    `sector` is the ANGULAR wedge for every dart, the bull and misses included — the contract
    games.base.Throw documents and every stored throw row carries (a bounce, which has no resting
    point, is the only None, and it never comes through here). For "which bed is this, where the
    bull has no wedge", use calibration.board_model.bed_identity, whose sector is None in the bull.
    """
    score = score_at(x_mm, y_mm)
    sector = sector_at(x_mm, y_mm)
    ring: Ring
    if score == "BULL":
        ring = "bull"
    elif score == "25":
        ring = "25"
    elif score == "MISS":
        ring = "miss"
    else:  # "T20" / "D19" / "S5"
        ring = _PREFIX_RING[score[0]]
    return score, sector, ring
