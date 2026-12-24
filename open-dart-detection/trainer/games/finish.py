"""Checkout suggestion — "what should I throw to finish?"

Feeds the shaded dart slots in the UI: before you throw, the three slots show the route out (T20 ·
T20 · BULL for 170); as you throw, real darts overwrite the suggestions and the rest recompute from
what's actually left.

Searched, not tabulated. A 170-row table is 170 chances to typo a number that then quietly tells
someone to throw at a double that doesn't finish. The search is exhaustive over the legal darts, so
whatever it returns provably adds up and provably ends on a double.

Three player styles: d20 (common), d16 (cascade), aggressive
(today's solver: double-as-setup allowed). Missing/unknown → d20.
"""
from __future__ import annotations

from functools import lru_cache

STYLES = ("d20", "d16", "aggressive")
BOGEY = frozenset({169, 168, 166, 165, 163, 162, 159})

# The finishing double, in the order a player would rather be left on.
# Aggressive / historical default: D20 sits on the "power path" (miss thin -> D10 -> D5).
_DOUBLE_PREF_AGG = [20, 16, 8, 4, 2, 10, 12, 18, 14, 6, 19, 17, 15, 13, 11, 9, 7, 5, 3, 1]
# D20 (common): D20 family first in *spirit* via the T20-leave rule; the list still prefers
# D16 over D10 as a finishing double so 62 is T10·D16 not T14·D10.
_DOUBLE_PREF_D20 = list(_DOUBLE_PREF_AGG)
# D16 (cascade): the 16-family halves before anything else.
_DOUBLE_PREF_D16 = [16, 8, 4, 2, 20, 10, 12, 18, 14, 6, 19, 17, 15, 13, 11, 9, 7, 5, 3, 1]

_D20_FAMILY = frozenset({20, 10, 5})

# First-dart preference when three darts are needed: set up the biggest number you can still finish.
_SETUP_T = [("T", n) for n in range(20, 0, -1)]
_SETUP_REST = [("BULL", 0), ("S", 25)] + [("S", n) for n in range(20, 0, -1)]
_SETUP_AGG = _SETUP_T + [("BULL", 0), ("D", 20), ("S", 25)] + [("S", n) for n in range(20, 0, -1)]
_SETUP_CLEAN = _SETUP_T + _SETUP_REST   # no double as the first of three

# Preferred leftover for a leave (next visit). Family doubles first, then other even finishes.
_LEAVE_D20 = (40, 32, 16, 20, 24, 36, 8, 60, 80, 100, 50, 4, 12, 18, 64, 48, 56, 72, 2, 10)
_LEAVE_D16 = (32, 40, 16, 24, 8, 36, 64, 48, 56, 4, 20, 80, 96, 100, 50, 12, 18, 60, 2, 10)


def _norm_style(style: str | None) -> str:
    s = (style or "d20").strip().lower()
    return s if s in STYLES else "d20"


def _value(kind: str, n: int) -> int:
    return 50 if kind == "BULL" else 25 if (kind == "S" and n == 25) else {"S": 1, "D": 2, "T": 3}[kind] * n


def _label(kind: str, n: int) -> str:
    return "BULL" if kind == "BULL" else "25" if (kind == "S" and n == 25) else "%s%d" % (kind, n)


def _dart_of_value(v: int, allow_double: bool, allow_bull: bool = True) -> str | None:
    """One legal dart worth exactly v — single first (easiest), then treble, then double.
    Returns None if no single dart is worth v (e.g. 23, 29, 31...)."""
    if 1 <= v <= 20:
        return "S%d" % v
    if v == 25:
        return "25"
    if allow_bull and v == 50:
        return "BULL"
    if v % 3 == 0 and 1 <= v // 3 <= 20:
        return "T%d" % (v // 3)
    if allow_double and v % 2 == 0 and 1 <= v // 2 <= 20:
        return "D%d" % (v // 2)
    return None


def _pref(style: str) -> list[int]:
    if style == "d16":
        return _DOUBLE_PREF_D16
    if style == "aggressive":
        return _DOUBLE_PREF_AGG
    return _DOUBLE_PREF_D20


def _allow_double_setup(style: str) -> bool:
    return style == "aggressive"


def _finish_two(rest: int, style: str) -> list[str] | None:
    """rest in exactly 2 darts, the last a double.

    A number-single setup (S1–S20) always beats a treble/25/double, even onto a
    less-preferred double: D16 people do not T7·D16 a 53 when S13·D20 exists.
    Among singles the style's double order still wins (52 = S20·D16). A treble
    is only considered when no single two-dart exists (80 = T16·D16).
    """
    allow = _allow_double_setup(style)
    for d in _pref(style):
        first = rest - 2 * d
        if 1 <= first <= 20:
            return ["S%d" % first, "D%d" % d]
    # BULL as the *setup* dart is a last resort (54 = BULL·D2 is legal and stupid).
    for d in _pref(style):
        first = rest - 2 * d
        lab = _dart_of_value(first, allow, allow_bull=False) if first > 0 else None
        if lab:
            return [lab, "D%d" % d]
    if not allow:
        for d in _pref(style):
            first = rest - 2 * d
            lab = _dart_of_value(first, True, allow_bull=False) if first > 0 else None
            if lab:
                return [lab, "D%d" % d]
    first = rest - 50
    lab = _dart_of_value(first, allow, allow_bull=False) if first > 0 else None
    if lab:
        return [lab, "BULL"]
    if not allow:
        lab = _dart_of_value(first, True, allow_bull=False) if first > 0 else None
        if lab:
            return [lab, "BULL"]
    return None


def _t20_family_two(rest: int) -> list[str] | None:
    """D20 style: T20 or S20 leaving a D20-family double (80 = T20·D10, not T16·D16)."""
    for kind, v in (("T", 60), ("S", 20)):
        leave = rest - v
        if leave > 0 and leave % 2 == 0:
            d = leave // 2
            if d in _D20_FAMILY:
                return ["%s20" % kind, "D%d" % d]
    return None


# Scoring-bed starts, narrowed: an explicit table, not a rule — a general "start on
# the scoring bed" rule costs weaker players visits on most scores; these are the scores where
# three independent checks agree. Three darts in hand: where the shortest route starts on a small
# treble, start on T19/T20 instead, so the usual miss (the single) still leaves a two-dart finish
# (S19 on 79 leaves 60 = S20 · D20, where S13 left 66). Two darts in hand never change.
_SCORING_BED_THREE = {
    73: ("T19", "D8"), 76: ("T20", "D8"), 77: ("T19", "D10"), 79: ("T19", "D11"), 88: ("T20", "D14"),
}
_SCORING_BED_THREE_D16 = {80: ("T20", "D10")}        # D16 only: S20 leaves 60, S16 left 64
# One dart left, no checkout: the same idea for a setup.
_SCORING_BED_ONE = {73: "T19", 76: "T20", 77: "T19", 79: "T19", 95: "T19", 98: "T20", 99: "T19"}


def _miss_value(kind: str, n: int) -> int | None:
    """Points scored when aiming at (kind, n) and missing into the big bed of the same target.

    Treble/double → single of the same wedge; inner bull → outer bull (25); outer bull → inner
    bull (50). Plain singles (S1–S20) are already the big bed and have no single-miss fallback."""
    if kind in ("T", "D"):
        return n
    if kind == "BULL":
        return 25
    if kind == "S" and n == 25:
        return 50
    return None


@lru_cache(maxsize=8192)
def _checkout_route_cached(remaining: int, darts_left: int = 3, style: str = "d20") -> list[str] | None:
    """The darts to finish `remaining` within `darts_left`, ending on a double. None if it can't be
    done (>170, or 1 left, or not enough darts) — visit_suggestion then offers a leave rather than
    a lie."""
    style = _norm_style(style)
    if remaining < 2 or remaining > 170 or darts_left < 1:
        return None

    if darts_left >= 1:                                 # one dart: it must BE the double
        if remaining == 50:
            return ["BULL"]
        if remaining % 2 == 0 and 1 <= remaining // 2 <= 20:
            return ["D%d" % (remaining // 2)]

    if darts_left >= 3:
        b = _SCORING_BED_THREE.get(remaining) or (
            _SCORING_BED_THREE_D16.get(remaining) if style == "d16" else None)
        if b:
            return list(b)

    if darts_left >= 2:
        if style == "d20":
            r = _t20_family_two(remaining)
            if r:
                return r
        r = _finish_two(remaining, style)
        if r:
            return r

    if darts_left >= 3:
        setup = _SETUP_AGG if style == "aggressive" else _SETUP_CLEAN
        # Pass 1: single-miss safety. A treble (or bull) whose miss into the single bed kills the
        # 2-dart finish is a trap when another first dart keeps it alive: on 119, T20 -> S20 leaves
        # 99 (impossible in 2), whereas T19 -> S19 leaves 100 (T20·D20). Same class: 122, 123, 125,
        # 126, 128, 129 (T19/T18) and 132, 135 (BULL -> 25 leaves 107/110).
        for safe_only in (True, False):
            for kind, n in setup:
                v = _value(kind, n)
                if v >= remaining:
                    continue
                rest = remaining - v
                if rest < 2:
                    continue
                two = _checkout_route_cached(rest, 2, style=style)
                if not (two and len(two) <= 2):
                    continue
                if safe_only:
                    mv = _miss_value(kind, n)
                    if mv is not None:
                        mrest = remaining - mv
                        if mrest < 2 or not _checkout_route_cached(mrest, 2, style=style):
                            continue
                return [_label(kind, n)] + two
    return None


# --- leave for the next visit -------------------------------------------------

def _leave_pref(style: str) -> tuple[int, ...]:
    return _LEAVE_D16 if style == "d16" else _LEAVE_D20


def _leave_quality(left: int, style: str) -> int | None:
    """Lower is better. None = not a legal leftover."""
    if left < 2 or left == 1 or left in BOGEY:
        return None
    pref = _leave_pref(style)
    try:
        return pref.index(left)
    except ValueError:
        pass
    if left % 2 == 0 and 2 <= left <= 170:
        target = 32 if style == "d16" else 40
        return 200 + abs(left - target)
    if 2 <= left <= 170:
        return 500 + left
    return None


def _setup_darts():
    """Darts you might throw to SET UP a leave — singles first, then trebles, 25, bull, doubles."""
    for n in range(1, 21):
        yield "S%d" % n, n
    for n in range(20, 0, -1):
        yield "T%d" % n, 3 * n
    yield "25", 25
    yield "BULL", 50
    for n in range(20, 0, -1):
        yield "D%d" % n, 2 * n


def _setup_penalty(route: list[str], style: str) -> int:
    """How many SETUP darts land on a double or bull (a "don't set up on a double").

    Ranked FIRST for non-aggressive styles so d20/d16 never ask you to throw D11 or BULL as a
    setup dart when a single or treble leaves a clean finish (54 with 1 dart is S14→40, not
    D11→32). Aggressive opted into double-as-setup, so it is exempt.
    """
    if style == "aggressive":
        return 0
    return sum(1 for lab in route if lab == "BULL" or lab.startswith("D"))


_DART_VALUE = {lab: v for lab, v in _setup_darts()}


def _dart_difficulty(lab: str) -> int:
    """Single=0, 25=1, triple=2, double=3, bull=4 — for tiebreaks and canonical order."""
    if lab.startswith("S"):
        return 0
    if lab == "25":
        return 1
    if lab.startswith("T"):
        return 2
    if lab.startswith("D"):
        return 3
    return 4


def _dart_sort_key(lab: str) -> tuple[int, int, str]:
    """Canonical throwing order for a leave: biggest scoring bed first (T20, T19, ..., S20, ...),
    so the player throws the hardest scoring dart first and adjusts with the single last."""
    return (-_DART_VALUE[lab], _dart_difficulty(lab), lab)


_LeaveRank = tuple[int, int, int, int, tuple[tuple[int, int, str], ...], list[str]]


def _leave_rank(route: list[str], left: int, style: str) -> _LeaveRank | None:
    """Ranking key for a setup/leave route; lower is better.

    Order: (1) avoid double/BULL setups in d20/d16; (2) leave quality (40/32 first);
    (3) fewest darts; (4) fewest non-single darts; (5) highest scoring beds first."""
    q = _leave_quality(left, style)
    if q is None:
        return None
    ordered = sorted(route, key=_dart_sort_key)
    pen = _setup_penalty(ordered, style)
    hard = sum(1 for lab in ordered if _dart_difficulty(lab) >= 1)
    return (pen, q, len(ordered), hard, tuple(_dart_sort_key(lab) for lab in ordered), ordered)


@lru_cache(maxsize=8)
def _acceptable_leftovers(style: str) -> frozenset[int]:
    """Leftovers that are a legal leave AND a real 3-dart finish for the next visit.

    Precomputed per style so the inner search does a set lookup instead of a cached function
    call. The three-dart leave search runs 62^3 candidates; at that volume the difference
    between a set test and an lru_cache hit is the difference between a visible stall on the
    Pi and nothing at all.
    """
    return frozenset(
        L for L in range(2, 171)
        if _leave_quality(L, style) is not None and _checkout_route_cached(L, 3, style=style)
    )


@lru_cache(maxsize=8)
def _best_final_dart(style: str) -> dict[int, tuple[int, int, int, tuple[int, int, str], str]]:
    """For every reachable `rest`, the single best last dart: (penalty, quality, hard, sort_key, label).

    The three-dart leave search is 62^3 candidates, and the third dart only ever has one job —
    put the leftover in `_acceptable_leftovers`. Precomputing the winner per `rest` turns that
    inner loop into a dict lookup, which is what keeps a first-ever bogey from stalling the
    poll on the Pi. Exact, not a heuristic: penalty and hard are additive and sorting preserves
    dominance of `_dart_sort_key`, so this matches the full 3-dart ordering key."""
    ok = _acceptable_leftovers(style)
    table: dict[int, tuple[int, int, int, tuple[int, int, str], str]] = {}
    for rest in range(2, 171):
        best: tuple[int, int, int, tuple[int, int, str], str] | None = None
        for lab, v in _setup_darts():
            if v >= rest:
                continue
            left = rest - v
            if left not in ok:
                continue
            q = _leave_quality(left, style)
            if q is None:                      # cannot happen for a leave in `ok`; keeps types honest
                continue
            cand = (
                _setup_penalty([lab], style),
                q,
                1 if _dart_difficulty(lab) >= 1 else 0,
                _dart_sort_key(lab),
                lab,
            )
            if best is None or cand < best:
                best = cand
        if best is not None:
            table[rest] = best
    return table


def _scoring_bed(remaining: int) -> str:
    """The one-dart setup from 101 or more: stay on the scoring bed, every style.

    From 101 up no treble can leave a double (101 - 60 = 41), so an off-bed treble only buys a
    "rounder" leftover. Ranked by what a hit leaves, then what the single (the usual miss) leaves —
    a finish that needs the bull counting one step worse — then T20 first, this is T20 everywhere
    except 119, where S20 leaves 99 (no two-dart finish) and S19 leaves 100;
    test_finish recomputes that ranking."""
    return "T19" if remaining == 119 else "T20"


@lru_cache(maxsize=8192)
def _best_leave_cached(remaining: int, darts_left: int, style: str) -> list[str] | None:
    """Darts that leave a finishable even for the next visit. None if nothing legal."""
    # A dart thrown from 101+ with no checkout aims at the scoring bed. Two darts on
    # 161-170: the first leaves 101+, so the second is such a dart too (T20 · T20). Only reached
    # when no checkout exists; remaining <= 170 is guaranteed by the callers.
    if darts_left == 1 and remaining >= 101:
        return [_scoring_bed(remaining)]
    if darts_left == 2 and remaining >= 161:
        return ["T20", _scoring_bed(remaining - 60)]
    if darts_left == 1 and remaining in _SCORING_BED_ONE:     # the one-dart scoring-bed table
        return [_SCORING_BED_ONE[remaining]]

    best: _LeaveRank | None = None

    ok = _acceptable_leftovers(style)          # legal leave AND finishable next visit
    third = _best_final_dart(style)            # best last dart per remaining, precomputed

    def consider(route: list[str], left: int) -> None:
        nonlocal best
        if left not in ok:
            return
        cand = _leave_rank(route, left, style)
        if cand is not None and (best is None or cand < best):
            best = cand

    # 1 dart
    for lab, v in _setup_darts():
        if v >= remaining:
            continue
        consider([lab], remaining - v)
    if darts_left >= 2:
        for lab, v in _setup_darts():
            if v >= remaining:
                continue
            rest = remaining - v
            if rest < 2:
                continue
            # second dart: reuse 1-dart search on rest, but only one more dart
            for lab2, v2 in _setup_darts():
                if v2 >= rest:
                    continue
                consider([lab, lab2], rest - v2)
    if darts_left >= 3:
        # Third dart. On a bogey number the player CANNOT check out and will throw all three,
        # so a two-dart leave is a leave the third dart destroys: 168 answered "T16 T20, leaves
        # 60" while the chart play T20 T20 S16 leaves 32. Quality outranks dart-count in the
        # sort, so a genuinely better three-dart leave wins on merit and an equal one still
        # loses to the shorter route. Only reachable when no finish exists at three darts —
        # i.e. the seven bogey numbers — and memoised, so the cost is paid once.
        for lab, v in _setup_darts():
            if v >= remaining:
                continue
            rest = remaining - v
            if rest < 2:
                continue
            for lab2, v2 in _setup_darts():
                if v2 >= rest:
                    continue
                rest2 = rest - v2
                if rest2 < 2:
                    continue
                hit = third.get(rest2)
                if hit is not None:
                    consider([lab, lab2, hit[4]], rest2 - _DART_VALUE[hit[4]])
    if not best:
        return None
    route = best[5]
    if len(route) >= 2:
        # Path consistency: once the first dart hits, the board suggests
        # with one dart less, so the rest of this setup IS that suggestion. The first dart is
        # chosen as above; the tail comes from the shorter-darts rules (A's and B's tables
        # included): 133 with two darts is T20 · T19, because 73 with one dart is T19.
        tail = _visit_suggestion_cached(remaining - _DART_VALUE[route[0]], darts_left - 1, style)
        if tail:
            composed = [route[0]] + list(tail)
            # A tail from a one-dart table can outscore the first dart (Aggressive 155: T19, then
            # T20 at 98). Same darts, same leftover: throw the bigger bed first when that order is
            # path-consistent too (T20 at 155 leaves 95, and 95 with one dart is T19).
            canon = sorted(composed, key=_dart_sort_key)
            if canon != composed:
                rest = _visit_suggestion_cached(remaining - _DART_VALUE[canon[0]], darts_left - 1, style)
                if list(rest) == canon[1:]:
                    return canon
            return composed
    return route


@lru_cache(maxsize=8192)
def _visit_suggestion_cached(remaining: int, darts_left: int = 3, style: str = "d20") -> list[str]:
    """What the shaded slots show: a finish if this visit can still check out, else a leave for
    the next visit, else [] (scoring phase, or nothing legal)."""
    style = _norm_style(style)
    if remaining < 2 or darts_left < 1:
        return []
    r = _checkout_route_cached(remaining, darts_left, style=style)
    if r:
        return r
    if remaining > 170:
        return []
    return _best_leave_cached(remaining, darts_left, style) or []


# --- public boundary -------------------------------------------------------------------
# The searches above are pure in (remaining, darts_left, style) and are hit on EVERY poll and
# twice per dart, so they are memoised. They return TUPLES; these wrappers hand out a fresh
# list each call, because an lru_cache that returns a mutable value gives every caller the
# SAME object — one stray .append() would poison every later suggestion.

def checkout_route(remaining: int, darts_left: int = 3, style: str = "d20") -> list[str] | None:
    """A finish for this visit, or None. Never lies: sums exactly, ends on a double."""
    r = _checkout_route_cached(remaining, darts_left, style)
    return list(r) if r else None


def visit_suggestion(remaining: int, darts_left: int = 3, style: str = "d20") -> list[str]:
    """What the shaded slots show: a finish if one exists, else a leave, else []."""
    return list(_visit_suggestion_cached(remaining, darts_left, style))


def visit_plan_kind(remaining: int, darts_left: int = 3, style: str = "d20") -> str | None:
    """'checkout' if this visit can still finish, 'setup' if visit_suggestion is a leave for
    the next visit (bogey >3 darts, or after a miss), else None."""
    style = _norm_style(style)
    if remaining < 2 or darts_left < 1:
        return None
    if _checkout_route_cached(remaining, darts_left, style=style):
        return "checkout"
    if remaining > 170:
        return None
    if _best_leave_cached(remaining, darts_left, style):
        return "setup"
    return None
