"""Party 501 in pairs: two to five pairs, one score each.

Every rule is Party 501's own (`party501.py`): the turn order, skipped turns, sitting out, the
catch-up round and the places. That game is played by the pairs, and this wrapper says which of the
two throws: in a pair's first turn its first player, in the second turn the other one, and so on. A
turn that was skipped or missed counts, so partners always throw in the same round.

To the outside it looks like the other games of pairs (`teams.py`): `players` are the persons in
throw order, first the first player of every pair and then the partners, `cur` is a seat among
them, and there is one score per pair, so a seat plays on `games[seat % number of pairs]`.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import MetricKind
from trainer.games.party501 import Party501
from trainer.games.teams import align_stats_off, throw_order, validate_teams

MOST_PAIRS = 5
_BY_PERSON = ("players", "teams", "stats_off")      # the settings the inner game has no use for


class Party501Pairs:
    name = "party501"
    base = "x01"
    metric_kind: ClassVar[MetricKind] = "lower_better"
    target_ring = None
    per_player_stats = True         # every person's darts are their own row
    legged = False
    legs_to_win = 1
    elo = False
    ranked = False

    def __init__(self, teams, config: dict | None = None):
        src = dict(config or {})
        wire = [str(p) for p in (src.get("players") or throw_order(teams))]
        self.teams = validate_teams(teams, wire, most=MOST_PAIRS)
        self.players = throw_order(self.teams)
        for key in ("start", "double_in", "double_out"):
            if isinstance(src.get(key), (list, tuple)):
                raise ValueError("%s is one choice for all pairs" % key)
        off = align_stats_off(wire, self.players, src.pop("stats_off", None))
        self.config = {**src, "teams": [list(pair) for pair in self.teams],
                       "players": list(self.players), **({"stats_off": off} if off else {})}
        self.pairs = [" + ".join(pair) for pair in self.teams]
        self._game = Party501(self.pairs, {k: v for k, v in src.items() if k not in _BY_PERSON})

    # --- whose turn it is ------------------------------------------------------------------------
    def _seat(self, pair: int) -> int:
        """Who of this pair throws its next turn, or the one it is in."""
        return pair + len(self.teams) * (self._game._visits[pair] % 2)

    @property
    def games(self) -> list:
        return self._game.games

    @property
    def cur(self) -> int:
        return self._seat(self._game.cur)

    @property
    def display_current(self) -> int:
        return self.cur

    @property
    def current_team(self) -> int | None:
        return None if self.is_over else self._game.cur

    @property
    def current_player(self) -> str | None:
        return None if self.is_over else self.players[self.cur]

    @property
    def legs(self) -> list[int]:
        return [0] * len(self.teams)

    # --- the game, as the pairs play it ------------------------------------------------------------
    def apply_throw(self, t):
        who = self.players[self.cur]
        events = self._game.apply_throw(t)
        for e in events:
            if e.type in ("score_update", "bust"):
                e.payload.setdefault("player", who)
        return events

    def new_visit(self) -> None:
        self._game.new_visit()

    def catch_up_display(self) -> None:
        self._game.catch_up_display()

    @property
    def is_over(self) -> bool:
        return self._game.is_over

    @property
    def metric(self) -> float:
        return float(self._game.metric)

    @property
    def result(self):
        return None

    @property
    def dart_in_visit(self) -> int:
        return int(getattr(self.games[self._game.cur], "dart_in_visit", 0) or 0)

    @property
    def _visit_darts(self) -> int:              # a resume asks whether darts still wait for their pull
        return self._game._visit_darts

    @property
    def catch_up(self) -> bool:
        return self._game.catch_up

    @property
    def places(self) -> bool:
        return self._game.places

    def decided_places(self) -> list[dict]:
        return self._game.decided_places()

    def settle(self) -> bool:
        return self._game.settle()

    # --- skip and sit out: a pair's turn, a pair's break -----------------------------------------
    @property
    def skip_log(self) -> list[dict]:
        return self._game.skip_log

    @skip_log.setter
    def skip_log(self, entries: list[dict]) -> None:
        self._game.skip_log = entries

    def can_skip(self) -> bool:
        return self._game.can_skip()

    def can_undo_skip(self) -> bool:
        return self._game.can_undo_skip()

    def skip_turn(self) -> dict:
        return self._game.skip_turn()

    def undo_skip(self) -> dict:
        return self._game.undo_skip()

    def restore_skip(self, entry: dict) -> None:
        self._game.restore_skip(entry)

    def set_sitting_out(self, pair: int, sitting: bool, darts_down: bool = False) -> None:
        self._game.set_sitting_out(pair, sitting, darts_down)

    def keep_table(self, was: "Party501Pairs") -> bool:
        return self._game.keep_table(was._game)

    # --- views -----------------------------------------------------------------------------------
    @property
    def current_target(self):
        return self._game.current_target

    @property
    def display_target(self):
        return self._game.display_target

    def plan(self, darts_left: int):
        return self._game.plan(darts_left)

    def plan_kind(self, darts_left: int):
        return self._game.plan_kind(darts_left)

    def scoreboard(self) -> dict:
        return self._game.scoreboard()

    def throw_context(self) -> dict:
        return {**self._game.throw_context(), "thrower": self.players[self.cur],
                "team": self._game.cur, "teams": [list(pair) for pair in self.teams]}

    def state(self) -> dict:
        """Party 501's state with the persons in it: `players`, `current` and `current_player` name
        who throws, `up_next` who follows. Everything that belongs to a score goes by pair, in the
        order of `teams`: `per_team`, `darts`, `counted`, `sitting_out`, `can_sit_out`; the
        standings, the winner and the places call a pair "Ann + Dan". Nobody can join."""
        out = self._game.state()
        out["per_team"] = out.pop("per_player")
        if "up_next" in out:
            out["up_next"] = self._seat(out["up_next"])
        out.pop("join_on", None)            # one person is no pair
        first = out.get("winner")
        return {**out, "teams": [list(pair) for pair in self.teams], "players": list(self.players),
                "current": self.cur, "current_player": self.current_player,
                "current_team": self.current_team,
                **({"winner_team": self.pairs.index(first)}
                   if first in self.pairs and not out.get("winners") else {})}
