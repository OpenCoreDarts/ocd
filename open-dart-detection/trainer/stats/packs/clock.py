"""Around the Clock: every number has to be hit once, so the stat is the NUMBER — which cost the
fewest darts and which the most ("best and worst numbers"), and whether the
player is getting better.

One table, not two: the Targets card has
every number with its darts, hit rate, miss distance and a TESTED "vs before"; the Best / Worst tiles
above it are ranked on the same darts, by exact hits over darts, so the tiles and the table can
never disagree. Counted from the darts' own context (`target`, `target_ring`), which the game stamps
on every dart, so games already played count. The page keys Clock by its variant, so doubles,
trebles and any-ring are never mixed."""
from trainer.stats import target_miss as tm
from trainer.stats.packs.blocks import (
    all_throws, board, mean_or_none, note, scatter, section, tile, tiles, windowed,
)
from trainer.stats.packs.targets import read_units, targets_section

BOARD_ORDER = {**{n: n for n in range(1, 21)}, "Bull": 21}


def _ranked(rows: dict) -> list:
    """Best first, by EXACT hits over darts — never the table's rounded or floored hit rate: the
    better a player is at a number the fewer darts it takes, so in a short window the best numbers
    have under the 10 darts a printed rate needs and must still rank. A number
    never hit comes last, the one that ate most darts last of all; ties in board order."""
    def key(item):
        (target, _ring), t = item
        order = BOARD_ORDER.get(target, 99)
        return (0, t.darts / t.hits, order) if t.hits else (1, t.darts, order)
    return sorted(((k, t) for k, t in rows.items() if t.darts), key=key)


def _said(key, t) -> str:
    label = tm.label(*key)
    if not t.hits:
        return "%s · not hit in %d dart%s" % (label, t.darts, "" if t.darts == 1 else "s")
    text = ("%.1f" % (t.darts / t.hits)).rstrip("0").rstrip(".")
    return "%s · %s dart%s a hit" % (label, text, "" if text == "1" else "s")   # 1.04 prints "1"


def _best_worst(sl, variant) -> dict:
    ranked = _ranked(read_units("around_the_clock", sl.current, variant).rows)
    if not ranked:
        return section("numbers", "Numbers", note("No darts at a number in this window yet."))
    names = [tm.label(*k) for k, _t in ranked]

    def then(rest: list) -> str | None:
        return "then " + ", ".join(rest) if rest else None

    best = tile("Best", names[0], sub=" · ".join(x for x in (_said(*ranked[0]).split(" · ", 1)[1],
                                                               then(names[1:3])) if x))
    # A worst list only says something once it cannot repeat the best one.
    worst = (tile("Worst", names[-1], sub=" · ".join(x for x in (_said(*ranked[-1]).split(" · ", 1)[1],
                                                                  then(names[-2:-4:-1])) if x))
             if len(names) >= 4 else None)
    return section("numbers", "Numbers", tiles(best, worst),
                   note("Ranked by darts per hit, from the same darts as the Targets table below "
                        "(bounce-outs are left out there and counted under it)."))


def clock_pack(sl, ctx) -> list[dict]:
    def _mean(units):
        return mean_or_none([u.metric for u in units if u.metric is not None])

    mean_v, mean_t, mean_c = windowed(sl, _mean, "lower")
    vals = [u.metric for u in sl.current if u.metric is not None]
    secs = [
        section("summary", "Summary",
                tiles(tile("Darts per game", mean_v, "num1", mean_t, mean_c),
                      tile("Best game", min(vals) if vals else None, "int"),
                      tile("Played", len(sl.current), "int"),
                      tile("Darts", len(all_throws(sl.current)), "int")),
                note("%d %s in this window · %d all time" % (len(sl.current), sl.unit, len(sl.career)))),
        _best_worst(sl, ctx.get("variant") or "any"),
        targets_section(sl, "around_the_clock", ctx.get("variant") or "any"),
        section("accuracy", "Accuracy", board(scatter(sl.current))),
    ]
    return [s for s in secs if s is not None]     # targets_section is None for a mode without targets
