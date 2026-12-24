#!/usr/bin/env python3
"""Score board-mm contact points — the deterministic dartboard geometry, in isolation.

`calibration.board_geometry.score_parts(x_mm, y_mm)` is the single source of scoring truth shared
by the server, the click-to-label UI, and the games. It is pure geometry (no I/O), so it's the
easiest piece of the system to reason about and test.

Coordinate convention (see calibration/board_model.py):
  * units are millimetres on the physical board,
  * x points right, y points up,
  * the origin (0, 0) is the bull centre,
  * sector 20 is at +90 deg (straight up), wedges run clockwise.

It returns (score, sector, ring):
  * score : "T20" | "D19" | "S5" | "BULL" | "25" | "MISS"
  * sector: dartboard number 1..20 (the angular wedge)
  * ring  : "triple" | "double" | "single" | "bull" | "25" | "miss"

Run from open-dart-detection/:

    python3 examples/score_a_tap.py
"""
from __future__ import annotations

import os
import sys

# Standalone: put open-dart-detection/ on sys.path so `calibration` imports directly.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from calibration.board_geometry import score_parts          # noqa: E402  (after sys.path tweak)


# (x_mm, y_mm, what-we-expect) — a tour of every ring.
TAPS = [
    (0, 0, "BULL"),       # dead centre
    (0, 12, "25"),        # outer bull
    (0, 103, "T20"),      # top, triple ring
    (103, 0, "T6"),       # right side, triple ring (sector 6 sits at angle 0)
    (0, 166, "D20"),      # top, double ring (the checkout band)
    (0, -103, "T3"),      # bottom, triple ring
    (40, -30, "S15"),     # a single
    (200, 200, "MISS"),   # outside the double ring -> off the board
]


def main() -> None:
    print(f"{'tap (mm)':>14}   {'score':<6} {'sector':>6}  ring")
    print("-" * 40)
    for x, y, expected in TAPS:
        score, sector, ring = score_parts(x, y)
        flag = "" if score == expected else f"  (expected {expected}!)"
        print(f"{f'({x},{y})':>14}   {score:<6} {sector:>6}  {ring}{flag}")

    # A couple of load-bearing sanity checks the docstring promises.
    assert score_parts(0, 0)[0] == "BULL"
    assert score_parts(0, 103)[0] == "T20"
    print("\nok: (0,0)->BULL and (0,103)->T20")


if __name__ == "__main__":
    main()
