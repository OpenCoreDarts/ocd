"""All Doubles: every dart at a double, from every mode that stamps one, on one page.

A dart is at a double by its own game's rule (`target_miss.double_aim`): the drills by the bed
they stamp (Bob's 27, Around the Clock · doubles, Checkout Routes, JDC's doubles part), the
finishing modes by `at_double` (X01 with a double out, Match 501, Checkout 121, Finishing 50), the
bull on 50 included. A finishing dart on 50 can be a set-up dart, so it counts for the hit rate
and never for the Bull's miss in mm; only the drills that aim at the bull measure that.

On top, the same darts by setting — the drills, the ladders, solo X01, a match on this board, an
online match, and the match darts thrown while the opponent could check out next visit — then the
Targets card over all of them. The window counts games: a match is one, its legs together.
"""
from __future__ import annotations

from trainer.stats import target_miss as tm
from trainer.stats.packs.blocks import note, section, table
from trainer.stats.packs.targets import figures, targets_section
from trainer.stats.target_metrics import ctx_of

DRILLS = ("bobs_27", "around_the_clock", "checkout_routes", "jdc")

# (row name, which game it is from, which dart) — a dart is in every row whose tests it passes.
SETTINGS = (
    ("Double drills", lambda u: u.mode in DRILLS, None),
    ("Checkout ladders", lambda u: u.mode in tm.LADDERS, None),
    ("Solo X01", lambda u: u.mode == "x01" and not u.party, None),
    ("Party 501", lambda u: u.party, None),
    ("Match 501 · local", lambda u: u.mode == "match501" and not u.online, None),
    ("Match 501 · online", lambda u: u.mode == "match501" and u.online, None),
    ("Under pressure", lambda u: u.mode == "match501", lambda t: ctx_of(t).get("pressure") is True),
)
COLS = ["Setting", "Darts", "Hit %", "Miss"]


def _reading(units, dart_ok=None) -> tm.Reading:
    throws, games, modes, variants = [], [], [], []
    for u in units:
        for t in u.throws:
            if dart_ok is not None and not dart_ok(t):
                continue
            throws.append(t)
            games.append(u.key)
            modes.append(u.mode)
            variants.append(u.variant)
    return tm.read(tm.POOLED_DOUBLES, throws, None, games, modes, variants)


def context_rows(units) -> list:
    rows = []
    for name, unit_ok, dart_ok in SETTINGS:
        total = _reading([u for u in units if unit_ok(u)], dart_ok).total
        if not total.darts:
            continue
        hit, miss, _go = figures(name, total)
        misses = len(total.miss_mm)
        # The plain table's number columns are narrow: the count under the mm is "of N".
        miss = dict(miss, sub="of %d" % misses if misses else None)
        rows.append([name, str(total.darts), hit, miss])
    return rows


def doubles_pack(sl, ctx) -> list[dict]:
    rows = context_rows(sl.current)
    blocks = []
    if rows:
        # The plain table: its first column takes the room, so "Match 501 · online" stays one
        # line on the tablet (the wide table's first column is sized for "D16").
        blocks.append(table(COLS, rows))
    else:
        blocks.append(note("No darts at a double in this window yet."))
    said = ("%d game%s in this window · %d all time. A match counts as one game. Under pressure: "
            "darts at a double in a match while the opponent could check out next visit; they "
            "are in their Match 501 row too. Darts on 50 in X01 and the ladders count for the "
            "hit rate, not for the Bull's miss: they can be set-up darts."
            % (len(sl.current), "" if len(sl.current) == 1 else "s", len(sl.career)))
    blocks.append(note(said))
    secs = [section("context", "By setting", *blocks)]
    targets = targets_section(sl, tm.POOLED_DOUBLES, None)
    if targets is not None:
        secs.append(targets)
    return secs
