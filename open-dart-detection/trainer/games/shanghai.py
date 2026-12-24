"""Shanghai: round R targets number R; single/double/triple of R score 1/2/3 x R.
Hitting single+double+triple of the number in one round = 'Shanghai' = INSTANT WIN, from behind or
not. Otherwise the highest total after the last round wins. 7 rounds by default.

TWO BOARDS, because a Shanghai win and a full-distance total are not comparable: an instant win
truncates the game, so its points can never beat a played-out one (best 231 vs 252). Points rank
the full-distance games (`shanghai`); a Shanghai ranks by DARTS on its own board (`shanghai_hit`,
best = 3). Same split as x01's darts-to-finish vs Highest Finish. Posting lives in pipeline.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, scoreboard, target_label, Throw

_MULT = {"single": 1, "double": 2, "triple": 3}


class Shanghai:
    """Round R targets number R (S/D/T score 1/2/3 x R); S+D+T in one round = instant win.
    Otherwise: total points over the rounds (higher better)."""

    name = "shanghai"
    metric_kind: ClassVar[MetricKind] = "higher_better"
    target_ring = "segment"          # S/D/T of the number all score -> highlight the whole segment
    sudden_win = True                # a `won` game_over ends the MATCH now — no visit equalizing

    def __init__(self, rounds: int = 7):
        self.rounds = rounds
        self.round_idx = 0          # 0-based; target number = round_idx + 1
        self.dart_in_round = 0
        self.score = 0
        self.darts_thrown = 0
        self._rings_this_round: set[str] = set()
        self._won = False
        self._over = False
        self._visit_target = self.current_target  # highlight holds here until the pull
        self._visit_round = 1                     # round label holds until the pull

    @classmethod
    def init(cls, config: dict) -> "Shanghai":
        return cls(rounds=int(config.get("rounds", 7)))

    @property
    def _target_number(self) -> int:
        return self.round_idx + 1

    def throw_context(self) -> dict:
        """PRE-apply stats context: the round's number and which rings are still missing for a
        true Shanghai."""
        return {"target": self.current_target,
                "needed": sorted({"single", "double", "triple"} - self._rings_this_round),
                "dart_in_round": self.dart_in_round}

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        if self.dart_in_round == 0 and self._visit_round != self.live_round:
            self.catch_up_display()
        self.darts_thrown += 1
        self.dart_in_round += 1
        gained = 0
        if t.sector == self._target_number and t.ring in _MULT:
            gained = self._target_number * _MULT[t.ring]
            self.score += gained
            self._rings_this_round.add(t.ring)
        evs = [GameEvent("score_update", {"dart": t.score, "dart_points": gained,
                                          "hit": gained > 0,
                                          "score": self.score, "target": self.current_target})]
        # Shanghai = single+double+triple of the number in one round -> INSTANT WIN. Standard rule
        # (darts.org, DartCounter): "it doesn't matter if they're behind on points". `won` is the
        # same marker x01 puts on a checkout, and it is what makes MultiPlayer end the match here
        # instead of letting the opponent play on and out-accumulate a truncated total.
        if {"single", "double", "triple"} <= self._rings_this_round:
            self._won = True
            self._over = True
            evs.append(GameEvent("game_over", {"score": self.score, "metric": self.metric,
                                               "shanghai": True, "won": True,
                                               "round": self._target_number,
                                               "darts": self.darts_thrown}))
            return evs
        if self.dart_in_round >= DARTS_PER_VISIT:
            evs.append(GameEvent("round_complete", {"round": self._target_number, "score": self.score}))
            self.round_idx += 1
            self.dart_in_round = 0
            self._rings_this_round = set()
            if self.round_idx >= self.rounds:
                self._over = True
                # `shanghai` now reads "hit one this game", not "won by one".
                evs.append(GameEvent("game_over", {"score": self.score, "metric": self.metric,
                                                   "shanghai": self._won}))
            else:
                evs.append(GameEvent("target_change", {"target": self.current_target}))
        return evs

    def plan(self, darts_left: int) -> list:
        """All remaining darts of the visit sit on the held number."""
        if self.is_over or darts_left <= 0:
            return []
        lab = target_label(self.display_target)
        return [lab] * darts_left if lab else []

    def new_visit(self) -> None:
        """The pull. Shanghai advances the round on the 3rd dart, so this only catches the DISPLAY
        up — it changes no game state (added purely so the highlight moves on the pull, not the 3rd
        dart; see AroundTheWorld/Bermuda)."""
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_target = self.current_target
        self._visit_round = self.live_round

    @property
    def current_target(self):
        return self._target_number if not self.is_over else None

    @property
    def display_target(self):
        """The number to highlight — held until the pull, so it does not jump on the 3rd dart.
        None once over, matching current_target (else the last number stays lit)."""
        return None if self.is_over else self._visit_target

    @property
    def live_round(self) -> int:
        return min(self._target_number, self.rounds)

    @property
    def round(self) -> int:
        """Held until the pull. An instant Shanghai stays on the round it finished."""
        return min(self._visit_round, self.rounds)

    @property
    def is_over(self) -> bool:
        return self._over

    @property
    def won(self) -> bool:
        """Ended on a Shanghai (S+D+T of the number in one round): posts the shanghai_hit board."""
        return self._won

    @property
    def metric(self) -> float:
        return float(self.score)

    def scoreboard(self) -> dict:
        st = self.state()
        return scoreboard(st.get("score"), "score", "at %s" % target_label(self.display_target),
                          "round %s/%s" % (st.get("round"), st.get("rounds")))

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.score,
            "round": self.round,
            "rounds": self.rounds,
            "target": self.current_target,
            "darts_thrown": self.darts_thrown,
            "shanghai": self._won,
            "is_over": self.is_over,
        }
