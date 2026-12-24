"""Which treble(s) a player SCORES at, read from where their scoring darts landed.

The plausibility layer that `trainer/games/intent.py` leaves room for: the game stamps every
scoring-phase dart `intent_rule = {"label": "T20", "source": "default"}` because it cannot know
the player's treble, and that record is immutable. This module re-reads the aim ON READ — it
never rewrites a stored row, and it never touches `at_double` / `double_target` (the finish
phase keeps its stamped aim).

A player has ONE or TWO home trebles ("some people use T20 and T19
dynamically in one setup even" — the classic switch when the 20 bed is blocked, within a leg or
a visit). More than two clear homes, or homes that cannot be told from scatter, is "aim not
clear". There is deliberately no player setting: the aim follows the selected window.

Pure, no I/O.
"""
from __future__ import annotations

import math

from calibration.board_model import (SECTOR_ORDER, TRIPLE_INNER_MM, TRIPLE_OUTER_MM,
                                     sector_at)

# A dart this close to the middle has no meaningful direction: it counts in the total, votes nowhere.
BULL_ZONE_MM = 30.0
# A wedge is a sector and its two neighbours: everything within ±27° of the sector's middle.
WEDGE_HALF_DEG = 27.0
# Fewer placed scoring darts than this and the aim is not read at all (a 5-leg 501 window has ~50-60).
MIN_DARTS = 30
# The home wedge(s) must hold this share of ALL placed scoring darts: 3x the 15% an even scatter
# puts in any three-sector wedge. Not tuned to any one player (design note).
MIN_SHARE = 0.45
# A second home must hold this share of the scoring darts — the 15% an even scatter puts in a
# wedge is the floor, so a beginner's leftovers never make one — and at least this many darts.
SECOND_SHARE = 0.15
SECOND_MIN_DARTS = 10
# With two homes, the bigger one must still stand out on its own: twice the even-scatter 15%.
# Two scatter wedges of ~0.23 each could otherwise add up to MIN_SHARE (4 % of 60-dart scatter
# windows did, before this floor).
FIRST_OF_TWO_SHARE = 0.30
# The near-tie PRIOR: a higher-numbered neighbour of the sector the group is centred on, holding at
# least this share of that sector's darts, is the aim (a low T14 lands in 11) ...
TIE_RATIO = 0.6
# ... but only when the group is NOT centred on its sector: the group's circular mean must lean at
# least this far (of the 9° to the wire) towards that higher neighbour. A group centred on T3, T6,
# T7 or T1 is that treble, however wide (a T3 group at σ 25 mm read T17).
LEAN_DEG = 6.0
# A centre leaning towards a higher neighbour by LEAN_UNSURE_DEG up to LEAN_DEG is neither reading
# safely: "aim not clear" (between the two trebles), never a guess. Under it the group is centred
# on its sector and that sector is the home.
LEAN_UNSURE_DEG = 4.0
# The group's centre is the circular mean of the darts within this many degrees of it, the window
# moving with the mean (a window fixed on a sector's middle pulls the mean towards it). The values
# above come from seeded sweeps of the aiming windows.
MEAN_WINDOW_DEG = 45.0
# A dart further than this from every home treble's centre is not forced onto a target: it is a
# wild dart, counted and named, but in no home's offset, grouping or rate. 110 mm is just past the
# bull as seen from the treble (a treble centre is 103 mm from the bull). Two homes are at least
# HOMES_APART sectors apart (centres >= 121 mm apart), so no home's reach covers another home.
HOMES_APART = 4
ATTRIB_MM = 110.0

TREBLE_MID_MM = (TRIPLE_INNER_MM + TRIPLE_OUTER_MM) / 2.0


def _index(n: int) -> int:
    return SECTOR_ORDER.index(n)


def sector_angle(n: int) -> float:
    """Degrees, board frame (x right, y up, 20 at +90°, clockwise order)."""
    return 90.0 - 18.0 * _index(n)


def treble_centre(n: int) -> tuple[float, float]:
    a = math.radians(sector_angle(n))
    return (round(TREBLE_MID_MM * math.cos(a), 1), round(TREBLE_MID_MM * math.sin(a), 1))


def _neighbours(n: int) -> tuple[int, int]:
    i = _index(n)
    return SECTOR_ORDER[(i - 1) % 20], SECTOR_ORDER[(i + 1) % 20]


def _apart(a: int, b: int) -> int:
    k = abs(_index(a) - _index(b))
    return min(k, 20 - k)


def _angdiff(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def scoring_darts(throws) -> list:
    """Darts the GAME said were scoring darts (`intent_rule.source == "default"`). Finish-phase
    darts keep their stamped aim: a dart that strays into T20 on a checkout is not a T20 attempt."""
    out = []
    for t in throws:
        ir = (t.get("context") or {}).get("intent_rule") or {}
        if ir.get("source") == "default":
            out.append(t)
    return out


def placed(throws) -> list:
    return [t for t in throws if t.get("x_mm") is not None and t.get("y_mm") is not None]


def _xy(t) -> tuple[float, float]:
    return float(t["x_mm"]), float(t["y_mm"])


def _label(n: int | None) -> str | None:
    return None if n is None else "T%d" % n


def _prep(darts) -> list:
    """Each placed dart once: (dart, x, y, sector or None, cos, sin, angle°). The angle and the sector are
    computed ONCE per dart (a career window on a Pi holds tens of thousands); a dart inside
    BULL_ZONE_MM has no direction and no sector here."""
    out = []
    for t in darts:
        x, y = _xy(t)
        r = math.hypot(x, y)
        if r >= BULL_ZONE_MM:
            out.append((t, x, y, sector_at(x, y), x / r, y / r, math.degrees(math.atan2(y, x))))
        else:
            out.append((t, x, y, None, 0.0, 0.0, 0.0))
    return out


def _beyond(pd, n: int) -> list:
    """The prepared darts further than ATTRIB_MM from treble `n`'s centre."""
    cx, cy = treble_centre(n)
    lim = ATTRIB_MM * ATTRIB_MM
    return [p for p in pd if (p[1] - cx) ** 2 + (p[2] - cy) ** 2 > lim]


def _bins(pd) -> tuple[dict, dict, dict]:
    """Per-sector dart count and summed unit vectors. A wedge (a sector and its two neighbours,
    ±27°) is the sum of three bins."""
    cnt = {s: 0 for s in SECTOR_ORDER}
    cs = {s: 0.0 for s in SECTOR_ORDER}
    sn = {s: 0.0 for s in SECTOR_ORDER}
    for _t, _x, _y, sec, c, si, _a in pd:
        if sec is not None and sec in cnt:
            cnt[sec] += 1
            cs[sec] += c
            sn[sec] += si
    return cnt, cs, sn


def _members(n: int) -> tuple[int, int, int]:
    return (n,) + _neighbours(n)


def _sector_nearest(angle_deg: float) -> int:
    return SECTOR_ORDER[int(round((90.0 - angle_deg) / 18.0)) % 20]


def _home_in(pd, allowed) -> tuple[int, int, tuple[int, int] | None] | None:
    """(treble, darts in its wedge) among `allowed` sectors, or None when no allowed wedge holds a
    dart. The home is the sector the group is CENTRED on (the circular mean of the wedge's darts),
    with the near-tie prior applied only when that centre leans towards a higher-numbered
    neighbour (see LEAN_DEG). The third value is (centre, neighbour) when the lean is in the band
    where neither reading is safe (LEAN_UNSURE_DEG..LEAN_DEG), else None."""
    cnt, cs, sn = _bins(pd)

    def wedge(s):
        return sum(cnt[m] for m in _members(s))

    if not allowed or max(wedge(s) for s in allowed) == 0:
        return None
    region = max(allowed, key=lambda s: (wedge(s), s))
    # The group's centre: a circular mean over a ±MEAN_WINDOW_DEG window that moves WITH the mean
    # (a window fixed on a sector's middle would pull the mean towards that middle).
    mean = sector_angle(region)
    angles = [(c, si, a) for _t, _x, _y, sec, c, si, a in pd if sec is not None]
    for _ in range(6):
        sc = ss = 0.0
        for c, si, a in angles:
            if _angdiff(a, mean) <= MEAN_WINDOW_DEG:
                sc += c
                ss += si
        if sc == 0.0 and ss == 0.0:
            break
        new = math.degrees(math.atan2(ss, sc))
        if _angdiff(new, mean) < 0.05:
            mean = new
            break
        mean = new
    centre = _sector_nearest(mean)
    if centre not in allowed:
        centre = region
    lean = (mean - sector_angle(centre) + 180.0) % 360.0 - 180.0   # + = counter-clockwise
    ccw, cw = _neighbours(centre)            # SECTOR_ORDER[i-1] is +18°, [i+1] is -18°
    side = ccw if lean > 0 else cw
    home, between = centre, None
    if side > centre and side in allowed and cnt[side] >= TIE_RATIO * cnt[centre]:
        if abs(lean) >= LEAN_DEG:
            home = side
        elif abs(lean) >= LEAN_UNSURE_DEG:
            between = (centre, side)
    return home, wedge(home), between


def _unclear(reason: str, n: int, needs: str, best=None, share=None) -> dict:
    return {"status": "unclear", "reason": reason, "of": n, "best_label": _label(best),
            "share": share, "inferred": True, "needs": needs}


def _between(n: int, pair: tuple[int, int]) -> dict:
    lo, hi = sorted(pair)
    return _unclear("between", n, "Aim not clear yet: your scoring darts sit between treble %d "
                    "and treble %d — more darts will tell which one you aim at." % (lo, hi),
                    best=pair[1])


def _recentre(pl, h1: int, h2: int, far, between):
    """Which treble the second group is centred on, read from the darts NEARER it than the first
    home (the bisector between the two centres), not from the darts beyond ATTRIB_MM of the first.

    `_beyond` is right for telling THAT a second group exists (the first home's own spill cannot
    make one), but wrong for telling WHERE it is: T14 is 121 mm from T20 and the 110 mm circle cut
    off the upper half of a T14 group, so the rest leaned into the 11 and read T11
    (a left-hander at T14: 36 of 50 simulated runs read T11, 2 read T14). Re-read on the
    nearer-than-h1 darts until it settles (one pass in practice, three at most)."""
    c1x, c1y = treble_centre(h1)
    first = h2
    for _ in range(3):
        c2x, c2y = treble_centre(h2)
        side = [p for p in pl
                if (p[1] - c2x) ** 2 + (p[2] - c2y) ** 2 < (p[1] - c1x) ** 2 + (p[2] - c1y) ** 2]
        again = _home_in(side, far)
        if again is None or again[0] == h2 or _apart(again[0], h1) < HOMES_APART:
            break
        h2, _c, moved_between = again
    # The lean verdict ("between two trebles") is the re-centred read's only when the home moved;
    # otherwise the detection's own stands (a scatter must still end as "spread", not "between").
    return h2, (moved_between if h2 != first else between)


def read_aim(darts) -> dict:
    """The home treble(s) for a set of scoring darts, or why they are not clear.

    `darts` are scoring darts (see `scoring_darts`); only placed ones vote. Clear:
    {"status": "clear", "homes": [{"number", "label", "x", "y", "darts", "share"}, ...] (one or
    two, biggest first), "number"/"label" (the biggest home), "of", "inferred": True}.
    Unclear: {"status": "unclear", "reason": "few"|"spread"|"many"|"between", "of", "best_label", "share",
    "needs", "inferred": True}."""
    pl = _prep(placed(darts))
    n = len(pl)
    if n < MIN_DARTS:
        return _unclear("few", n, "Aim not clear yet: it is read from %d scoring darts with a "
                        "resting point, and there are %d so far." % (MIN_DARTS, n))

    first = _home_in(pl, SECTOR_ORDER)
    if first is None:
        return _unclear("spread", n, "Aim not clear yet: your scoring darts sit around the bull, "
                        "not at a treble.")
    h1, c1, between = first
    if between is not None:
        return _between(n, between)
    # A second home is read from the darts the first home cannot account for (further than
    # ATTRIB_MM from its centre — a wide group's spill into the next wedge is not a second home),
    # at least HOMES_APART sectors away.
    rest = _beyond(pl, h1)
    far = [s for s in SECTOR_ORDER if _apart(s, h1) >= HOMES_APART]
    second = _home_in(rest, far)
    homes = [(h1, c1)]
    if second is not None and _apart(second[0], h1) >= HOMES_APART:
        h2, c2, between2 = second
        if c2 >= SECOND_MIN_DARTS and c2 / n >= SECOND_SHARE:
            h2, between2 = _recentre(pl, h1, h2, far, between2)
            if between2 is not None:
                return _between(n, between2)
            homes.append((h2, c2))
            # A third clear home is beyond what can be told from scatter.
            rest2 = _beyond(rest, h2)
            far2 = [s for s in far if _apart(s, h2) >= HOMES_APART]
            third = _home_in(rest2, far2)
            if third is not None and third[1] >= SECOND_MIN_DARTS and third[1] / n >= SECOND_SHARE:
                return _unclear("many", n, "Aim not clear yet: your scoring darts gather at more "
                                "than two trebles (treble %d, treble %d, treble %d)."
                                % (h1, h2, third[0]), best=h1, share=round(c1 / n, 2))

    total = sum(c for _h, c in homes)
    if total / n < MIN_SHARE or (len(homes) == 2 and c1 / n < FIRST_OF_TWO_SHARE):
        return _unclear("spread", n, "Aim not clear yet: no treble's area holds %d%% of your "
                        "scoring darts (closest: treble %d, %d%% of %d)."
                        % (round(100 * MIN_SHARE), h1, round(100.0 * c1 / n), n),
                        best=h1, share=round(c1 / n, 2))

    homes.sort(key=lambda hc: (-hc[1], -hc[0]))
    out = []
    for h, c in homes:
        x, y = treble_centre(h)
        out.append({"number": h, "label": _label(h), "x": x, "y": y, "darts": c,
                    "share": round(c / n, 2)})
    return {"status": "clear", "homes": out, "number": out[0]["number"], "label": out[0]["label"],
            "of": n, "inferred": True}


def attribute(darts, aim: dict) -> dict:
    """Each scoring dart to the home treble it was plausibly thrown at: the nearest home centre,
    within ATTRIB_MM. Returns {"by_home": {number: [darts]}, "wild": [...], "unplaced": [...]}.
    A wild dart is never forced onto a target; a bounce has no resting point to attribute."""
    out: dict = {"by_home": {}, "wild": [], "unplaced": []}
    if aim.get("status") != "clear":
        return out
    homes = aim["homes"]
    for h in homes:
        out["by_home"][h["number"]] = []
    for t in darts:
        if t.get("x_mm") is None or t.get("y_mm") is None:
            out["unplaced"].append(t)
            continue
        x, y = _xy(t)
        best = min(homes, key=lambda h: math.hypot(x - h["x"], y - h["y"]))
        if math.hypot(x - best["x"], y - best["y"]) <= ATTRIB_MM:
            out["by_home"][best["number"]].append(t)
        else:
            out["wild"].append(t)
    return out


def treble_hits(darts, number: int) -> int:
    return sum(1 for t in darts if t.get("ring") == "triple" and t.get("sector") == number)


def home_rates(darts, aim: dict, att: dict | None = None) -> dict:
    """{number: hit rate %} — darts in that treble over the darts attributed to that home."""
    att = attribute(darts, aim) if att is None else att
    out = {}
    for h, ds in att["by_home"].items():
        out[h] = round(100.0 * treble_hits(ds, h) / len(ds), 1) if ds else None
    return out


def group_stats(darts, aim: dict, att: dict | None = None) -> dict:
    """Offsets and grouping, each dart against ITS OWN home treble.

    Per home: the centroid of its attributed darts, the signed offset of that centroid from the
    treble centre, and its grouping (mean distance from that centroid). `grouping` overall is the
    spread around the aim: every attributed dart's distance from its own home's centroid,
    averaged — never the spread around one fixed centre."""
    att = attribute(darts, aim) if att is None else att
    per = []
    dists: list[float] = []
    for h in aim.get("homes", []):
        ds = att["by_home"].get(h["number"]) or []
        if not ds:
            continue
        cx = sum(_xy(t)[0] for t in ds) / len(ds)
        cy = sum(_xy(t)[1] for t in ds) / len(ds)
        d = [math.hypot(_xy(t)[0] - cx, _xy(t)[1] - cy) for t in ds]
        dists.extend(d)
        dx, dy = cx - h["x"], cy - h["y"]
        per.append({"number": h["number"], "label": h["label"], "counted": len(ds),
                    "centroid": {"x": round(cx, 1), "y": round(cy, 1)},
                    "target": {"x": h["x"], "y": h["y"]},
                    "offset": {"dx": round(dx, 1), "dy": round(dy, 1)},
                    "distance_mm": round(math.hypot(dx, dy), 1),
                    "radius_mm": round(sum(d) / len(d), 1)})
    return {"homes": per, "grouping": round(sum(dists) / len(dists), 1) if dists else None,
            "wild": len(att["wild"]), "unplaced": len(att["unplaced"])}
