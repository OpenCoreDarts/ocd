"""Around the Clock + Around the World.

**Around the Clock** — race 1→20 (→Bull). Advance only when you hit the current number.
  * variant ``any``: any S/D/T of the segment advances
  * variant ``doubles``: only the double advances (inner bull to finish)
  Metric: darts used (lower better).

**Around the World** — scoring walk 1→20 (→Bull). Three darts per number, **always** advance
after the visit (hit or miss). Each dart on target: single=1, double=2, triple=3
(outer bull=1, inner=2). Metric: total points (higher better).

"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import (DARTS_PER_VISIT, GameEvent, MetricKind, scoreboard,
                                started_round, target_label, Throw)

_SCORING_RINGS = {"single", "double", "triple"}


class AroundTheClock:
    """Hit 1→20 (optionally Bull) in order; advance on hit only. Score = darts used (lower better).

    Pressure (`pressure=True`, solo only): a full three-dart visit that
    hits nothing steps back one number (never below the first). A visit pulled after one or two
    darts is not a full visit and costs nothing. `step_backs` counts the steps actually taken.
    Rules change, so a pressure run never posts to the leaderboard (trainer/pipeline/score.py)."""

    name = "around_the_clock"
    metric_kind: ClassVar[MetricKind] = "lower_better"

    def __init__(self, bull_finish: bool = True, variant: str = "any", pressure: bool = False):
        self.pressure = bool(pressure)
        self.step_backs = 0
        self.dart_in_visit = 0                    # this visit's darts and hits (pressure reads them)
        self.hits_in_visit = 0
        v = str(variant or "any").lower().replace("-", "")
        if v in ("double", "doubles", "d"):
            v = "doubles"
        elif v in ("triple", "triples", "t"):
            v = "triples"
        else:
            v = "any"
        self.variant = v                          # "any" | "doubles" | "triples"
        self.targets = list(range(1, 21)) + (["Bull"] if bull_finish else [])
        self.idx = 0
        self.darts_thrown = 0
        self.darts_at_target = 0
        self._visit_round = 1                     # visit round holds until the pull

    @classmethod
    def init(cls, config: dict) -> "AroundTheClock":
        return cls(bull_finish=bool(config.get("bull_finish", True)),
                   variant=str(config.get("variant", "any")),
                   pressure=bool(config.get("pressure", False)))

    @property
    def target_ring(self):
        return {"doubles": "double", "triples": "triple"}.get(self.variant, "segment")

    def _is_hit(self, t: Throw) -> bool:
        target = self.current_target
        if target == "Bull":
            # doubles finish on the double bull (50); any accepts outer 25 too
            return t.ring in ("bull", "25") if self.variant == "any" else t.ring == "bull"
        if t.sector != target:
            return False
        if self.variant == "doubles":
            return t.ring == "double"
        if self.variant == "triples":
            return t.ring == "triple"
        return t.ring in _SCORING_RINGS

    def throw_context(self) -> dict:
        return {"target": self.current_target, "target_ring": self.target_ring,
                "darts_at_target": self.darts_at_target, "variant": self.variant}

    def plan(self, darts_left: int) -> list:
        """Optimistic progression: each dart hits, so slots show 1, 2, 3 — not S1,S1,S1."""
        ring = {"doubles": "double", "triples": "triple"}.get(self.variant)
        return [target_label(t, ring)
                for t in self.targets[self.idx:self.idx + max(0, darts_left)]]

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        if self.dart_in_visit == 0 and self._visit_round != self.live_round:
            self.catch_up_display()
        self.darts_thrown += 1
        self.darts_at_target += 1
        self.dart_in_visit += 1
        hit = self._is_hit(t)
        self.hits_in_visit += hit
        evs = [GameEvent("score_update", {"dart": t.score, "hit": hit,
                                          "target": self.current_target,
                                          "darts_thrown": self.darts_thrown})]
        if hit:
            self.idx += 1
            self.darts_at_target = 0
            if self.is_over:
                evs.append(GameEvent("game_over", {"darts": self.darts_thrown,
                                                    "metric": self.metric}))
            else:
                evs.append(GameEvent("target_change", {"target": self.current_target}))
        if self.dart_in_visit >= DARTS_PER_VISIT:
            blank = self.hits_in_visit == 0
            self.dart_in_visit = self.hits_in_visit = 0
            if self.pressure and blank and self.idx > 0 and not self.is_over:
                self.idx -= 1
                self.step_backs += 1
                self.darts_at_target = 0
                evs.append(GameEvent("step_back", {"target": self.current_target,
                                                   "step_backs": self.step_backs}))
                evs.append(GameEvent("target_change", {"target": self.current_target}))
        return evs

    def new_visit(self) -> None:
        """The pull: the next dart opens a new visit. A short visit (1–2 darts) is never a blank
        visit, so it costs nothing under pressure."""
        self.dart_in_visit = self.hits_in_visit = 0
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_round = self.live_round

    @property
    def live_round(self) -> int:
        n = self.darts_thrown
        if self.is_over:
            return started_round(n)
        if n > 0 and n % DARTS_PER_VISIT == 0:
            return n // DARTS_PER_VISIT + 1
        return started_round(n)

    @property
    def round(self) -> int:
        if self.is_over:
            return self.live_round
        return self._visit_round

    @property
    def current_target(self):
        return self.targets[self.idx] if self.idx < len(self.targets) else None

    @property
    def is_over(self) -> bool:
        return self.idx >= len(self.targets)

    @property
    def metric(self) -> float:
        return float(self.darts_thrown)

    def scoreboard(self) -> dict:
        st = self.state()
        ring = {"doubles": "doubles", "triples": "triples"}.get(self.variant, "any ring")
        return scoreboard(st.get("darts_thrown"), "darts (fewer = better)",
                          "cleared %s/%s" % (st.get("cleared"), st.get("total_targets")),
                          ring,
                          info=(("pressure · %d back" % self.step_backs if self.step_backs else "pressure")
                                if self.pressure else None))

    def state(self) -> dict:
        return {
            "game": self.name,
            "variant": self.variant,
            "target": self.current_target,
            "round": self.round,
            "darts_thrown": self.darts_thrown,
            "cleared": self.idx,
            "total_targets": len(self.targets),
            "is_over": self.is_over,
            **({"pressure": True, "step_backs": self.step_backs} if self.pressure else {}),
        }


class AroundTheWorld:
    """Scoring walk 1→20 (→Bull): 3 darts per number, always advance; S=1 D=2 T=3."""

    name = "around_the_world"
    metric_kind: ClassVar[MetricKind] = "higher_better"
    target_ring = "segment"

    def __init__(self, bull_finish: bool = True):
        self.targets = list(range(1, 21)) + (["Bull"] if bull_finish else [])
        self.idx = 0
        self.dart_in_target = 0
        self.score = 0
        self.darts_thrown = 0
        # The number the CURRENT visit is on, held until the darts are pulled. `idx` advances on the
        # 3rd dart (so scoring/game-over are right the instant the visit fills), but the highlight
        # must not: the highlight stays on this visit's number until the darts are pulled. So the
        # DISPLAY reads this, which only moves on the pull (new_visit).
        self._visit_target = self.current_target
        self._visit_round = 1                     # round label holds until the pull

    @classmethod
    def init(cls, config: dict) -> "AroundTheWorld":
        return cls(bull_finish=bool(config.get("bull_finish", True)))

    def _dart_points(self, t: Throw) -> int:
        """Points for this dart on the CURRENT number — 0 if off target."""
        target = self.current_target
        if target is None:
            return 0
        if target == "Bull":
            if t.ring == "bull":
                return 2
            if t.ring == "25":
                return 1
            return 0
        if t.sector != int(target) or t.ring not in _SCORING_RINGS:
            return 0
        return {"single": 1, "double": 2, "triple": 3}[t.ring]

    def throw_context(self) -> dict:
        return {"target": self.current_target, "target_ring": self.target_ring,
                "dart_in_target": self.dart_in_target, "score": self.score}

    def plan(self, darts_left: int) -> list:
        """All remaining darts of the visit sit on the same number."""
        if self.is_over or darts_left <= 0:
            return []
        lab = target_label(self.display_target)
        return [lab] * darts_left

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        if self.dart_in_target == 0 and self._visit_target != self.current_target:
            self.catch_up_display()
        self.darts_thrown += 1
        self.dart_in_target += 1
        pts = self._dart_points(t)
        self.score += pts
        evs = [GameEvent("score_update", {
            "dart": t.score, "hit": pts > 0, "dart_points": pts,
            "score": self.score, "target": self.current_target,
        })]
        if self.dart_in_target >= DARTS_PER_VISIT:
            evs.extend(self._end_target())
        return evs

    def _end_target(self) -> list[GameEvent]:
        """Always advance after the visit — hit or miss."""
        self.idx += 1
        self.dart_in_target = 0
        if self.is_over:
            return [GameEvent("game_over", {"score": self.score, "metric": self.metric})]
        return [GameEvent("target_change", {"target": self.current_target})]

    def new_visit(self) -> None:
        """Early pull ends the number and advances (same spirit as a finished 3-dart visit)."""
        if not self.is_over and self.dart_in_target > 0:
            self._end_target()
        # The pull starts a fresh visit on whatever number is now current — this is the ONE moment
        # the displayed target moves. Runs whether or not we just advanced (a full 3-dart visit
        # already advanced on its 3rd dart; this catches up the display).
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_target = self.current_target
        self._visit_round = self.live_round

    @property
    def current_target(self):
        return self.targets[self.idx] if self.idx < len(self.targets) else None

    @property
    def live_round(self) -> int:
        return min(self.idx + 1, len(self.targets))

    @property
    def round(self) -> int:
        return min(self._visit_round, len(self.targets))

    @property
    def display_target(self):
        """What the board should HIGHLIGHT: the number this visit is on, which moves only on the
        pull — not the internal `current_target`, which advances on the 3rd dart.

        None once the game is over, exactly like `current_target` — otherwise the last number stays
        lit on the board behind the recap."""
        return None if self.is_over else self._visit_target

    @property
    def is_over(self) -> bool:
        return self.idx >= len(self.targets)

    @property
    def metric(self) -> float:
        return float(self.score)

    def scoreboard(self) -> dict:
        st = self.state()
        # Number only (v15): the board highlight is the target, the status bar
        # is the round. Words in this box get truncated ("remaini…").
        return scoreboard(st.get("score"))

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.score,
            "target": self.current_target,
            "round": self.round,
            "rounds": len(self.targets),
            "dart_in_target": self.dart_in_target,
            "darts_thrown": self.darts_thrown,
            "is_over": self.is_over,
        }
