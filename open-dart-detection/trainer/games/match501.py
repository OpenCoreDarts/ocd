"""501 head-to-head: two players alternate visits on one board, first to N legs wins.

Folded into MultiPlayer (legged x01 + Elo); `Match501Mode` is the registry entry that builds it,
so make_game("match501", ...) returns that MultiPlayer — there is no match501 game class.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.multiplayer import MultiPlayer
from trainer.games.base import MetricKind


def match501_legs_to_win(config: dict | None) -> int:
    """Resolve first-to-N from wire or constructor config.

    Wire/journal form uses ``legs_to_win`` (tournaments, dart-room MVP ABI).
    Constructor form historically used ``legs``. Prefer ``legs_to_win`` when both
    are set so a first-to-2 wire blob cannot silently become first-to-3.
    """
    cfg = config or {}
    if "legs_to_win" in cfg and cfg["legs_to_win"] is not None:
        return int(cfg["legs_to_win"])
    if "legs" in cfg and cfg["legs"] is not None:
        return int(cfg["legs"])
    return 3


class Match501Mode:
    """The registry's "match501": what every caller of make_game / GAMES["match501"].init gets.

    That is the MultiPlayer itself (legged x01 + Elo, `ranked` honoured). A separate two-player
    facade class used to exist too; its init dropped `ranked`, so the two constructors built
    different games for the same config."""
    name = "match501"
    metric_kind: ClassVar[MetricKind] = "higher_better"     # unused (outcome is Elo), engine shape
    target_ring = None

    @staticmethod
    def init(config: dict) -> MultiPlayer:
        players = config.get("players") or ["Player 1", "Player 2"]
        if config.get("teams"):
            from trainer.games.teams import TeamGame
            return TeamGame.init_from(
                "x01", config,
                legs_to_win=match501_legs_to_win(config), elo=True, name="match501",
                ranked=bool(config.get("ranked", False)),
                leg_starter=int(config.get("leg_starter", 0) or 0))
        return MultiPlayer.init_from(
            "x01", players, config,
            legs_to_win=match501_legs_to_win(config), elo=True, name="match501",
            ranked=bool(config.get("ranked", False)),
            leg_starter=int(config.get("leg_starter", 0) or 0))
