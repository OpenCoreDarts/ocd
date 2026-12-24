#!/usr/bin/env python3
"""Play a Count-Up game programmatically — pure Python, no hardware, no model, no network.

This is the game engine (`trainer.games`) in isolation: the same code the trainer server
drives, but exercised directly. It shows the core data flow without cameras:

    board-mm contact (x, y)  ->  calibration.board_geometry.score_parts  ->  trainer.games.Throw
                                                                       ->  game.apply_throw -> events

A *visit* is 3 darts; Count-Up runs for N rounds and sums the points (highest total wins).
We feed a handful of taps through the scorer and into the game, printing the events and state
after each dart — exactly what the server would forward to the UI.

Run from open-dart-detection/:

    python3 examples/play_game.py
    # or:  PYTHONPATH=. python3 -m examples.play_game
"""
from __future__ import annotations

import os
import sys

# Make the example standalone: put open-dart-detection/ (the parent of examples/) on sys.path so the
# `trainer` / `labeling` / `calibration` packages import without setting PYTHONPATH by hand.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from calibration.board_geometry import score_parts          # noqa: E402  (after sys.path tweak)
from trainer.games.base import Throw                      # noqa: E402
from trainer.games.registry import make_game, modes       # noqa: E402


# Two rounds = 6 darts. A few illustrative board-mm taps (x right, y up, origin = bull centre).
# Mixing a treble, the bull, a single and an outright miss so the running total is interesting.
TAPS = [
    (0, 103),     # T20  (top, triple ring)
    (0, 0),       # BULL (50)
    (103, 0),     # T6   (right side, triple ring)
    (0, -103),    # T3   (bottom, triple ring)
    (40, -30),    # S15  (a single)
    (200, 200),   # MISS (outside the double ring)
]


def main() -> None:
    print("available game modes:", ", ".join(sorted(modes())))
    print()

    game = make_game("count_up", {"rounds": 2})
    print("started count_up over 2 rounds (6 darts)\n")

    for i, (x, y) in enumerate(TAPS, start=1):
        # Score the board-mm contact exactly the way the server does, then hand the game a Throw.
        score, sector, ring = score_parts(x, y)
        events = game.apply_throw(Throw(score, sector, ring, x=float(x), y=float(y)))

        print(f"dart {i}: tap ({x:>4},{y:>4}) -> {score:<5} (sector {sector:>2}, {ring})")
        for ev in events:
            print(f"         event: {ev.type:<14} {ev.payload}")

    print("\nfinal state:", game.state())
    print("game over:", game.is_over, "| leaderboard metric:", game.metric)


if __name__ == "__main__":
    main()
