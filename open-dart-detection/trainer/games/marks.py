"""Cricket-style marks: how many marks a dart puts on a target, and when a target is closed.

The one source for Cricket, Tic-Tac-Toe and any later marks game (Scram). A single is one mark, a
double two, a treble three; the outer bull is one mark on "Bull" and the bull's-eye two.
"""
from __future__ import annotations

from collections.abc import Collection
from typing import Literal

from trainer.games.base import Throw

MARKS_TO_CLOSE = 3      # marks that close a Cricket number / claim a Tic-Tac-Toe square

RING_MARKS: dict[str, int] = {"single": 1, "double": 2, "triple": 3}

MarksTarget = int | Literal["Bull"]


def marks_from_throw(t: Throw, targets: Collection[object]) -> tuple[MarksTarget | None, int, int]:
    """(target, marks, points) this dart puts on one of `targets`, or (None, 0, 0).

    `targets` holds board numbers and, where the game plays it, "Bull". `points` is what the
    marks are worth on a target already closed (the number times the marks; 25 / 50 on the bull).
    """
    if t.ring == "miss" or t.score == "MISS":
        return None, 0, 0
    if t.ring == "bull":
        return ("Bull", 2, 50) if "Bull" in targets else (None, 0, 0)
    if t.ring == "25":
        return ("Bull", 1, 25) if "Bull" in targets else (None, 0, 0)
    nums = {x for x in targets if isinstance(x, int)}
    sector = t.sector
    if sector is not None and sector in nums and t.ring in RING_MARKS:
        m = RING_MARKS[t.ring]
        return sector, m, sector * m
    return None, 0, 0
