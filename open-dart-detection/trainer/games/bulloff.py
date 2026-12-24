"""The bull-off — one dart each at the bull, best dart throws first.

Pure, like every other game: it consumes Throws, so a bull-off dart goes through the SAME
detect -> hold -> review -> commit path as a scoring dart and manual correction works on
it identically (the requirement).

Two modes, mirroring autodarts: `bulloff_nearest` compares distance to centre;
`bulloff_official` compares PDC zones (inner > outer > outside) and re-throws a tie —
which also gives "our measurement cannot separate these" a legitimate, in-rules outcome.

`bulloff_closest` is the ONLINE rule (the hub runs it, a local game
does not offer it): the better zone wins, and inside one zone the dart closer to the centre —
unless the two are within the tie window of each other (`tie_mm`, default CLOSEST_TIE_MM),
which our measurement cannot call: each distance is measured by that player's OWN board, and
two boards' served points differ by a few millimetres (radial offsets of +0.8 to +3.3 mm are on
record). The hub passes its own window (match_service.BULL_TIE_MM), so tuning it is a hub
deploy, not a trainer release.
 A tie re-throws UNTIL SOMEBODY WINS THE BULL — there is no round cap and no random
fallback (matching autodarts and WDF). The original spec capped it
at 5 rounds and then flipped a coin, reasoning by analogy to the dispute timeout and the
pull-confirmation ceiling. That analogy is wrong: those wait on the SYSTEM, which can
stall, while a bull-off waits on PEOPLE, who eventually hit a bull. So the guard defended
against nothing and fired in ordinary play — two players missing the bull five rounds
running is a normal evening, and one such evening was exactly that: ten
darts, no bull, match handed to a coin flip that nobody was told about.
"""
from __future__ import annotations

from typing import ClassVar

import math

from trainer.games.base import GameEvent, MetricKind, scoreboard, target_label
from trainer.games.opening import OpeningPhase

# Two darts of one zone closer together than this are not told apart (bulloff_closest).
# 6 mm: the first cut used 3 mm, picked without checking it against
# how far two boards' measurements disagree.
CLOSEST_TIE_MM = 6.0

_ZONE_NAME = {2: "the inner bull", 1: "the outer bull", 0: "outside the bull"}


def _zone(t) -> int:
    """2 = inner bull, 1 = outer bull, 0 = anywhere else. From the RING label, which is
    what the detector reports natively — not from a radius comparison."""
    return {"bull": 2, "25": 1}.get(t.ring, 0)


def _dist(t):
    if t.x is None or t.y is None:
        return None
    return math.hypot(float(t.x), float(t.y))


def rank_round(darts: dict, mode: str, tie_mm: float) -> tuple[list, "str | None"]:
    """One bull-off round for any number of seats: the seats still in, in
    the order given, and — when more than one is left — why, in the player's words. One seat left
    is the winner. Best zone first; within it, `bulloff_nearest` keeps the exact minimum distance,
    `bulloff_closest` every seat within `tie_mm` of the MINIMUM (not transitive: 10/15/20 mm at
    6 mm keeps 10 and 15), `bulloff_official` the whole zone. Pure: the hub's bull-off uses it too."""
    seats = list(darts)
    if mode == "bulloff_nearest":
        inf = float("inf")
        dist = {i: (_dist(darts[i]) if _dist(darts[i]) is not None else inf) for i in seats}
        best = min(dist.values())
        left = [i for i in seats if dist[i] == best]
        return left, (None if len(left) == 1 else "the darts are exactly the same distance from the bull")
    top = max(_zone(darts[i]) for i in seats)
    left = [i for i in seats if _zone(darts[i]) == top]
    if len(left) == 1:
        return left, None
    if mode == "bulloff_closest":
        dist = {i: _dist(darts[i]) for i in left}
        if any(d is None for d in dist.values()):
            return left, "a dart has no measured position"
        best = min(dist.values())
        left = [i for i in left if dist[i] - best < tie_mm]
        if len(left) == 1:
            return left, None
        return left, "the darts are too close to call (%s mm)" % " / ".join(str(round(dist[i])) for i in left)
    return left, "%d darts are %s" % (len(left), _ZONE_NAME[top])


class BullOff(OpeningPhase):
    name = "bulloff"
    metric_kind: ClassVar[MetricKind] = "lower_better"     # unused: a bull-off publishes nothing
    target_ring = None

    def __init__(self, players, mode="bulloff_official", first=0, tie_mm=None):
        super().__init__(players)
        self.mode = mode
        self.tie_mm = CLOSEST_TIE_MM if tie_mm is None else max(0.0, float(tie_mm))
        n = max(len(self.players), 1)
        self.first = int(first) % n
        # The seats still in, in throwing order: all of them from `first` on; after an
        # undecided round of 3+, only the tied ones, seat order kept. Two players keep the PDC
        # reversal below and never read this for their order.
        self.in_play = [(self.first + k) % n for k in range(n)]
        self.winner_idx = None
        self.reason = None
        # A re-throw says why. Without it round 2 just appears and the phase
        # reads as the board losing track of whose turn it is.

    @classmethod
    def init(cls, config: dict) -> "BullOff":
        return cls(players=config.get("players") or ["Player 1", "Player 2"],
                   mode=config.get("mode", "bulloff_official"),
                   first=int(config.get("first", 0) or 0),
                   tie_mm=config.get("tie_mm"))

    # --- who is at the oche -------------------------------------------------------------
    @property
    def _order(self):
        if len(self.players) == 2:
            return [self.first, 1 - self.first]
        return self.in_play

    @property
    def is_over(self):
        return self.winner_idx is not None

    @property
    def current_target(self):
        # pipeline._commit reads this unguarded (pre-apply target for stats/context).
        return "Bull"

    @property
    def metric(self) -> float:
        return 0.0                       # a starter phase scores nothing and posts no board

    def scoreboard(self) -> dict:
        # "BULL" paints as 50 — the same score field the UI fell back to before this existed.
        return scoreboard(target_label(self.current_target), "bull-off")

    def handover_patch(self) -> dict:
        return {"leg_starter": int(self.winner_idx or 0)}

    def handover_meta(self) -> dict:
        return {
            "starter_reason": self.reason,
            "starter_by": None if self.winner_idx is None else self.players[self.winner_idx],
            "elog_type": "bulloff_result",
        }

    def on_dart(self, seat, t):
        return []

    def resolve_round(self, round_darts):
        if len(self.players) == 2:
            return self._resolve_two(round_darts)
        return self._resolve_n(round_darts)

    def _resolve_n(self, round_darts):
        """Three or more seats: rank_round; the tied seats throw again, in seat order."""
        left, why = rank_round({i: round_darts[i] for i in self.in_play}, self.mode, self.tie_mm)
        if len(left) == 1:
            self._set_winner(left[0], "thrown")
            return [], None
        reason = "%s — %s throw again" % (why, " and ".join(self.players[i] for i in left))
        return left, reason

    def _resolve_two(self, round_darts):
        a, b = round_darts[0], round_darts[1]
        why = None
        if self.mode == "bulloff_nearest":
            da, db = _dist(a), _dist(b)
            better = None if da == db else (0 if da < db else 1)
            why = "both darts are exactly the same distance from the bull"
        elif self.mode == "bulloff_closest":
            better, why = self._closest(a, b, self.tie_mm)
        else:
            za, zb = _zone(a), _zone(b)
            better = None if za == zb else (0 if za > zb else 1)
            why = "both darts are %s" % _ZONE_NAME[_zone(a)]
        if better is not None:
            self._set_winner(better, "thrown")
            return [], None
        self.first = 1 - self.first            # PDC: the order reverses on a re-throw
        # The reversal is the PDC rule, and it is also why the same player throws twice
        # in a row across a round boundary. Say so, or it reads as a bug.
        reason = "%s — throw again, %s first" % (why, self.players[self.first])
        return list(self.in_play), reason

    @staticmethod
    def _closest(a, b, tie_mm=CLOSEST_TIE_MM):
        """(winner index or None, why it is undecided). Zone first: a zone is a fact on the
        board, a millimetre across its wire is not."""
        za, zb = _zone(a), _zone(b)
        if za != zb:
            return (0 if za > zb else 1), None
        da, db = _dist(a), _dist(b)
        if da is None or db is None:
            return None, "one dart has no measured position"
        if abs(da - db) < tie_mm:
            return None, "the darts are too close to call (%d mm and %d mm)" % (round(da), round(db))
        return (0 if da < db else 1), None

    def _set_winner(self, idx, reason) -> None:
        self.winner_idx, self.reason = idx, reason

    def completion_events(self) -> list:
        idx, reason = self.winner_idx, self.reason
        if idx is None:
            return []
        return [GameEvent("game_over", {"winner_idx": idx, "reason": reason,
                                        "winner": self.players[idx],
                                        "rounds": self.rounds})]

    # --- engine surface -----------------------------------------------------------------
    def throw_context(self) -> dict:
        return {"bulloff": True, "round": self.rounds, "mode": self.mode}

    def state(self) -> dict:
        s = self.state_envelope()
        s.update({
            "mode": self.mode,
            "winner_idx": self.winner_idx,
            "winner": None if self.winner_idx is None else self.players[self.winner_idx],
            "reason": self.reason,
        })
        if len(self.players) <= 2:
            # 2p keeps today's exact shape (no in_play) — hub + fixtures pin it.
            del s["in_play"]
        return s
