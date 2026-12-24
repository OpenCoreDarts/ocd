"""The session line on a game's result: how long this player has been at the board
and how many darts, once that is 20 minutes or more. Plain numbers, no advice: the board's own darts
show no late-session drop (Board side only.

A session is the player's darts back from this game's last dart with no gap over 30 minutes.
"""
from __future__ import annotations

from trainer.stats.recap import _thrower_throws, norm_player

GAP_S = 30 * 60
SHOW_MIN = 20
LOOK_BACK_S = 12 * 3600


def session_for(store, player: str, throws: list[dict]) -> dict | None:
    """{"minutes", "darts", "text"} for the session that ends with this game, or None under
    `SHOW_MIN` minutes, for the unnamed player, or a store that cannot read by time."""
    from trainer.guest import RESERVED

    who = norm_player(player)
    if not who or who in RESERVED or not hasattr(store, "throws_between"):
        return None
    ends = [float(t["captured_ts"]) for t in throws if t.get("captured_ts")]
    if not ends:
        return None
    end = max(ends)
    games = {g["run_id"]: g for g in store.games()}
    by_run: dict = {}
    for t in store.throws_between(end - LOOK_BACK_S, end):
        by_run.setdefault(t.get("run_id"), []).append(t)
    mine = []
    for run, ts in by_run.items():
        g = games.get(run)
        if g is not None:
            mine.extend(_thrower_throws(ts, who, g))
    stamps = sorted((float(t["captured_ts"]) for t in mine if t.get("captured_ts")), reverse=True)
    if not stamps:
        return None
    if end - stamps[0] > GAP_S:
        return None          # this game's darts are not here (a journal-only recap): no session
    start, n = stamps[0], 0
    for ts in stamps:
        if start - ts > GAP_S:
            break
        start, n = ts, n + 1
    minutes = int((end - start) // 60)
    if minutes < SHOW_MIN:
        return None
    return {"minutes": minutes, "darts": n, "text": "session %d min · %d darts" % (minutes, n)}
