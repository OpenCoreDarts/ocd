"""Scram — one side closes numbers, the other scores on them while they are open; then swap.

2 players, or 2v2 Teams (``config.teams``: throw order A1 → B1 → A2 → B2). Targets are Cricket's
``15–20 + Bull`` (``targets: "cricket"``, the default) or ``1–20`` (``"all20"``).

Half 1: side 0 is the Blocker and throws first, side 1 the Scorer. A Blocker's hit on an open
target closes it (one hit is enough, any ring). A Scorer's hit on an open target scores its points
(the number times the marks; 25 / 50 on the bull); a closed target scores nothing. When the Blocker
closes the last open target the half ends at once: the rest of that visit counts nothing (the board
asks for the pull), and from the next visit the roles swap with every target open again. Half 2 ends the same way; the higher score wins, equal scores are a draw. In half 2 the
game is decided the moment the Scorer passes the other side's score.

Pure (no I/O): vendored into central with the rest of trainer/games.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, scoreboard, Throw
from trainer.games.marks import MarksTarget, marks_from_throw
from trainer.games.turns import SeatRotation

TARGET_SETS: dict[str, list[MarksTarget]] = {
    "cricket": [20, 19, 18, 17, 16, 15, "Bull"],
    "all20": list(range(20, 0, -1)),
}
TARGET_LABELS = {"cricket": "15–20 + Bull", "all20": "1–20"}


class Scram(SeatRotation):
    """Blocker against Scorer over two halves."""

    name = "scram"
    metric_kind: ClassVar[MetricKind] = "higher_better"   # the side's points
    target_ring = "segment"

    def __init__(self, players: list[str], targets: str = "cricket", teams=None):
        if targets not in TARGET_SETS:
            raise ValueError("scram targets must be 'cricket' or 'all20'")
        self.teams: list[list[str]] | None = None
        if teams is not None:
            from trainer.games.teams import throw_order, validate_teams
            wire = list(players) if players else throw_order(teams)
            self.teams = validate_teams(teams, wire)
            self.players = throw_order(self.teams)
        else:
            self.players = list(players or [])
            if len(self.players) != 2:
                raise ValueError("scram needs 2 players or 2v2 teams")
        self.target_set = targets
        self.targets: list[MarksTarget] = list(TARGET_SETS[targets])
        self.closed: list[MarksTarget] = []          # in the order they closed, this half
        self.half = 1
        self.scores = [0, 0]
        self.half_scores = [[0, 0], [0, 0]]          # [half-1 index][side]
        self.darts = [0] * len(self.players)
        self.cur = 0
        self._last_thrower: int | None = None
        self.dart_in_visit = 0
        self._winner: int | None = None
        self._draw = False
        self._over = False
        self._swap_pending = False                   # half 1 just ended: the visit's last darts are void
        self.last_result: str | None = None

    @classmethod
    def init(cls, config: dict) -> "Scram":
        # Missing/empty → pad to minimum (registry conformance); an explicit wrong count still
        # raises in __init__ (3 players or a 4-player free-for-all is a 400 at /game/new).
        players = list(config.get("players") or [])
        if not players and config.get("player"):
            players = [config["player"]]
        if not players and not config.get("teams"):
            players = ["Player 1", "Player 2"]
        return cls(players=players, targets=str(config.get("targets", "cricket")), teams=config.get("teams"))

    # ---- sides -----------------------------------------------------------------------------

    def _side(self, seat: int) -> int:
        return seat % 2            # 2p: the seat; 2v2: A1 B1 A2 B2 alternate sides

    def _side_label(self, si: int) -> str:
        if self.teams is not None:
            return " + ".join(self.teams[si])
        return self.players[si]

    @property
    def blocker_side(self) -> int:
        return 0 if self.half == 1 else 1

    @property
    def scorer_side(self) -> int:
        return 1 - self.blocker_side

    @property
    def open_targets(self) -> list[MarksTarget]:
        return [t for t in self.targets if t not in self.closed]

    # ---- play ------------------------------------------------------------------------------

    def _finish(self, winner: int | None) -> GameEvent:
        self._over = True
        self._winner = winner
        self._draw = winner is None
        self.dart_in_visit = 0
        return GameEvent("game_over", {
            "winner": self._side_label(winner) if winner is not None else None,
            "winner_team": winner if (self.teams is not None and winner is not None) else None,
            "draw": self._draw, "won": winner is not None,
            "scores": list(self.scores), "metric": self.metric,
        })

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self._over:
            return []
        pi = self.cur
        si = self._side(pi)
        self._last_thrower = pi
        self.darts[pi] += 1
        self.dart_in_visit += 1
        if self._swap_pending:
            # the Blocker closed the last target earlier in this visit: half 1 is over, these darts
            # belong to neither half (the side that threw them scores in half 2 — not with these)
            evs = [GameEvent("score_update", {
                "dart": t.score, "player": self.players[pi], "role": None, "void": True,
                "team": si if self.teams is not None else None, "target": None, "closed": False,
                "points": 0, "hit": False, "scores": list(self.scores),
            })]
            return self._maybe_rotate(evs)
        target, n_marks, pts = marks_from_throw(t, self.targets)
        is_open = target is not None and target not in self.closed
        role = "blocker" if si == self.blocker_side else "scorer"
        closed = scored = 0
        if is_open and n_marks > 0 and target is not None:
            if role == "blocker":
                self.closed.append(target)
                closed = 1
            else:
                self.scores[si] += pts
                self.half_scores[self.half - 1][si] += pts
                scored = pts
        evs = [GameEvent("score_update", {
            "dart": t.score, "player": self.players[pi], "role": role,
            "team": si if self.teams is not None else None,
            "target": target, "closed": bool(closed), "points": scored,
            "hit": bool(closed or scored), "scores": list(self.scores),
        })]
        if role == "scorer" and self.half == 2 and self.scores[si] > self.scores[1 - si]:
            self.last_result = "%s passes %d" % (self._side_label(si), self.scores[1 - si])
            evs.append(self._finish(si))
            return evs
        if closed and not self.open_targets:
            if self.half == 2:
                a, b = self.scores
                self.last_result = "all closed"
                evs.append(self._finish(0 if a > b else 1 if b > a else None))
                return evs
            # half 1 is over: the roles swap and every target opens again. The visit ends here (the
            # pipeline's hold.closes_visit asks for the pull); the other side throws next.
            self.half = 2
            self.closed = []
            self.last_result = "half 1 over: %d to beat" % self.scores[self.blocker_side]
            evs.append(GameEvent("half_complete", {"half": 1, "scores": list(self.scores),
                                                   "blocker": self._side_label(self.blocker_side)}))
            if self.dart_in_visit < DARTS_PER_VISIT:
                self._swap_pending = True
        return self._maybe_rotate(evs)

    def _on_visit_end(self) -> None:
        self._swap_pending = False

    # ---- what the UI and the stats read ----------------------------------------------------

    @property
    def current_target(self):
        return None

    @property
    def current_team(self):
        if self.teams is None or self._over:
            return None
        return self._side(self.cur)

    @property
    def is_over(self) -> bool:
        return self._over

    @property
    def metric(self) -> float:
        si = self._winner if self._winner is not None else self._side(self.cur)
        return float(self.scores[si])

    def player_metric(self, i: int) -> float:
        return float(self.scores[self._side(i)])

    def throw_context(self) -> dict:
        if self._over:
            return {}
        si = self._side(self.cur)
        ctx = {
            "thrower": self.players[self.cur],
            "dart_in_visit": self.dart_in_visit,
            "half": self.half,
            "role": "blocker" if si == self.blocker_side else "scorer",
            "open": len(self.open_targets),
            "score": self.scores[si],
        }
        if self.teams is not None:
            ctx["team"] = si
            ctx["teams"] = [list(t) for t in self.teams]
        return ctx

    def scoreboard(self) -> dict:
        if self._over:
            if self._draw:
                return scoreboard(self.scores[0], "draw", "%d – %d" % tuple(self.scores))
            w = self._winner or 0
            return scoreboard(self.scores[w], "points", "%s wins" % self._side_label(w))
        si = self._side(self.display_current)
        role = "blocker" if si == self.blocker_side else "scorer"
        return scoreboard(self.scores[si], role, "half %d" % self.half)

    def standings(self):
        rows = []
        for si in range(2):
            rows.append({
                "player": self._side_label(si),
                "metric": float(self.scores[si]),
                "label": str(self.scores[si]),
                **({"team": si, "players": list(self.teams[si])} if self.teams else {}),
            })
        rows.sort(key=lambda r: r["metric"], reverse=True)
        for rank, r in enumerate(rows, 1):
            r["rank"] = rank
        return rows

    def player_view(self, i: int) -> dict:
        si = self._side(i)
        return {
            "player": self.players[i],
            "team": si if self.teams is not None else None,
            "side": si,
            "role": "blocker" if si == self.blocker_side else "scorer",
            "darts": self.darts[i],
            "round": self.player_round(i),
            "score": self.scores[si],
            "scores": list(self.scores),            # both sides, own first in the recap line
            "target_label": TARGET_LABELS[self.target_set],
            "scoreboard": scoreboard(self.scores[si], "points"),
        }

    def state(self) -> dict:
        out = {
            "game": self.name,
            "multiplayer": True,
            "players": list(self.players),
            "half": self.half,
            "blocker_side": self.blocker_side,
            "scorer_side": self.scorer_side,
            "targets": list(self.targets),
            "target_set": self.target_set,
            "target_label": TARGET_LABELS[self.target_set],
            "closed": list(self.closed),
            "scores": list(self.scores),
            "half_scores": [list(h) for h in self.half_scores],
            "last_result": self.last_result,
            "current": self.cur,
            "current_player": self.current_player,
            "current_team": self.current_team,
            "display_current": self.display_current,
            "display_current_player": self.display_current_player,
            "per_player": [self.player_view(i) for i in range(len(self.players))],
            "standings": self.standings(),
            "dart_in_visit": self.dart_in_visit,
            "darts": self.darts[self.display_current],
            "round": self.round,
            "winner": (self._side_label(self._winner) if self._winner is not None else None),
            "winner_team": (self._winner if (self.teams is not None and self._winner is not None) else None),
            "draw": self._draw,
            "score": self.metric,
            "is_over": self._over,
        }
        if self.teams is not None:
            out["teams"] = [list(t) for t in self.teams]
        return out
