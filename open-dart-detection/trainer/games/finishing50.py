# trainer/games/finishing50.py
"""Finishing 50: a checkout ladder. You start on 50 and get 3 darts to take it
out on a double. Check it and the
next number is +10; fail and it is -1. The game ends when the number becomes a bogey (169, 168,
166, 165, 163, 162, 159), climbs above 170, drops below 2, or the 25 rounds run out. Score = the
number you are carrying at the end (higher better).

Parameters are FIXED (50 / 25 rounds / +10 / -1): one board, directly comparable. At these
parameters the "below 2" stop can never fire (floor 25); it stays because it is part of the
game's definition. A perfect run never meets a bogey (50 -> 170 in tens, then 170 out = 180);
checking 149 / 152 / 153 / 155 / 156 / 158 ends the game on a bogey — by design, and still a
good score. A version that lets you pick the +N would need its own board key per N
because each step would need its own board, so it is deliberately not a setting.

It is Checkout 121 with a different ladder — everything about an attempt (3 darts, double out,
bust, the route in the slots, the stats context) is inherited from `Checkout`.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import GameEvent, MetricKind, scoreboard
from trainer.games.checkout import Checkout

BOGEYS = frozenset({169, 168, 166, 165, 163, 162, 159})   # no 3-dart double-out exists
START, ROUNDS, STEP_UP, STEP_DOWN = 50, 25, 10, 1
CEILING, FLOOR = 170, 2


class Finishing50(Checkout):
    name = "finishing50"
    metric_kind: ClassVar[MetricKind] = "higher_better"
    board_key = "finishing50"        # explicit: the Checkout 121 board must never see these rows

    def __init__(self):
        super().__init__(start=START, rounds=ROUNDS)
        self.reason: str | None = None
        # settled_from / settled_left (the attempt just ended, held until the pull) live in
        # Checkout now — the whole family counts down as 501 does.

    @classmethod
    def init(cls, config: dict) -> "Finishing50":
        return cls()                                     # fixed parameters — see module doc

    # --- the ladder ---------------------------------------------------------------------------
    def _settle(self, made: bool) -> None:
        """Close the attempt: move the number, count the round, decide whether the game is over.
        Shared by the 3-dart / bust / finish path (_advance) and a mid-attempt pull (new_visit)."""
        if made:
            self.checkouts += 1
            self.highest = max(self.highest, self.current)
            self.current += STEP_UP
        else:
            self.current -= STEP_DOWN
        self.round_idx += 1
        self.dart_in_visit = 0
        self.remaining = self.current
        if self.current in BOGEYS:
            self.reason = "bogey"
        elif self.current > CEILING:
            self.reason = "over_170"
        elif self.current < FLOOR:
            self.reason = "under_2"
        elif self.round_idx >= self.rounds:
            self.reason = "rounds"

    def _advance(self, evs: list, made: bool):
        self._settle(made)
        if self.is_over:
            evs.append(GameEvent("game_over", {"score": self.current, "metric": self.metric,
                                               "checkouts": self.checkouts,
                                               "highest": self.highest, "reason": self.reason}))
        else:
            evs.append(GameEvent("target_change", {"target": self.current}))

    def new_visit(self) -> None:
        """Pulling mid-attempt gives the attempt up: that is a miss (-1). Idempotent — a finish,
        a bust or the 3rd dart already settled the attempt and reset dart_in_visit."""
        self.settled_from = None
        self.settled_left = None
        self.settled_made = False
        if self.dart_in_visit > 0 and not self.is_over:
            self._settle(False)
        self._release_display()

    # --- the score ----------------------------------------------------------------------------
    @property
    def is_over(self) -> bool:
        return self.reason is not None

    @property
    def metric(self) -> float:
        return float(self.current)

    def scoreboard(self) -> dict:
        """Big number = the countdown, as in 501 (Checkout._big_number). The
        line under it is the game's score — the ladder number: "out 50" while it is attempted,
        "next 60" until the pull. At game over the number carried is the score itself."""
        info = self._attempt_line() or (None if self.is_over else "out %d" % self.current)
        # Until the pull the live remainder stays, even when the finishing dart ended the game.
        held = self.settled_from is not None
        value = self._big_number() if held or not self.is_over else self.current
        sb = scoreboard(value,
                        "%d checkout%s" % (self.checkouts, "" if self.checkouts == 1 else "s"),
                        "round %d/%d" % (self.round, self.rounds), info=info,
                        tone=self._remainder_tone() if held or not self.is_over else None)
        if self.no_out():
            sb["empty_note"] = "no out"
        return sb

    @property
    def live_round(self) -> int:
        if self.is_over:
            # Early stop (bogey / 170 / under 2) stays on the round that ended the game.
            return min(max(1, self.round_idx), self.rounds)
        return min(self.round_idx + 1, self.rounds)

    @property
    def round(self) -> int:
        """Round the UI paints — held until the pull."""
        return min(self._visit_round, self.rounds)

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.current,                 # the ladder number — the score
            "checkouts": self.checkouts,
            "checkout": self.current,
            "remaining": self.remaining,
            "target": self.current_target,
            "round": self.round,
            "rounds": self.rounds,
            "highest": self.highest,
            "darts": self.darts,
            "reason": self.reason,
            "is_over": self.is_over,
        }
