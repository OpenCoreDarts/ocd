"""The "Targets" block of the target drills: per target the darts, the hit rate, how far the
misses land from the bed, where they go, and whether it got better; under it the hit rate
per week and the median miss per week.

All the numbers are `stats/target_miss.py`'s. This file only lays them out, and it never prints
a figure the darts do not carry: a cell is None (the page draws a dash) with its count beside it.
"""
from trainer.stats import target_miss as tm
from trainer.stats.packs.blocks import histogram, note, section, table

# Each "vs before" stands right of the figure it is about.
COLS = ["Target", "Darts", "Hit %", "vs before", "Miss", "vs before", "Misses go"]
# How the columns share the card's width, by the longest cell each holds ("1000/1000",
# "1000 v 1000", "1000 measured", "closer · 1000 v 1000", the three shares). The first two keep
# a fixed width on the page.
GROW = [0, 0, 6, 7, 8, 11, 20]
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def cell(v, sub=None, tone=None) -> dict:
    """A cell with the count it rests on under it. `v` None is the dash."""
    return {"v": v, "sub": sub, "tone": tone}


def _plural(n: int, one: str, many: str) -> str:
    return "%d %s" % (n, one if n == 1 else many)


def read_units(mode: str, units, variant) -> tm.Reading:
    """The darts of these games, each with the game it was thrown in (the distance arrow's unit).
    All Doubles (`tm.POOLED_DOUBLES`) reads each dart by its own game's mode and variant."""
    throws, games, modes, variants = [], [], [], []
    for u in units:
        throws.extend(u.throws)
        games.extend([u.key] * len(u.throws))
        modes.extend([u.mode] * len(u.throws))
        variants.extend([u.variant] * len(u.throws))
    if mode == tm.POOLED_DOUBLES:
        return tm.read(mode, throws, None, games, modes, variants)
    return tm.read(mode, throws, variant, games)


def _miss_arrow(now: tm.Tally, before: tm.Tally | None, tested: int) -> dict:
    """The change of the median miss in mm, ▲ closer (better), with the measured misses of the
    two sides; a dash and the two counts when the test does not carry it."""
    old = before.log if before else []
    arrow = tm.dist_trend(now.log, old, tested)
    a, b = tm.dist_sides(now.log, old)
    counts = "%d v %d" % (sum(1 for d in a if d.mm is not None), sum(1 for d in b if d.mm is not None))
    if not arrow:
        return cell(None, counts)
    better = arrow["dir"] == tm.CLOSER
    return cell(("▲ %.1f mm" if better else "▼ %.1f mm") % arrow["mm"],
                "%s · %s" % (arrow["dir"], counts), "up" if better else "down")


def figures(name: str, now: tm.Tally) -> tuple:
    """(hit %, miss mm, where the misses go): the three figures of one target, each a cell with
    the count it rests on. The Stats card and the result of a drill both print these."""
    pct = now.hit_pct
    misses = len(now.miss_mm)
    shares = None if name == "Bull" else now.shares
    mostly = now.wrong_mostly if shares else None
    sided = 0 if name == "Bull" else sum(now.sides.values())
    of = ("of %d" % sided) + (" · wrong mostly %s" % mostly if mostly else "") if sided else None
    return (
        cell(None if pct is None else "%d%%" % round(pct), "%d/%d" % (now.hits, now.darts)),
        cell(None if now.median_mm is None else "%.1f mm" % now.median_mm,
             "%d measured" % misses if misses else None),
        cell(None if shares is None else "in %d%% · out %d%% · wrong %d%%"
             % (shares[tm.INSIDE], shares[tm.OUTSIDE], shares[tm.WRONG]),
             of),
    )


def _row(name: str, now: tm.Tally, before: tm.Tally | None, tested: int, tested_mm: int) -> list:
    hit, miss, go = figures(name, now)
    a, b = tm.dist_sides(now.log, before.log if before else [])
    arrow = tm.trend(a, b, tested)
    if arrow:
        vs = cell(("▲ %d" if arrow["dir"] == "up" else "▼ %d") % arrow["points"],
                  "%d v %d" % (arrow["now"], arrow["before"]), arrow["dir"])
    else:
        vs = cell(None, "%d v %d" % (len(a), len(b)))
    return [name, str(now.darts), hit, vs, miss, _miss_arrow(now, before, tested_mm), go]


def _testable(now: tm.Tally, before: tm.Tally | None) -> bool:
    return before is not None and tm.sides_for_trend(now.log, before.log) is not None


def _label(d) -> str:
    return "%d %s" % (d.day, _MONTHS[d.month - 1])


def _weeks_miss(career: tm.Reading) -> dict | None:
    """The median miss per week. The bar is the distance, so a shorter bar is the better week."""
    weeks = tm.weeks_miss(career.total.log)
    if not any(w["misses"] for w in weeks):
        return None
    bins = []
    for w in weeks:
        n, mm = w["misses"], w["median"]
        bins.append({"label": _label(w["start"]), "count": n, "hot": n >= tm.WEEK_SOLID,
                     "hollow": 0 < n < tm.WEEK_SOLID, "pct": mm, "top": None if mm is None else "%.1f" % mm})
    return dict(histogram(bins, "Median miss per week in mm, all targets, with the measured misses "
                                "under each week. A shorter bar is a better week. A hollow bar has "
                                "fewer than %d measured misses; under %d there is no figure."
                          % (tm.WEEK_SOLID, tm.MIN_MISSES)), chart="miss")


def _weeks(career: tm.Reading) -> dict | None:
    weeks = tm.weeks(career.total.seq)
    if not weeks:
        return None
    bins = []
    for w in weeks:
        n, d = w["darts"], w["start"]
        shown = n >= tm.MIN_DARTS
        pct = round(100.0 * w["hits"] / n) if shown else None
        bins.append({"label": _label(d), "count": n,
                     "hot": n >= tm.WEEK_SOLID, "hollow": 0 < n < tm.WEEK_SOLID,
                     "pct": pct, "top": "%d%%" % pct if shown else None})
    return dict(histogram(bins, "Hit rate per week, all targets, with the darts thrown under each week. "
                                "A hollow bar has fewer than %d darts; under %d there is no figure."
                          % (tm.WEEK_SOLID, tm.MIN_DARTS)), chart="hit")


def targets_section(sl, mode: str, variant: str | None = None) -> dict | None:
    """None for a mode that stamps no target bed."""
    if mode not in tm.MODES and mode != tm.POOLED_DOUBLES:
        return None
    now = read_units(mode, sl.current, variant)
    older = sl.career[:max(0, len(sl.career) - len(sl.current))]
    before = read_units(mode, older, variant)
    career = read_units(mode, sl.career, variant)
    blocks = []
    if now.total.darts:
        keys = sorted(now.rows, key=lambda k: (tm.RING_ORDER[k[1]], 21 if k[0] == "Bull" else k[0]))
        targets = [(tm.label(*k), now.rows[k], before.rows.get(k)) for k in keys]
        # The All row is the player's progress: one planned test at the full cut. The target rows
        # share the cut among themselves (Bonferroni over the rows tested) — the headline no longer
        # pays for 21 rows it is not.
        tested = sum(1 for _n, a, b in targets if _testable(a, b))
        tested_mm = sum(1 for _n, a, b in targets if b is not None and tm.dist_testable(a.log, b.log))
        if len(targets) == 1:
            # One target all window (Treble 20, a Checkout Routes D16 drill): "All" would repeat
            # its row, so the row is shown once and tested as the All row is, on its own.
            n1, a1, b1 = targets[0]
            rows = [_row(n1, a1, b1, 1, 1)]
        else:
            rows = [_row("All", now.total, before.total, 1, 1)]
            rows += [_row(n, a, b, tested, tested_mm) for n, a, b in targets]
        blocks.append(dict(table(COLS, rows),
                           wide=True, widest=COLS.index("Misses go"), grow=GROW))
    else:
        blocks.append(note("No darts at a target in this window yet."))
    left = []
    if now.not_counted:
        parts = [_plural(now.bounces, "bounce-out", "bounce-outs") if now.bounces else None,
                 "%d without a target" % now.no_target if now.no_target else None]
        left.append("%s not counted: %s." % (_plural(now.not_counted, "dart", "darts"),
                                             ", ".join(p for p in parts if p)))
    if now.total.unmeasured:
        left.append("%s not measured (corrected, added by hand or without a resting point): "
                    "in the hit rate, not in the mm."
                    % _plural(now.total.unmeasured, "missed dart", "missed darts"))
    if left:
        blocks.append(note(" ".join(left)))
    if now.total.darts:
        blocks.append(note(
            "Hit %: by the game's rule. Miss: median distance of a missed dart from the target's "
            "edge. Misses go: in towards the bull, out away, wrong another number. An "
            "arrow shows only a change too big to be chance.",
            more=
            "Hit %%: darts that hit the target by the game's rule, from %d darts. Miss: the median "
            "distance from a missed dart to the edge of the target, from %d misses the board read and "
            "you let stand. A board's readings can sit 1 to 4 mm off as a whole, so a small gap "
            "between two targets means little. Misses go: in is towards the bull, out is away "
            "from it, wrong is another number. vs before: these darts against as many thrown just "
            "before. Beside Hit %% it is in points of hit rate; an arrow needs %d darts and %d games "
            "on each side and a change too big to be chance with the game as the unit. Beside Miss it is the change of the median miss, "
            "closer or further; an arrow needs %d measured misses and %d games on each side, darts "
            "that lie closer together (or wider) at their targets by more than chance, and a "
            "median that moved by %d mm or more. A new calibration moves all darts together and "
            "not closer to each other, so it gives no arrow, but it can change the mm shown by "
            "about 1. The All row is tested on its own; the target rows share the cut "
            "between them. With one target there is no All row: that target's row is tested "
            "on its own." % (tm.MIN_DARTS, tm.MIN_MISSES, tm.TREND_MIN, tm.TREND_MIN_GAMES, tm.DIST_MIN,
                          tm.DIST_MIN_GAMES, tm.DIST_MIN_MM)))
    blocks.append(_weeks(career))
    blocks.append(_weeks_miss(career))
    return section("targets", "Targets", *blocks)
