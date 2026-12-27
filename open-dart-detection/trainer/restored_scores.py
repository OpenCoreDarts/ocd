"""Which high scores a game from a player's archive brings back.

The live game files its score while the game object is there (`trainer.pipeline.score`). A restored
game is only a stored row, so this reads the same decision out of that row, through the same
functions wherever they take one. What the row does not say leaves the game off the lists: they
rank by one number, and a score from other rules would lead a list it does not belong to."""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

from trainer.games.base import player_config
from trainer.games.bobs_27 import REACH_SCALE
from trainer.games.registry import GAMES, make_game
from trainer.pipeline.score import (
    is_no_board_mode,
    is_teams_game,
    post_shanghai,
    post_x01_finish,
    pressure_changes_rules,
    stats_off_list,
)

_SEAT = re.compile(r"-p(\d+)$")


def board_rows(game: dict[str, Any], averages: "dict[str, float] | None" = None) -> list[dict[str, Any]]:
    """The leaderboard rows of one stored game (`StatsStore.games`), each with its `tags`.

    `averages` go with an x01's row, as in the live game. A match brings none: its legs were filed
    one by one while it ran, and its row holds only the whole match."""
    mode = game.get("mode") or ""
    config, summary = game.get("config") or {}, game.get("summary")
    if (game.get("status") != "finished" or game.get("metric") is None or not game.get("player")
            or not isinstance(summary, dict)):
        return []
    if (mode not in GAMES or mode == "match501" or getattr(GAMES[mode], "is_opening_phase", False)
            or is_no_board_mode(mode) or is_teams_game(config)):
        return []
    if mode == "cricket":
        return _cricket(game, config, summary)
    run_id = game.get("run_id") or ""
    at = _SEAT.search(run_id)
    seat = int(at.group(1)) if at else 0
    if _off(config, seat) or not summary.get("is_over"):
        return []
    own = player_config(config, seat)
    rows: list[dict[str, Any]] = []
    st = SimpleNamespace(config=own, game=None)
    if mode in ("x01", "party501"):
        if summary.get("won") is True and summary.get("out") in ("double", "straight"):
            own.update(start=summary["start"], double_in=summary.get("double_in") is True)
            post_x01_finish(st, None, rows.append, game["player"], int(game["metric"]), summary.get("finish"),
                            summary["out"], run_id, averages=averages, start=summary["start"])
        return [{**row, "tags": []} for row in rows]
    if mode == "shanghai" and post_shanghai(st, None, rows.append, game["player"], SimpleNamespace(
            won=summary.get("shanghai") is True, darts_thrown=summary.get("darts_thrown") or 0,
            score=summary.get("score"), state=lambda: summary), run_id):
        return [{**row, "tags": []} for row in rows]
    played = make_game(mode, own)
    if pressure_changes_rules(played):
        return []
    metric = float(game["metric"])
    if hasattr(played, "board_metric"):         # Bob's 27 ranks by how far the run got, then by points
        if summary.get("reached") is None:
            return []
        metric += float(summary["reached"]) * REACH_SCALE
    variant = getattr(played, "variant", None)
    return [{"player": game["player"], "run_id": run_id, "game_mode": getattr(played, "board_key", None) or mode,
             "metric": metric, "metric_kind": game.get("metric_kind") or "higher_better", "details": summary,
             "tags": ["variant:%s" % variant] if variant else []}]


def _off(config: dict[str, Any], seat: int) -> bool:
    off = stats_off_list(config)
    return seat < len(off) and bool(off[seat])


def _cricket(game: dict[str, Any], config: dict[str, Any], summary: dict[str, Any]) -> list[dict[str, Any]]:
    """Cricket is one stored game with a line per player."""
    seats, variant = summary.get("per_player"), summary.get("variant")
    if (summary.get("targets_mode") != "standard" or not isinstance(seats, list)
            or variant not in ("score", "noscore", "cutthroat")):
        return []
    rows = []
    for i, one in enumerate(seats):
        if _off(config, i) or (variant == "noscore" and not all(one["closed"])):
            continue
        # Fewest points lead a cut-throat list, so only the winner of a game against somebody is on it.
        if variant == "cutthroat" and (len(seats) < 2 or summary.get("winner") != one["player"]):
            continue
        rows.append({"player": str(one["player"]).strip().lower(), "run_id": "%s-p%d" % (game["run_id"], i),
                     "game_mode": "cricket", "metric": float(one["darts" if variant == "noscore" else "points"]),
                     "metric_kind": game.get("metric_kind") or "higher_better", "details": one,
                     "tags": ["variant:%s" % variant]})
    return rows
