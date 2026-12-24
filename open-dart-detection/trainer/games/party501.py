"""Party 501 — free-for-all 501 on one board with no player limit (Play-only).

Standard 501, double-out, one game: every player starts on 501 and the first checkout
wins. Built on the same per-player X01 sub-games as MultiPlayer, so every player keeps
their own darts, average and finish; the party mode only owns the turn order and the
optional skip action.

Skip (``config.skip``, default on): before any dart of the current visit is thrown, pass
the turn to the next player. The skipped player stays in the game and comes up again on
their next turn in the rotation. The skip log is persisted in the stats config so a
service restart/resume replays the same turn order.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import MetricKind
from trainer.games.multiplayer import MultiPlayer


class Party501(MultiPlayer):
    name = "party501"
    metric_kind: ClassVar[MetricKind] = "lower_better"
    target_ring = None

    def __init__(self, players: list[str], config: dict | None = None):
        names = [str(p) for p in (players or [])]
        if len(names) < 2:
            raise ValueError("party501 needs at least 2 players")
        src = dict(config or {})
        self.allow_skip = bool(src.get("skip", True))
        # Fixed party 501: 501 double-out, one game (first checkout wins). Ignore any
        # stray x01 setup keys (start/handicap lists/legs) so the mode cannot drift.
        cfg = {k: v for k, v in src.items() if k not in ("players", "skips", "teams")}
        cfg["start"] = 501
        cfg["double_out"] = True
        cfg["catch_up"] = False
        super().__init__("x01", names, cfg, legs_to_win=1, elo=False,
                         name="party501", ranked=False, leg_starter=0)
        self.skip_log: list[dict] = []

    def _committed_throws(self) -> int:
        """Darts the sub-games have accepted. Undo restores a pre-throw snapshot, so this
        rolls back with the visit; resume/replay rebuilds it by applying the same throws."""
        return sum(int(getattr(g, "darts", 0) or 0) for g in self.games)

    @classmethod
    def init(cls, config: dict) -> "Party501":
        cfg = dict(config or {})
        players = [str(p) for p in (cfg.get("players") or []) if str(p).strip()]
        if not players:
            players = ["Player 1", "Player 2"]
        return cls(players, cfg)

    def can_skip(self) -> bool:
        """True only between visits: the current player has not started a visit, and a
        previous player's darts are not still waiting for the pull."""
        if not self.allow_skip or self.is_over:
            return False
        if self._last_thrower is not None or self._visit_darts != 0:
            return False
        sub = self.games[self.cur]
        if int(getattr(sub, "dart_in_visit", 0) or 0) != 0:
            return False
        return True

    def skip_turn(self, record: bool = True) -> dict:
        """Pass the current player's turn to the next unfinished player without a dart.
        The skipped player remains in the rotation."""
        if not self.can_skip():
            raise ValueError("nothing to skip — this player's visit is already in progress")
        nxt = self._next_unfinished(self.cur)
        if nxt == self.cur:
            raise ValueError("no other player to skip to")
        entry = {"after": self._committed_throws(), "from": int(self.cur), "to": int(nxt)}
        self._last_thrower = None
        self._visit_darts = 0
        self.cur = nxt
        if record:
            self.skip_log.append(entry)
        return entry

    def restore_skip(self, entry: dict) -> None:
        """Replay a logged skip: put the turn exactly where the live game had it.

        Fail closed: a corrupt or out-of-order entry must not silently leave the
        wrong player at the oche."""
        seat = entry.get("to")
        frm = entry.get("from")
        if type(seat) is not int or not (0 <= seat < len(self.players)):
            raise ValueError("bad skip seat")
        if type(frm) is int and frm != self.cur:
            raise ValueError("skip log is out of order")
        self.cur = seat
        self._last_thrower = None
        self._visit_darts = 0

    def state(self) -> dict:
        out = super().state()
        out["can_skip"] = self.can_skip()
        return out
