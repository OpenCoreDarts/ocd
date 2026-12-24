"""Read-only check the archive routes use before they read a body.

This stays out of ``game_resume`` so a helper central never calls is not vendored
with the game rules.
"""
from __future__ import annotations

from trainer.game_resume import base_run_id, family_run_ids, replay_game


def has_resumable_family(stats) -> bool:
    """Whether ``find_resumable`` would offer a family. It does not call ``finish_game``.

    A family that replays as already over is skipped, not closed. The resume card
    still uses ``find_resumable``, which does close those rows.
    """
    active = stats.active_games()
    if not active:
        return False
    active_sorted = sorted(
        active, key=lambda g: (g.get("started_ts") or 0, g.get("run_id") or ""), reverse=True)
    seen: set[str] = set()
    from trainer.games.registry import GAMES
    for g in active_sorted:
        rid = g.get("run_id")
        if type(rid) is not str or rid == "":
            continue
        base = base_run_id(rid)
        if base == "" or base in seen:
            continue
        seen.add(base)
        mode = g.get("mode")
        if type(mode) is not str:
            mode = ""
        if mode == "bulloff" or getattr(GAMES.get(mode), "is_opening_phase", False):
            continue
        raw_cfg = g.get("config")
        cfg = dict(raw_cfg) if type(raw_cfg) is dict else {}
        cfg.pop("restore", None)
        throws = stats.throws_for_runs(family_run_ids(active, base))
        if not throws:
            return True
        try:
            game = replay_game(mode, cfg, throws)
        except Exception:
            continue
        if not getattr(game, "is_over", False):
            return True
    return False
