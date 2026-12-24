"""Persist the Party 501 skip log in stats so a restart/resume replays the turn order."""
from __future__ import annotations


def persist_skip_log(stats, st) -> None:
    """Write the live game's skip log into every stats row's config (per-player rows use
    ``<run_id>-pN``). A no-op for games without a skip log or with no stats store."""
    game = getattr(st, "game", None)
    log = getattr(game, "skip_log", None)
    run_id = getattr(st, "run_id", None)
    if stats is None or not run_id or not isinstance(log, list):
        return
    players = list(getattr(game, "players", None) or [])
    if getattr(game, "per_player_stats", False):
        ids = ["%s-p%d" % (run_id, i) for i in range(len(players))]
    else:
        ids = [run_id]
    patch = {"skips": list(log)}
    for rid in ids:
        stats.patch_config(rid, patch)
