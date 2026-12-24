"""Where a group sits against its treble, in millimetres, from camera readings only.

One rule for every pack that draws a group (X01's Accuracy, Treble 20): millimetres come only from
a reading the player let stand (`target_miss.measured`, the Targets rule). A corrected or
hand-added dart's point is a finger's tap, and a restored one may be (restore carries no
late_add). Those darts still count for the aim, the hit rate and the shares; they are left out of
the centroid, the offset and the grouping. A home needs `MIN_MISSES` measured darts before it gets
a number: one camera dart among thirty taps would otherwise draw a confident centroid and a
0.0 mm grouping.
"""
from __future__ import annotations

from trainer.stats.scoring_aim import group_stats, treble_centre
from trainer.stats.target_miss import MIN_MISSES, measured


def fixed_aim(number: int, darts) -> dict:
    """A clear aim at one stamped treble — a drill that SAYS its target (Treble 20 at its
    configured number,: those stay drills at their own treble, never read)."""
    x, y = treble_centre(number)
    n = sum(1 for t in darts if t.get("x_mm") is not None and t.get("y_mm") is not None)
    home = {"number": number, "label": "T%d" % number, "x": x, "y": y, "darts": n, "share": 1.0}
    return {"status": "clear", "homes": [home], "number": number, "label": home["label"],
            "of": n, "inferred": False}


def measured_groups(darts, aim: dict, order=None) -> dict:
    """{"overlays", "grouping", "not_measured"} for these darts against `aim`'s home(s).

    `overlays`: one per home with `MIN_MISSES` measured darts, in `order` (home numbers; default
    the aim's own order). `grouping`: the measured darts' spread round their own home's centroid,
    weighted by each home's count, None when no home has enough. `not_measured`: placed darts
    that are not a reading — they count for the rates, not for the mm."""
    meas = [t for t in darts if measured(t)]
    g_mm = group_stats(meas, aim)
    mm_of = {h["number"]: h for h in g_mm["homes"] if h["counted"] >= MIN_MISSES}
    mm_n = sum(h["counted"] for h in mm_of.values())
    grouping = (round(sum(h["radius_mm"] * h["counted"] for h in mm_of.values()) / mm_n, 1)
                if mm_n else None)
    order = order if order is not None else [h["number"] for h in aim.get("homes", [])]
    overlays = [{"centroid": m["centroid"], "target": m["target"], "target_label": m["label"],
                 "offset": m["offset"], "distance_mm": m["distance_mm"],
                 "radius_mm": m["radius_mm"]}
                for m in (mm_of.get(n) for n in order) if m is not None]
    not_measured = sum(1 for t in darts if t.get("x_mm") is not None and not measured(t))
    return {"overlays": overlays, "grouping": grouping, "not_measured": not_measured}


def not_measured_words(n: int) -> str:
    """The sentence under a group that names the darts left out of the mm."""
    if not n:
        return ""
    return (" %d corrected, hand-added or restored dart%s count%s for the hit rate, not for the mm."
            % (n, "" if n == 1 else "s", "s" if n == 1 else ""))
