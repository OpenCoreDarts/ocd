"""Count-Up: the whole game is scoring, so the round score IS the stat."""
from __future__ import annotations

from collections import defaultdict

from trainer.games.base import points
from trainer.stats.packs.blocks import (
    all_throws, board, histogram, note, scatter, section, tile, tiles, trend_of, windowed)
from trainer.stats.scoring_aim import home_rates, read_aim
from trainer.stats.x01_metrics import live

_BINS = (0, 20, 40, 60, 80, 100, 140, 180)


def _rounds(units) -> list[int]:
    out = []
    for u in units:
        by: dict = defaultdict(int)
        for t in live(u.throws):
            by[t.get("round_idx")] += points(t["score"])
        out.extend(by.values())
    return out


def _per_round(units):
    r = _rounds(units)
    return round(sum(r) / len(r), 1) if r else None


def _treble_tiles(sl) -> list:
    """Count-Up is open scoring: there is no stamped aim at all, so the treble(s) are read from
    where the darts landed (stats/scoring_aim.py) — the old tile counted T20 for everyone, a T19
    thrower included. One tile per home treble; a trend or career figure only against the SAME
    treble."""
    darts = live(all_throws(sl.current))
    aim = read_aim(darts)
    if aim["status"] != "clear":
        return [tile("Treble", None, "pct1", sub="aim not clear yet")]
    rates = home_rates(darts, aim)

    def _rates(units):
        d = live(all_throws(units))
        a = read_aim(d)
        return a, (home_rates(d, a) if a["status"] == "clear" else {})

    p_rates = _rates(sl.previous)[1] if sl.trend_ok else {}
    c_aim, c_rates = _rates(sl.career)
    out = []
    for h in aim["homes"]:
        n = h["number"]
        rate = rates.get(n)
        trend = trend_of(rate, p_rates[n], "higher") if p_rates.get(n) is not None else None
        sub = None
        if n not in c_rates:
            sub = ("career: aim %s" % " + ".join(x["label"] for x in c_aim["homes"])
                   if c_aim["status"] == "clear" else "career: aim not clear")
        out.append(tile("Treble %d" % n, rate, "pct1", trend, c_rates.get(n), sub=sub))
    return out


def count_up_pack(sl, ctx) -> list[dict]:
    per_v, per_t, per_c = windowed(sl, _per_round, "higher")
    rounds = _rounds(sl.current)
    counts = [0] * len(_BINS)
    for v in rounds:
        idx = 0
        for i, edge in enumerate(_BINS):
            if v >= edge:
                idx = i
        counts[idx] += 1
    peak = max(counts) if counts else 0
    return [
        section("summary", "Summary",
                tiles(tile("Per round", per_v, "num1", per_t, per_c),
                      tile("Best round", max(rounds) if rounds else None, "int"),
                      *_treble_tiles(sl),
                      tile("Played", len(sl.current), "int")),
                note("Every dart counts here — the round score is the whole game.")),
        section("scoring", "Scoring",
                histogram([{"label": str(e), "count": counts[i],
                            "hot": counts[i] == peak and peak > 0}
                           for i, e in enumerate(_BINS)],
                          caption="%d round%s" % (len(rounds), "" if len(rounds) == 1 else "s"))),
        section("accuracy", "Accuracy", board(scatter(sl.current))),
    ]
