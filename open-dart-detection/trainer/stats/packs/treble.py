"""Treble 20 and Treble 20 · until N.

Summary: the game's own score (trebles hit in N darts; darts to N trebles, lower better) and the
hit rate over every dart. Targets: the Targets card, the drill's treble its one row. Accuracy: the
group against the drill's OWN treble — the one the game stamped, never one read from the darts
(these stay drills at their treble) — in mm from camera readings only, the same rule as
X01's Accuracy (`packs/grouping.py`).
"""
from __future__ import annotations

from collections import Counter

from trainer.stats.packs.blocks import (
    all_throws, board, mean_or_none, note, section, tile, tiles, windowed,
)
from trainer.stats.packs.grouping import fixed_aim, measured_groups, not_measured_words
from trainer.stats.packs.targets import targets_section
from trainer.stats.target_metrics import ctx_of, target_key


def _target(t) -> int | None:
    k = target_key(ctx_of(t).get("target"))
    return k if isinstance(k, int) and 1 <= k <= 20 else None


def treble_hit(t, number: int) -> bool:
    """The game's rule (`games/treble_test.py`): the dart's ring is triple and its sector the
    target."""
    return t.get("ring") == "triple" and t.get("sector") == number


def _hit_pct(units):
    darts = [(t, n) for t in all_throws(units) if not t.get("bounce") and (n := _target(t)) is not None]
    if not darts:
        return None
    return round(100.0 * sum(1 for t, n in darts if treble_hit(t, n)) / len(darts), 1)


def _summary(sl, mode: str) -> dict:
    until = mode == "treble20_until"
    better = "lower" if until else "higher"

    def _metrics(units):
        return [u.metric for u in units if u.metric is not None]

    avg_v, avg_t, avg_c = windowed(sl, lambda us: mean_or_none(_metrics(us)), better)
    vals = _metrics(sl.current)
    best = (min(vals) if until else max(vals)) if vals else None
    pct_v, pct_t, pct_c = windowed(sl, _hit_pct, "higher")
    return section(
        "summary", "Summary",
        tiles(
            tile("Avg darts" if until else "Avg hits", avg_v, "num1", avg_t, avg_c),
            tile("Best", best, "int"),
            tile("Hit %", pct_v, "pct1", pct_t, pct_c),
            tile("Played", len(sl.current), "int"),
            tile("Darts", len(all_throws(sl.current)), "int"),
        ),
        note("%d %s in this window · %d all time" % (len(sl.current), sl.unit, len(sl.career))))


def _accuracy(sl) -> dict:
    darts = [t for t in all_throws(sl.current) if _target(t) is not None]
    placed = [t for t in darts if t.get("x_mm") is not None and t.get("y_mm") is not None]
    pts = [{"x": round(float(t["x_mm"]), 1), "y": round(float(t["y_mm"]), 1),
            "ring": t.get("ring") or "miss"} for t in placed]
    if not placed:
        return section("accuracy", "Accuracy", board(pts),
                       note("Bounces have no resting point and are not plotted."))
    # One treble per window: the one most darts were thrown at (a drill set to another number
    # pools with Treble 20 on this page; its darts are left out and named,
    # and not drawn).
    number = Counter(n for t in placed if (n := _target(t)) is not None).most_common(1)[0][0]
    mine = [t for t in placed if _target(t) == number]
    pts = [p for p, t in zip(pts, placed) if _target(t) == number]
    other = len(placed) - len(mine)
    aim = fixed_aim(number, mine)
    mg = measured_groups(mine, aim)
    out = board(pts, mg["overlays"][0] if mg["overlays"] else None, aim=aim)
    out["overlays"] = mg["overlays"]
    said = "Measured against treble %d, the drill's target." % number
    if not mg["overlays"]:
        said += " A group needs 10 darts the board read and you let stand."
    said += not_measured_words(mg["not_measured"])
    if other:
        said += " %d dart%s at another treble left out." % (other, "" if other == 1 else "s")
    return section("accuracy", "Accuracy",
                   tiles(tile("Grouping", mg["grouping"], "mm1")),
                   out, note(said + " Bounces have no resting point and are not plotted."))


def treble_pack(sl, ctx) -> list[dict]:
    mode = ctx.get("mode") or "treble20"
    secs = [_summary(sl, mode)]
    targets = targets_section(sl, mode, None)
    if targets is not None:
        secs.append(targets)
    secs.append(_accuracy(sl))
    return secs
