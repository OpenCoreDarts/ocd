"""The 501 pack — the deep one.

`ctx["pooled"]` is true for the "All X01" entry. Three stats are then OMITTED,
never silently zeroed: First 9, Darts per leg, Best leg. All three depend on the
start score — a 301 leg is in its finish phase by dart six, so its "first 9" is
not measuring scoring power at all. The route reports them in `suppressed` so
the UI can say why.
"""
from __future__ import annotations

import statistics
from collections import defaultdict

from trainer.games.finish import checkout_route
from trainer.stats.packs.blocks import (
    all_throws, board, histogram, note, section, table, tile, tiles, trend_of,
    windowed)
from trainer.stats.scoring_aim import (attribute, group_stats, home_rates, read_aim,
                                       scoring_darts)
from trainer.stats.packs.grouping import measured_groups, not_measured_words
from trainer.stats.x01_metrics import (
    busted_visits, checked_out, checkout_pct, first9, high_finish, live,
    visit_points, visit_totals)

BANDS = (0, 20, 40, 60, 80, 100, 140, 180)
# A row labelled "N+" counts visits of N OR MORE ("140+ means 140+,
# that of course includes 180"); the histogram (BANDS) stays one bin per visit.
_BAND_ROWS = (("180", 180, None), ("140+", 140, None), ("100+", 100, None),
              ("60+", 60, None), ("under 40", 0, 40))
# "100+" is 100 or more here too, so the band below it ends at 99.
_CO_BANDS = (("2-40", 2, 40), ("41-60", 41, 60), ("61-99", 61, 99),
             ("100+", 100, 10_000))


def _avg(units):
    """Points over darts, every leg read on its own. A visit is known by its `round_idx`, and
    those repeat across games: over a pooled list a bust in one game zeroed the same-numbered
    visit of every other game (All X01 over 100 legs read 14.9 for a 36.7 player, and 11.1 for
    36.6)."""
    darts = sum(len(live(u.throws)) for u in units)
    if not darts:
        return None
    return round(sum(visit_points(live(u.throws)) for u in units) / darts * 3, 1)


def _high_finish(units):
    """The best checkout, read leg by leg: `high_finish` finds a visit by its `round_idx`, and
    those repeat across games, so over a pooled list it added visits of different games together
    (All X01 once read "high checkout 975")."""
    vals = [v for v in (high_finish(u.throws) for u in units) if v is not None]
    return max(vals) if vals else None


def _first9(units):
    vals = [first9(u.throws) for u in units]
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 1) if vals else None


def _checkout(units):
    pct, _hit, _at = checkout_pct(all_throws(units))
    return pct


def _checkout_counts(units):
    _pct, hit, at = checkout_pct(all_throws(units))
    return hit, at


def _won_leg_darts(units) -> list[int]:
    """Darts in each leg THIS player took out. A lost match leg is complete (window.py) but holds
    only the darts thrown before the opponent finished: 9 of them against a 12-darter is not a
    9-dart leg, and it must not lower Darts / leg either (same rule as the recap's fastest_leg).
    Nor does a leg a pair shares: this player threw about half of its darts."""
    return [len(live(u.throws)) for u in units
            if u.throws and not u.shared
            and any(checked_out(t.get("context") or {}) for t in u.throws)]


def _darts_per_leg(units):
    counts = _won_leg_darts(units)
    return round(sum(counts) / len(counts), 1) if counts else None


def _best_leg(units):
    counts = _won_leg_darts(units)
    return min(counts) if counts else None


def _summary(sl, ctx) -> dict:
    pooled = bool(ctx.get("pooled"))
    avg_v, avg_t, avg_c = windowed(sl, _avg, "higher")
    co_v, co_t, co_c = windowed(sl, _checkout, "higher")
    hit, at = _checkout_counts(sl.current)

    items = [tile("3-dart avg", avg_v, "num1", avg_t, avg_c)]
    if not pooled:
        f9_v, f9_t, f9_c = windowed(sl, _first9, "higher")
        items.append(tile("First 9", f9_v, "num1", f9_t, f9_c))
    items.append(tile("Checkout", co_v, "pct1", co_t, co_c, sub="%d of %d" % (hit, at)))
    if not pooled:
        dpl_v, dpl_t, dpl_c = windowed(sl, _darts_per_leg, "lower")
        items.append(tile("Darts / leg", dpl_v, "num1", dpl_t, dpl_c))

    busts = sum(len(busted_visits(live(u.throws))) for u in sl.current)   # per leg, as _avg
    bits = []
    if not pooled:
        best = _best_leg(sl.current)
        if best is not None:
            bits.append("best leg %d darts" % best)
    hf = _high_finish(sl.current)
    if hf is not None:
        bits.append("high checkout %d" % hf)
    bits.append("%d bust%s" % (busts, "" if busts == 1 else "s"))
    return section("summary", "Summary", tiles(*items), note(" · ".join(bits)),
                   *(by_setting(sl.current) if pooled else []))


# All X01's By setting table: the same window split by where the legs were played.
# 501 double-out legs only: a 170 or 301 start, or a straight out, has another average by
# design — like with like, as All X01 hides First 9 and Darts / leg.
LIKE = "501_do"
SETTINGS = (
    ("Solo 501", lambda u: u.mode == "x01" and not u.party),
    ("Party 501", lambda u: u.party),
    ("Local H2H", lambda u: u.mode == "match501" and not u.online),
    ("Online match", lambda u: u.mode == "match501" and u.online),
)


def _pressure_pct(units):
    """Checkout % over the darts at a double thrown while the opponent could check out next visit
    (`context.pressure`, a two-player match only): (pct, hit, at)."""
    at = [t for t in live(all_throws(units))
          if (t.get("context") or {}).get("at_double") and (t.get("context") or {}).get("pressure") is True]
    hit = sum(1 for t in at if checked_out(t.get("context") or {}))
    return (round(100.0 * hit / len(at), 1) if at else None), hit, len(at)


def by_setting(units) -> list:
    """[table, note] when the window holds legs from two settings or more, else []."""
    groups = [(name, [u for u in units if u.variant == LIKE and ok(u)]) for name, ok in SETTINGS]
    left = sum(1 for u in units if u.variant != LIKE)
    groups = [(name, us) for name, us in groups if us]
    if len(groups) < 2:
        return []
    pressure = any(_pressure_pct(us)[2] for _n, us in groups)
    # Short heads and the count under each rate: the table's number columns are narrow.
    cols = ["Setting", "Legs", "Avg", "Checkout"] + (["Pressure"] if pressure else [])

    def rate(pct, hit, at):
        return {"v": None if pct is None else "%.1f%%" % pct, "sub": "%d/%d" % (hit, at),
                "tone": None}

    rows = []
    for name, us in groups:
        avg = _avg(us)
        row = [name, str(len(us)), None if avg is None else "%.1f" % avg,
               rate(*checkout_pct(all_throws(us)))]
        if pressure:
            row.append(rate(*_pressure_pct(us)) if name not in ("Solo 501", "Party 501") else None)
        rows.append(row)
    out = [table(cols, rows)]
    said = "501 double-out legs only, so the averages compare like with like"
    said += (": %d leg%s of another start or a straight out left out." % (left, "" if left == 1 else "s")
             if left else ".")
    said += " Avg: 3-dart average. Checkout: darts at a double that took the leg."
    if pressure:
        said += (" Pressure: the same, for the darts thrown while the opponent could check out "
                 "next visit (a two-player match).")
    out.append(note(said))
    return out


def _totals(units) -> list[int]:
    """Visit totals across a slice. Busted visits already contribute nothing."""
    out = []
    for u in units:
        out.extend(visit_totals(live(u.throws)))
    return out


def _bin_index(total: int) -> int:
    idx = 0
    for i, edge in enumerate(BANDS):
        if total >= edge:
            idx = i
    return idx


def _band_count(totals, lo, hi) -> int:
    return sum(1 for v in totals if v >= lo and (hi is None or v < hi))


def _scoring(sl, ctx) -> dict:
    cur = _totals(sl.current)
    prev = _totals(sl.previous) if sl.trend_ok else None
    # By time range the two sides are different lengths (a few days against a whole month): a
    # difference of visit COUNTS says nothing then, so the column stays empty.
    count_prev = None if sl.period else prev

    counts = [0] * len(BANDS)
    for v in cur:
        counts[_bin_index(v)] += 1
    peak = max(counts) if counts else 0
    bins = [{"label": str(edge), "count": counts[i], "hot": counts[i] == peak and peak > 0}
            for i, edge in enumerate(BANDS)]

    rows = []
    for label, lo, hi in _BAND_ROWS:
        n = _band_count(cur, lo, hi)
        if count_prev is None:
            delta = ""
        else:
            d = n - _band_count(count_prev, lo, hi)
            delta = "+%d" % d if d > 0 else str(d)
        rows.append([label, n, delta])

    spread = round(statistics.pstdev(cur), 1) if len(cur) >= 2 else None
    prev_spread = (round(statistics.pstdev(prev), 1)
                   if prev is not None and len(prev) >= 2 else None)
    best = max(cur) if cur else None

    return section(
        "scoring", "Scoring",
        histogram(bins, caption="%d visit%s in this window"
                  % (len(cur), "" if len(cur) == 1 else "s")),
        table(["Band", "Visits", "vs prev"], rows),
        tiles(
            tile("Best visit", best, "int"),
            tile("Spread", spread, "num1",
                 trend_of(spread, prev_spread, "lower") if prev_spread is not None else None),
        ),
    )


def parse_double(label) -> int | None:
    """'D16' -> 16. BULL has no sector — the anatomy split does not apply to it."""
    if not label or not isinstance(label, str) or not label.startswith("D"):
        return None
    try:
        return int(label[1:])
    except ValueError:
        return None


def _double_rows(units) -> list:
    by: dict[str, list] = defaultdict(list)
    for t in all_throws(units):
        ctx = t.get("context") or {}
        if not ctx.get("at_double"):
            continue
        target = ctx.get("double_target")
        if not target:
            continue
        by[str(target)].append(t)
    rows = []
    for target, darts in by.items():
        hit = sum(1 for t in darts if checked_out(t.get("context") or {}))
        rows.append((target, "%d/%d" % (hit, len(darts)),
                     round(100.0 * hit / len(darts), 1), len(darts)))
    rows.sort(key=lambda r: (-r[3], r[0]))
    return [list(r[:3]) for r in rows]


def _straight_out_finishes() -> frozenset:
    """Every score three darts can take out when any segment finishes (straight-out)."""
    one = {0, 25, 50} | {k * n for n in range(1, 21) for k in (1, 2, 3)}
    return frozenset(a + b + c for a in one for b in one for c in one) - {0}


_SO_FINISHES = _straight_out_finishes()


def _finishable(start: int, straight_out: bool) -> bool:
    """Could a visit that started on `start` have ended the leg? Double-out: a three-dart route
    exists (so the bogeys 159 162 163 165 166 168 169 and anything above 170 are out). Straight-
    out: three darts of any segment add up to it."""
    if straight_out:
        return start in _SO_FINISHES
    return checkout_route(start, 3) is not None


def _checkout_band_rows(units) -> list:
    """Every VISIT that started on a score it could have finished, by that score, and how many
    took the leg. A visit counts whether or not a dart reached a double: from 100 a missed T20
    is a ton-plus checkout not taken (player counting only visits that
    reached a double mostly repeated the Doubles table and read 100+ as far too easy)."""
    visits: dict[tuple, dict] = {}
    for u in units:
        so = str(u.variant or "").endswith("_so")
        for t in live(u.throws):
            ctx = t.get("context") or {}
            key = (u.key, t.get("round_idx"))
            v = visits.setdefault(key, {"start": None, "won": False, "so": so})
            if v["start"] is None and ctx.get("visit_start") is not None:
                v["start"] = ctx.get("visit_start")
            if checked_out(ctx):
                v["won"] = True
    pairs = []
    for v in visits.values():
        try:
            start = int(v["start"])
        except (TypeError, ValueError):
            continue                           # an unstamped visit: no claim either way
        if _finishable(start, v["so"]):
            pairs.append((start, v["won"]))
    return band_rows(pairs)


def band_rows(pairs) -> list:
    """["2-40", "taken/tries", rate %] per checkout band, from (score started on, taken) pairs —
    the table X01 and the checkout ladders share. Which tries count is the caller's rule."""
    rows = []
    for label, lo, hi in _CO_BANDS:
        band = [won for start, won in pairs if lo <= start <= hi]
        hit = sum(1 for w in band if w)
        rows.append([label, "%d/%d" % (hit, len(band)),
                     round(100.0 * hit / len(band), 1) if band else None])
    return rows


def _finishing(sl, ctx) -> dict:
    hf = _high_finish(sl.current)
    hf_career = _high_finish(sl.career)
    return section(
        "finishing", "Finishing",
        table(["Double", "Hit", "Rate"], _double_rows(sl.current)),
        table(["Left", "Taken", "Rate"], _checkout_band_rows(sl.current)),
        tiles(tile("High checkout", hf, "int", career=hf_career)),
        note("Double: a double you never threw at cannot show up here — the denominator "
             "is darts at a double, not legs played. Left: every visit that started on a "
             "score you could take out, whether or not a dart reached the double."),
    )


def _placed(throws) -> list:
    return [t for t in throws
            if t.get("x_mm") is not None and t.get("y_mm") is not None]


def miss_anatomy(units) -> list:
    """Per target double: how the MISSES failed — thin (single bed, same number),
    wide (a different number), off (not on the board). Bulls have no sector, so
    the split does not apply and they are excluded."""
    by: dict[str, list] = defaultdict(lambda: [0, 0, 0])
    for t in all_throws(units):
        ctx = t.get("context") or {}
        if not ctx.get("at_double") or checked_out(ctx):
            continue
        target = ctx.get("double_target")
        n = parse_double(target)
        if n is None or not isinstance(target, str):    # a parsed double is always a "D<n>" string
            continue
        ring, sector = t.get("ring"), t.get("sector")
        if ring == "miss":
            by[target][2] += 1
        elif sector == n:
            by[target][0] += 1
        else:
            by[target][1] += 1
    rows = [(target, v[0], v[1], v[2]) for target, v in by.items()]
    rows.sort(key=lambda r: (-(r[1] + r[2] + r[3]), r[0]))
    return [list(r) for r in rows]


def _pct(part, whole) -> int:
    return round(100.0 * part / whole) if whole else 0


def _home_words(homes) -> str:
    return " + ".join(h["label"] for h in homes)


def _accuracy(sl, ctx) -> dict:
    """The group against the player's OWN scoring treble(s), read from where their scoring darts
    landed (trainer/stats/scoring_aim.py): one home or two (T20 with T19 when the 20 is blocked),
    every dart measured against the home it was plausibly thrown at. Never a number against a
    target the darts do not support: an unclear aim shows the darts and says what it needs."""
    darts = scoring_darts(all_throws(sl.current))
    pts = [{"x": round(float(t["x_mm"]), 1), "y": round(float(t["y_mm"]), 1),
            "ring": t.get("ring") or "miss"} for t in _placed(darts)]
    aim = read_aim(darts)
    anatomy = miss_anatomy(sl.current)
    anatomy_tbl = table(["Missed", "Thin", "Wide", "Off"], anatomy) if anatomy else None
    bounce_note = "Bounces have no resting point and are not plotted."

    if aim["status"] != "clear":
        return section(
            "accuracy", "Accuracy",
            # aim["needs"] is printed where the offset sentence would be (the board block).
            board(pts, None, aim=aim),
            anatomy_tbl,
            note("The aim is read from where your scoring darts land. " + bounce_note),
        )

    att = attribute(darts, aim)                  # once: the counts and the rates share it
    g = group_stats(darts, aim, att)
    rates = home_rates(darts, aim, att)
    # Millimetres from camera readings only (packs/grouping.py, shared with Treble 20).
    mg = measured_groups(darts, aim, [h["number"] for h in g["homes"]])
    grouping, overlays, not_measured = mg["grouping"], mg["overlays"], mg["not_measured"]
    # A home's share is of ALL scoring darts with a resting point (wild ones included), the same
    # count the aim was read from — "% of scoring darts" says exactly that.
    placed_n = aim["of"]
    aim_out = {**aim, "counted": {h["label"]: h["counted"] for h in g["homes"]},
               "wild": g["wild"], "unplaced": g["unplaced"]}

    career_darts = scoring_darts(all_throws(sl.career))
    c_aim = read_aim(career_darts)
    c_rates = home_rates(career_darts, c_aim) if c_aim["status"] == "clear" else {}
    items = []
    for h in g["homes"]:
        bits = []
        if len(g["homes"]) > 1:
            bits.append("%d%% of scoring darts" % _pct(h["counted"], placed_n))
        career = c_rates.get(h["number"])
        if h["number"] not in c_rates:
            bits.append("career: aim %s" % _home_words(c_aim["homes"])
                        if c_aim["status"] == "clear" else "career: aim not clear")
        items.append(tile("Treble %d" % h["number"], rates.get(h["number"]), "pct1",
                          career=career, sub=" · ".join(bits) or None))
    items.append(tile("Grouping", grouping, "mm1"))

    if len(g["homes"]) == 1:
        h = g["homes"][0]
        said = ("Aim read from where your scoring darts landed: treble %d (%d%% of %d)."
                % (h["number"], round(100 * aim["homes"][0]["share"]), aim["of"]))
    else:
        said = ("Aim read from where your scoring darts landed: %s, each dart measured against "
                "its own treble." % " and ".join(
                    "treble %d (%d%%)" % (h["number"], _pct(h["counted"], placed_n))
                    for h in g["homes"]))
    if g["wild"]:
        said += (" %d dart%s far from %s left out."
                 % (g["wild"], "" if g["wild"] == 1 else "s",
                    "the treble is" if len(g["homes"]) == 1 else "both trebles are"))
    said += not_measured_words(not_measured)
    out = board(pts, overlays[0] if overlays else None, aim=aim_out)
    out["overlays"] = overlays
    return section(
        "accuracy", "Accuracy",
        out,
        tiles(*items),
        anatomy_tbl,
        note(said + " " + bounce_note),
    )


def x01_pack(sl, ctx) -> list[dict]:
    return [_summary(sl, ctx), _scoring(sl, ctx), _finishing(sl, ctx), _accuracy(sl, ctx)]
