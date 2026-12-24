"""The Targets block on the result of a target drill (design
 part B).

This game's targets that the player has enough darts at, weakest first, at most `RESULT_ROWS`,
each with the same three figures as the Stats page's Targets card (`packs/targets.figures`), and
the key that opens that card. The darts are the same player's newest finished games of this drill
on this board, this one included, cut by the Stats page's own `window.select` and read by the
card's own code: the same rules, over this block's own 20 games (the Stats page shows the window
chosen there, so its counts differ). Board side only: `recap.py` imports this inside the function that calls it (the
hosted site's image does not carry it).
"""
from __future__ import annotations

from trainer.guest import RESERVED
from trainer.stats import target_miss as tm
from trainer.stats.packs.targets import figures, read_units
from trainer.stats.window import collect, mode_key, select, variant_of

# The newest games of this drill that are read. Bob's 27 throws 3 darts at a target per game, so
# 20 games are 60 darts a target: enough for a hit rate, and for the mm on a double a player
# hits less than half the time. More games would mix in a player the player no longer is.
RESULT_GAMES = 20
# Rows shown. A result is read standing at the board between two games: three lines are taken in
# at a glance, and on the tablet on its side (1280 x 800) three rows with the button still end
# above the fold. The rest is one tap away.
RESULT_ROWS = 3


def result_targets(store, player: str, game: dict) -> dict | None:
    """None unless the game is a finished target drill of a named player and at least one of its
    targets has a hit rate to show."""
    mode = game.get("mode") or ""
    if mode not in tm.MODES or game.get("status") != "finished" or player in RESERVED:
        return None
    variant = variant_of(mode, game.get("config") or {})
    key = mode_key(mode, variant)
    units = select(collect(store, player), key, RESULT_GAMES).current
    this = [u for u in units if u.key == game.get("run_id")]
    if not this:
        return None
    mine = read_units(mode, this, variant).rows
    recent = read_units(mode, units, variant).rows
    shown = [k for k in mine if recent[k].hit_pct is not None]
    if not shown:
        return None

    def weakest(k):
        row = recent[k]
        mm = row.median_mm
        return (row.hit_pct, 0 if mm is not None else 1, -(mm or 0.0),
                tm.RING_ORDER[k[1]], 21 if k[0] == "Bull" else k[0])

    rows = []
    for k in sorted(shown, key=weakest)[:RESULT_ROWS]:
        hit, miss, go = figures(tm.label(*k), recent[k])
        rows.append({"target": tm.label(*k), "hit": hit, "miss": miss, "go": go})
    n = len(units)
    # The weakest row, when it is a double, gets the same practice as the X01 line: one
    # button, D1..D20 only — no game drills the bull or a single.
    from trainer.stats.diagnosis import double_drill
    return {"key": key, "games": n, "rows": rows, "drill": double_drill(rows[0]["target"]),
            "caption": ("From this game." if n == 1 else
                        "Weakest first, from your last %d games of this drill, this one included." % n)}
