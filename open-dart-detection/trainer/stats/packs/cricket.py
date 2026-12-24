"""Cricket: MPR is the discipline's 3-dart average."""
from __future__ import annotations

from collections import defaultdict

from trainer.stats.packs.blocks import (
    all_throws, board, note, scatter, section, table, tile, tiles, windowed)
from trainer.stats.x01_metrics import cricket_hit, live

_NUMBERS = (20, 19, 18, 17, 16, 15)
_MULT = {"single": 1, "double": 2, "triple": 3}


def marks_of(t: dict) -> int:
    """Marks this dart scored. Bull = 1, inner bull = 2, and the six numbers by ring."""
    if not cricket_hit(t):
        return 0
    ring = t.get("ring")
    if ring == "bull":
        return 2
    if ring == "25":
        return 1
    return _MULT.get(ring, 0)


def _mpr(units):
    marks = 0
    visits = set()
    for u in units:
        for t in live(u.throws):
            marks += marks_of(t)
            visits.add((u.key, t.get("round_idx")))
    return round(marks / len(visits), 2) if visits else None


def _per_number(units) -> list:
    by: dict[object, int] = defaultdict(int)
    for t in all_throws(units):
        m = marks_of(t)
        if not m:
            continue
        by["Bull" if t.get("ring") in ("bull", "25") else t.get("sector")] += m
    return [[str(k), by.get(k, 0)] for k in _NUMBERS] + [["Bull", by.get("Bull", 0)]]


def cricket_pack(sl, ctx) -> list[dict]:
    mpr_v, mpr_t, mpr_c = windowed(sl, _mpr, "higher")
    darts = len(all_throws(sl.current))
    return [
        section("summary", "Summary",
                tiles(tile("MPR", mpr_v, "num2", mpr_t, mpr_c),
                      tile("Played", len(sl.current), "int"),
                      tile("Darts", darts, "int")),
                note("MPR is marks per visit — Cricket's answer to the 3-dart average.")),
        section("targets", "Targets", table(["Number", "Marks"], _per_number(sl.current))),
        section("accuracy", "Accuracy", board(scatter(sl.current))),
    ]
