"""JDC Challenge: the Junior Darts Corporation's 3-part performance test, one session.

  Part 1  Shanghai on 10-15  — 3 darts/number, S/D/T = 1/2/3 x number, +100 for a true Shanghai
  Part 2  Doubles round-the-clock — 1 dart at each of D1..D20 then Bull, +50 per double (Bull +100)
  Part 3  Shanghai on 15-20  — same as part 1

Total score (higher better) maps to a colour tier. The score is directly comparable across players.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import GameEvent, MetricKind, scoreboard, started_round, Throw

_MULT = {"single": 1, "double": 2, "triple": 3}


class JDC:
    """JDC Challenge: 3-part test (Shanghai 10-15, doubles round-the-clock, Shanghai 15-20);
    total score maps to a colour tier (higher better)."""

    name = "jdc"
    metric_kind: ClassVar[MetricKind] = "higher_better"
    _PART_NAMES = ("shanghai_low", "doubles", "shanghai_high")

    def __init__(self):
        # (kind, targets, darts_per_target)
        self.phases = [
            ("shanghai", list(range(10, 16)), 3),
            ("doubles", list(range(1, 21)) + ["Bull"], 1),
            ("shanghai", list(range(15, 21)), 3),
        ]
        self.phase_idx = 0
        self.target_idx = 0
        self.dart_in_target = 0
        self.score = 0
        self.darts = 0
        self._rings: set = set()
        self._over = False
        self._visit_target = self.current_target  # highlight holds here in the 3-dart phases
        self._visit_round = 1                     # visit round holds until the pull
        self._held_plan_from = None               # shanghai visit just closed: hold slots until pull

    @classmethod
    def init(cls, config: dict) -> "JDC":
        return cls()

    def _advance(self, evs: list):
        self.target_idx += 1
        self.dart_in_target = 0
        self._rings = set()
        if self.target_idx >= len(self.phases[self.phase_idx][1]):
            self.phase_idx += 1
            self.target_idx = 0
            if self.phase_idx >= len(self.phases):
                self._over = True
                evs.append(GameEvent("game_over", {"score": self.score, "metric": self.metric,
                                                   "tier": self.tier}))
                return
            evs.append(GameEvent("phase_change", {"phase": self.phase_idx + 1}))
        evs.append(GameEvent("target_change", {"target": self.current_target}))

    def throw_context(self) -> dict:
        """PRE-apply stats context: which of the three JDC parts this dart belongs to."""
        if self.is_over:
            return {"part": None, "target": None, "tier": self.tier}
        return {"part": self._PART_NAMES[self.phase_idx], "target": self.current_target,
                "target_ring": self.target_ring, "tier": self.tier,
                "dart_in_target": self.dart_in_target}

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        if self._held_plan_from is not None:
            self.catch_up_display()           # a dart without a pull still starts the next visit
        self.darts += 1
        self.dart_in_target += 1
        kind, targets, dpt = self.phases[self.phase_idx]
        tgt = targets[self.target_idx]
        gained = 0
        if kind == "shanghai":
            if t.sector == tgt and t.ring in _MULT:
                gained = tgt * _MULT[t.ring]
                self._rings.add(t.ring)
        else:                                           # doubles round-the-clock
            if tgt == "Bull":
                gained = 100 if t.ring == "bull" else 0
            elif t.ring == "double" and t.sector == tgt:
                gained = 50
        self.score += gained
        evs = [GameEvent("score_update", {"dart": t.score, "dart_points": gained,
                                          "hit": gained > 0,
                                          "score": self.score, "target": self.current_target})]
        if self.dart_in_target >= dpt:
            if kind == "shanghai" and {"single", "double", "triple"} <= self._rings:
                self.score += 100                       # true Shanghai bonus
                evs.append(GameEvent("round_complete", {"shanghai": True, "score": self.score}))
            held_from = (self.phase_idx, self.target_idx, 0) if dpt > 1 else None
            self._advance(evs)
            if held_from is not None:
                self._held_plan_from = held_from
        return evs

    def plan(self, darts_left: int) -> list:
        """What the next darts are thrown at, one label per dart still to throw — the UI's empty
        dart slots. The Shanghai parts stay on one number for three darts; the doubles part moves
        on after EVERY dart, hit or miss, so a visit there is three different doubles (D1 D2 D3).
        The board's default plan repeats the current target, which is wrong for that part. Reads
        the position only: nothing here changes the game."""
        if self.is_over:
            return []
        out: list = []
        if self._held_plan_from is not None:
            pi, ti, dit = self._held_plan_from
        else:
            pi, ti, dit = self.phase_idx, self.target_idx, self.dart_in_target
        while len(out) < darts_left and pi < len(self.phases):
            kind, targets, dpt = self.phases[pi]
            tgt = targets[ti]
            out.append("BULL" if tgt == "Bull" else ("D%s" % tgt if kind == "doubles" else "%s" % tgt))
            dit += 1
            if dit >= dpt:
                dit, ti = 0, ti + 1
                if ti >= len(targets):
                    pi, ti = pi + 1, 0
        return out

    def new_visit(self) -> None:
        """The pull. Only catches the DISPLAY up (no game-state change): the highlight moves on the
        pull, not the last dart of a 3-dart target."""
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_target = self.current_target
        self._visit_round = self.live_round
        self._held_plan_from = None

    @property
    def live_round(self) -> int:
        n = self.darts
        if self.is_over:
            return started_round(n)
        if n > 0 and n % 3 == 0:
            return n // 3 + 1
        return started_round(n)

    @property
    def round(self) -> int:
        if self.is_over:
            return self.live_round
        return self._visit_round

    @property
    def current_target(self):
        if self.is_over:
            return None
        return self.phases[self.phase_idx][1][self.target_idx]

    @property
    def display_target(self):
        """Highlight held until the pull ONLY in the multi-dart-per-target phases. jdc's doubles
        phase throws ONE dart per double, so there the target genuinely changes every dart and the
        highlight should follow it live — hold there would freeze it on the first double."""
        if self.is_over:
            return None
        dpt = self.phases[self.phase_idx][2]          # darts-per-target for this phase
        return self._visit_target if dpt > 1 else self.current_target

    @property
    def target_ring(self):
        if self.is_over:
            return None
        return "double" if self.phases[self.phase_idx][0] == "doubles" else "segment"

    @property
    def is_over(self) -> bool:
        return self._over

    @property
    def metric(self) -> float:
        return float(self.score)

    @property
    def tier(self) -> str:
        for cut, name in [(700, "Red"), (550, "Blue"), (400, "Green"),
                          (250, "Orange"), (150, "Yellow"), (0, "White")]:
            if self.score >= cut:
                return name
        return "White"

    def scoreboard(self) -> dict:
        st = self.state()
        return scoreboard(st.get("score"), "score",
                          st.get("phase") and "phase %s" % st.get("phase"),
                          st.get("tier") and "tier %s" % st.get("tier"))

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.score,
            "target": self.current_target,
            "round": self.round,
            "phase": min(self.phase_idx + 1, 3),
            "phases": 3,
            "darts": self.darts,
            "tier": self.tier,
            "is_over": self.is_over,
        }
