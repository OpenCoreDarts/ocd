"""Tic-Tac-Toe on the dartboard — 3×3 grid of numbers; S/D/T marks claim a square.

2 players, or 2v2 Teams (``config.teams``). Each cell is a board number. Single = 1 mark,
double = 2, triple = 3. First side to put 3 marks on an open cell claims it. First to
3-in-a-row wins; if every cell is claimed with no line, the game is a draw.

Default grid (top of the board, left→right, top→bottom)::

    20  1  18
     4 13   6
    10 15   2

``config.grid`` may override; ``config.randomize`` + optional ``seed`` shuffles nine
unique numbers from 1–20.
"""
from __future__ import annotations

import random
from typing import ClassVar

from trainer.games.base import GameEvent, MetricKind, scoreboard, Throw
from trainer.games.marks import MARKS_TO_CLOSE, marks_from_throw
from trainer.games.turns import SeatRotation

MARKS_TO_CLAIM = MARKS_TO_CLOSE     # three marks claim a square, as they close a Cricket number
DEFAULT_GRID = [20, 1, 18, 4, 13, 6, 10, 15, 2]


def winning_lines() -> list[tuple[int, int, int]]:
    return [
        (0, 1, 2), (3, 4, 5), (6, 7, 8),          # rows
        (0, 3, 6), (1, 4, 7), (2, 5, 8),          # cols
        (0, 4, 8), (2, 4, 6),                     # diags
    ]


def _build_grid(config: dict) -> list[int]:
    raw = config.get("grid")
    if isinstance(raw, (list, tuple)) and len(raw) == 9:
        nums = [int(x) for x in raw]
        if len(set(nums)) == 9 and all(1 <= n <= 20 for n in nums):
            return nums
        raise ValueError("tictactoe grid must be 9 unique numbers 1–20")
    if config.get("randomize"):
        rng = random.Random(config.get("seed"))
        pool = list(range(1, 21))
        rng.shuffle(pool)
        return pool[:9]
    return list(DEFAULT_GRID)


class TicTacToe(SeatRotation):
    """Dartboard Tic-Tac-Toe — claim squares with cricket-style marks."""

    name = "tictactoe"
    metric_kind: ClassVar[MetricKind] = "higher_better"   # squares claimed
    target_ring = "segment"

    def __init__(self, players: list[str], grid: list[int] | None = None, teams=None):
        self.teams = None
        if teams is not None:
            from trainer.games.teams import throw_order, validate_teams
            wire = list(players) if players else throw_order(teams)
            self.teams = validate_teams(teams, wire)
            self.players = throw_order(self.teams)
        else:
            self.players = list(players or [])
            if len(self.players) != 2:
                raise ValueError("tictactoe needs 2 players (or 2v2 teams)")
        self.grid = list(grid) if grid is not None else list(DEFAULT_GRID)
        if len(self.grid) != 9 or len(set(self.grid)) != 9:
            raise ValueError("tictactoe grid must be 9 unique numbers")
        self._n_sides = 2 if self.teams else 2
        self.marks = [[0] * 9 for _ in range(self._n_sides)]
        self.owner: list[int | None] = [None] * 9
        self.cur = 0
        self._last_thrower: int | None = None
        self.dart_in_visit = 0
        self.darts = [0] * len(self.players)
        self._side_darts = [0, 0]
        self._winner: int | None = None
        self._draw = False
        self._over = False

    @classmethod
    def init(cls, config: dict) -> "TicTacToe":
        # Missing/empty → pad to minimum (registry conformance); an explicit short
        # list still raises in __init__ so unit tests can assert the bound. Teams
        # supply their own throw order, so skip the pad when teams are present.
        players = list(config.get("players") or [])
        if not players and config.get("player"):
            players = [config["player"]]
        if not players and not config.get("teams"):
            players = ["Player 1", "Player 2"]
        return cls(players=players, grid=_build_grid(config), teams=config.get("teams"))

    def _side(self, seat: int) -> int:
        if self.teams is None:
            return seat
        return seat % 2

    def _side_label(self, si: int) -> str:
        if self.teams is not None:
            return " + ".join(self.teams[si])
        return self.players[si]

    def _cell_of(self, sector: int | None) -> int | None:
        if sector is None:
            return None
        try:
            return self.grid.index(int(sector))
        except ValueError:
            return None

    def _check_win(self) -> bool:
        if self._over:
            return True
        for a, b, c in winning_lines():
            oa, ob, oc = self.owner[a], self.owner[b], self.owner[c]
            if oa is not None and oa == ob == oc:
                self._winner = oa
                self._over = True
                return True
        if all(o is not None for o in self.owner):
            self._draw = True
            self._over = True
            return True
        return False

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self._over:
            return []
        pi = self.cur
        si = self._side(pi)
        self._last_thrower = pi
        self.darts[pi] += 1
        self._side_darts[si] += 1
        self.dart_in_visit += 1

        cell = self._cell_of(t.sector)      # reported even for a dart that marks nothing
        added = 0
        claimed = False
        target, n_marks, _ = marks_from_throw(t, self.grid)   # bull and miss never mark a square
        if target is not None and cell is not None and self.owner[cell] is None:
            added = n_marks
            before = self.marks[si][cell]
            self.marks[si][cell] = before + added
            if self.marks[si][cell] >= MARKS_TO_CLAIM:
                self.owner[cell] = si
                claimed = True

        evs = [GameEvent("score_update", {
            "dart": t.score, "player": self.players[pi],
            "team": si if self.teams is not None else None,
            "cell": cell, "marks_added": added, "claimed": claimed,
            "hit": added > 0,
            "owner": list(self.owner),
        })]
        if self._check_win():
            payload = {
                "winner": (self._side_label(self._winner) if self._winner is not None
                           else None),
                "winner_team": self._winner if self.teams is not None else None,
                "draw": self._draw,
                "won": self._winner is not None,
                "metric": self.metric,
                "thrower": self.players[pi],
            }
            evs.append(GameEvent("game_over", payload))
            return evs
        return self._maybe_rotate(evs)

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
        return float(sum(1 for o in self.owner if o == si))

    def player_metric(self, i: int) -> float:
        si = self._side(i)
        return float(sum(1 for o in self.owner if o == si))

    def throw_context(self) -> dict:
        if self._over:
            return {}
        si = self._side(self.cur)
        ctx = {
            "thrower": self.players[self.cur],
            "dart_in_visit": self.dart_in_visit,
            "squares": sum(1 for o in self.owner if o == si),
        }
        if self.teams is not None:
            ctx["team"] = si
            ctx["teams"] = [list(t) for t in self.teams]
        return ctx

    def scoreboard(self) -> dict:
        si = self._side(self.display_current) if not self._over else (self._winner or 0)
        claimed = sum(1 for o in self.owner if o == si)
        if self._over:
            if self._draw:
                return scoreboard("½", "draw")
            return scoreboard(claimed, "squares",
                              "%s wins" % self._side_label(self._winner or 0))
        return scoreboard(claimed, "squares", self.players[self.cur])

    def standings(self):
        rows = []
        for si in range(2):
            rows.append({
                "player": self._side_label(si),
                "metric": float(sum(1 for o in self.owner if o == si)),
                "label": "%d/9" % sum(1 for o in self.owner if o == si),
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
            "marks": list(self.marks[si]),
            "squares": sum(1 for o in self.owner if o == si),
            "darts": self.darts[i],
            "round": self.player_round(i),
            "score": sum(1 for o in self.owner if o == si),
            "scoreboard": scoreboard(
                sum(1 for o in self.owner if o == si), "squares"),
        }

    def state(self) -> dict:
        out = {
            "game": self.name,
            "multiplayer": True,
            "players": list(self.players),
            "grid": list(self.grid),
            "owner": list(self.owner),
            "marks": [list(m) for m in self.marks],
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
            "winner_team": (self._winner if (self.teams is not None
                                             and self._winner is not None) else None),
            "draw": self._draw,
            "score": self.metric,
            "is_over": self._over,
        }
        if self.teams is not None:
            out["teams"] = [list(t) for t in self.teams]
        return out
