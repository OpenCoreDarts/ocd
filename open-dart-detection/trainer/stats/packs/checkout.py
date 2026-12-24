"""Checkout 121 and Finishing 50, the checkout ladders.

Summary: the game's own score (checkouts made; the number carried at the end), the share of
attempts taken out (`target_metrics.checkout_made_attempts`'s rule: an attempt starts where the
game stamps `darts_left == 3`), the hit rate at the doubles, and the highest checkout taken.
Finishing: the attempts by the number they started on, in X01's bands (`packs/x01.band_rows`),
and every double with the Targets card's three figures (`packs/targets.figures`).

A dart is at a double when the game stamped `at_double`, the bull on 50 included (X01's rule), and hit when it took the checkout out (`checkout_made`; X01's `won` /
`leg_won` never fire here). A dart on 50 can be a set-up dart, so the Bull row has no miss
distance and no direction (`target_miss.FINISH_MODES`), and the note says why.
"""
from __future__ import annotations

from trainer.stats import target_miss as tmiss
from trainer.stats.packs.blocks import (
    all_throws, mean_or_none, note, section, table, tile, tiles, windowed,
)
from trainer.stats.packs.targets import figures, read_units
from trainer.stats.packs.x01 import band_rows
from trainer.stats.target_metrics import DARTS_PER_VISIT, checkout_made_attempts, ctx_of

DOUBLE_COLS = ["Double", "Darts", "Hit %", "Miss", "Misses go"]
# As the Targets card's GROW (packs/targets.py), for these five columns: "100/100" never wraps.
DOUBLE_GROW = [0, 0, 6, 8, 20]


def attempts(units) -> list[tuple[int | None, bool]]:
    """(the number attempted, taken out) per attempt, in the order thrown. An attempt starts at
    the game's own `darts_left == 3`; rows from before the context carried it fall back to the
    visit number."""
    out: list[list] = []
    for u in units:
        stamped = any(ctx_of(t).get("darts_left") is not None for t in u.throws)
        last_round = object()
        first = True                       # an attempt never runs on from the game before
        for t in u.throws:
            ctx = ctx_of(t)
            new = (ctx.get("darts_left") == DARTS_PER_VISIT if stamped
                   else t.get("round_idx") != last_round)
            last_round = t.get("round_idx")
            if new or first:
                first = False
                n = ctx.get("checkout_number")
                out.append([n if isinstance(n, int) else None, False])
            if ctx.get("checkout_made"):
                out[-1][1] = True
    return [(n, made) for n, made in out]


def made_attempts(units) -> tuple[int, int]:
    """(taken out, attempts), each game by the recap's own rule (`checkout_made_attempts`)."""
    made = tries = 0
    for u in units:
        m, a = checkout_made_attempts(u.throws, None)
        made, tries = made + m, tries + a
    return made, tries


def _co_pct(units):
    made, tries = made_attempts(units)
    return round(100.0 * made / tries, 1) if tries else None


def _double_reading(mode: str, units) -> tmiss.Reading:
    return read_units(mode, units, None)


def _dbl_pct(mode: str):
    def f(units):
        r = _double_reading(mode, units).total
        return round(100.0 * r.hits / r.darts, 1) if r.darts else None
    return f


def _bull_darts(units) -> int:
    return sum(1 for t in all_throws(units)
               if ctx_of(t).get("at_double") and ctx_of(t).get("double_target") == "BULL"
               and not t.get("bounce"))             # as the Bull row: a bounce-out is not counted


def _summary(sl, mode: str) -> dict:
    ladder = mode == "finishing50"

    def _metrics(units):
        return [u.metric for u in units if u.metric is not None]

    avg_v, avg_t, avg_c = windowed(sl, lambda us: mean_or_none(_metrics(us)), "higher")
    vals = _metrics(sl.current)
    co_v, co_t, co_c = windowed(sl, _co_pct, "higher")
    db_v, db_t, db_c = windowed(sl, _dbl_pct(mode), "higher")
    a = attempts(sl.current)
    taken = [n for n, m in a if m and n is not None]
    made, tries = made_attempts(sl.current)
    return section(
        "summary", "Summary",
        tiles(
            tile("Avg score" if ladder else "Avg checkouts", avg_v, "num1", avg_t, avg_c),
            tile("Best", max(vals) if vals else None, "int"),
            tile("Checkout %", co_v, "pct1", co_t, co_c, sub="%d of %d" % (made, tries) if tries else None),
            tile("Double %", db_v, "pct1", db_t, db_c),
            tile("High checkout", max(taken) if taken else None, "int"),
            tile("Played", len(sl.current), "int"),
            tile("Darts", len(all_throws(sl.current)), "int"),
        ),
        note("%d %s in this window · %d all time" % (len(sl.current), sl.unit, len(sl.career))))


def _double_rows(reading: tmiss.Reading) -> tuple[list, int, int]:
    """Rows for the doubles with a hit rate to show (`MIN_DARTS`), most darts first; and the
    doubles and darts left out of the rows — a ladder visits many doubles a few times, and twenty
    rows of dashes bury the four that say something."""
    rows, other, other_darts = [], 0, 0
    for (n, ring), tally in sorted(reading.rows.items(),
                                   key=lambda kv: (-kv[1].darts, 21 if kv[0][0] == "Bull" else kv[0][0])):
        if tally.darts < tmiss.MIN_DARTS:
            other, other_darts = other + 1, other_darts + tally.darts
            continue
        name = tmiss.label(n, ring)
        hit, miss, go = figures(name, tally)
        rows.append([name, str(tally.darts), hit, miss, go])
    return rows, other, other_darts


def _finishing(sl, mode: str) -> dict:
    a = attempts(sl.current)
    pairs = [(n, m) for n, m in a if n is not None]
    reading = _double_reading(mode, sl.current)
    blocks = [table(["Left", "Taken", "Rate"], band_rows(pairs))]
    rows, other, other_darts = _double_rows(reading)
    if rows:
        blocks.append(dict(table(DOUBLE_COLS, rows), wide=True,
                           widest=DOUBLE_COLS.index("Misses go"), grow=DOUBLE_GROW))
    if not reading.total.darts:
        blocks.append(note("No darts at a double in this window yet."))
    elif other:
        blocks.append(note("%d other double%s, %d dart%s: under %d darts each, too few for a "
                           "figure." % (other, "" if other == 1 else "s", other_darts,
                                        "" if other_darts == 1 else "s", tmiss.MIN_DARTS)))
    said = ("Left: each attempt by the number it started on, and how many you took out. A double "
            "is hit when it took the checkout out. Miss: median distance of a missed dart from "
            "the double's edge. Misses go: in towards the bull, out off the board, wrong another "
            "number.")
    bull = _bull_darts(sl.current)
    if bull:
        said += (" Bull: %d dart%s on 50, which can include set-up darts, so no miss distance or "
                 "direction is given for it." % (bull, "" if bull == 1 else "s"))
    if reading.total.unmeasured:
        said += (" %d missed dart%s not measured (corrected, added by hand or without a resting "
                 "point): in the hit rate, not in the mm."
                 % (reading.total.unmeasured, "" if reading.total.unmeasured == 1 else "s"))
    bounced = sum(1 for t in all_throws(sl.current)
                  if t.get("bounce") and ctx_of(t).get("at_double"))
    if bounced:
        said += " %d bounce-out%s at a double not counted." % (bounced, "" if bounced == 1 else "s")
    blocks.append(note(said))
    return section("finishing", "Finishing", *blocks)


def checkout_pack(sl, ctx) -> list[dict]:
    mode = ctx.get("mode") or "checkout"
    return [_summary(sl, mode), _finishing(sl, mode)]
