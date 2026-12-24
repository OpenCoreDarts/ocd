"""Bob's 27: doubles trainer. Start 27, walk D1->D20->Bull, 3 darts per target.

Per target N: +2N for each of the 3 darts that hits double-N; if you hit NONE, -2N.
Bull target counts the double-bull (50). Bust (game over) when score goes below 0.
Final score is the result (higher better).

Leaderboard: ranks by how FAR you got, then by points — a run that busts at
D15 beats every run that busted earlier, whatever its score; a played-out run (F) beats every bust.
The board row carries `board_metric` = reached * REACH_SCALE + score on its own board
(`bobs_27_reach`); the game's `metric` stays plain points so stats and recaps are unchanged.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, scoreboard, target_label, Throw

REACH_SCALE = 10000   # > the best possible score (27 + 3*420 + 150 = 1437): progress always outranks points
FINISHED = 22         # every target played out; a bust reaches the target it happened on (D1=1 … Bull=21)


def split_board_metric(m: float) -> tuple[int, int]:
    """(reached, score) back out of a board_metric. A bust's score is negative (>= -50), so round
    to the NEAREST multiple rather than flooring."""
    reached = int((float(m) + REACH_SCALE // 2) // REACH_SCALE)
    return reached, int(round(float(m) - reached * REACH_SCALE))


DEFAULT_PRESSURE_TARGET = 100   # the score to beat with no finished Bob's 27 on this board yet


class Bobs27:
    """Doubles trainer: start 27, walk D1->D20->Bull (+2N per hit, -2N if a target is missed);
    bust below 0. Final score is the metric (higher better).

    Pressure (`pressure=True`, solo only): the rules do not change; the
    run has a score to beat, `pressure_target` — the player's best played-out Bob's 27 on this board,
    resolved once at /game/new and kept in the config so a resume plays to the same number.
    `pressure_met` once the game is over. Same rules, so the run still posts to the leaderboard."""

    name = "bobs_27"
    board_key = "bobs_27_reach"      # ranked by reach-then-points: never mixes with the points-only rows
    metric_kind: ClassVar[MetricKind] = "higher_better"
    target_ring = "double"           # doubles trainer -> highlight the double ring of the target

    def __init__(self, pressure: bool = False, pressure_target: int | None = None):
        self.pressure = bool(pressure)
        self.pressure_target = (int(pressure_target) if pressure_target is not None
                                else DEFAULT_PRESSURE_TARGET) if self.pressure else None
        self.targets = list(range(1, 21)) + ["Bull"]
        self.idx = 0
        self.score = 27
        self.dart_in_target = 0
        self.hits_this_target = 0
        self.darts_thrown = 0
        self._busted = False
        self._visit_target = self.current_target  # highlight holds here until the pull
        self._visit_round = 1                     # round label holds until the pull

    @classmethod
    def init(cls, config: dict) -> "Bobs27":
        tgt = config.get("pressure_target")
        return cls(pressure=bool(config.get("pressure", False)),
                   pressure_target=int(tgt) if tgt is not None else None)

    @property
    def pressure_met(self) -> bool:
        return bool(self.pressure and self.is_over and not self._busted
                    and self.pressure_target is not None and self.score >= self.pressure_target)

    def _target_value(self) -> int:
        target = self.current_target
        return 50 if target == "Bull" else 2 * int(target)

    def _is_hit(self, t: Throw) -> bool:
        target = self.current_target
        if target == "Bull":
            return t.ring == "bull"          # double bull (50); outer 25 does not count
        return t.ring == "double" and t.sector == int(target)

    def throw_context(self) -> dict:
        """PRE-apply stats context: which double, and the score at risk."""
        return {"target": self.current_target, "target_ring": "double",
                "running_score": self.score, "dart_in_target": self.dart_in_target}

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        if self.dart_in_target == 0 and self._visit_target != self.current_target:
            self.catch_up_display()
        self.darts_thrown += 1
        self.dart_in_target += 1
        if self._is_hit(t):
            self.hits_this_target += 1
        evs = [GameEvent("score_update", {"dart": t.score, "hit": self._is_hit(t),
                                          "target": self.current_target, "score": self.score})]
        if self.dart_in_target >= DARTS_PER_VISIT:
            val = self._target_value()
            delta = self.hits_this_target * val if self.hits_this_target else -val
            self.score += delta
            evs.append(GameEvent("round_complete", {"target": self.current_target,
                                                    "hits": self.hits_this_target,
                                                    "delta": delta, "score": self.score}))
            if self.score < 0:
                self._busted = True
                evs.append(GameEvent("bust", {"score": self.score}))
                evs.append(GameEvent("game_over", {"score": self.score, "metric": self.metric,
                                                   "busted": True}))
                return evs
            self.idx += 1
            self.dart_in_target = 0
            self.hits_this_target = 0
            if self.is_over:
                evs.append(GameEvent("game_over", {"score": self.score, "metric": self.metric,
                                                   "busted": False}))
            else:
                evs.append(GameEvent("target_change", {"target": self.current_target}))
        return evs

    def new_visit(self) -> None:
        """The pull. Bob's 27 advances the target on the 3rd dart, so this only catches the DISPLAY
        up (no game-state change) — the highlight moves on the pull, not the 3rd dart."""
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_target = self.current_target
        self._visit_round = self.live_round

    @property
    def current_target(self):
        return self.targets[self.idx] if self.idx < len(self.targets) else None

    @property
    def display_target(self):
        """The double to highlight — held until the pull, so it does not jump on the 3rd dart."""
        return None if self.is_over else self._visit_target

    @property
    def live_round(self) -> int:
        return min(self.idx + 1, len(self.targets))

    @property
    def round(self) -> int:
        return min(self._visit_round, len(self.targets))

    @property
    def is_over(self) -> bool:
        return self._busted or self.idx >= len(self.targets)

    @property
    def metric(self) -> float:
        return float(self.score)

    @property
    def reached(self) -> int:
        """How far the run got: the target it busted on (Bull = 21), FINISHED once played out."""
        return FINISHED if (self.is_over and not self._busted) else self.idx + 1

    @property
    def board_metric(self) -> float:
        """What the leaderboard sorts on: reach first, points as the tie-breaker."""
        return float(self.reached * REACH_SCALE + self.score)

    def scoreboard(self) -> dict:
        """Starts at 27 and moves +/-2N per target — the number that IS the game."""
        st = self.state()
        # a bust names where it happened: that, not the score, is what ranks the run
        return scoreboard(st.get("score"), "score",
                          "BUST at %s" % target_label(self.current_target, "double") if st.get("busted")
                          else "at %s" % target_label(self.display_target, "double"),
                          info=("target %d" % self.pressure_target) if self.pressure_target is not None else None)

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.score,
            "target": self.current_target,
            "round": self.round,
            "rounds": len(self.targets),
            "dart_in_target": self.dart_in_target,
            "darts_thrown": self.darts_thrown,
            "busted": self._busted,
            "is_over": self.is_over,
            "reached": self.reached,
            **({"pressure": True, "pressure_target": self.pressure_target,
                "pressure_met": self.pressure_met} if self.pressure else {}),
        }
