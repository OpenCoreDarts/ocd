"""Checkout suggestions. Two kinds of assertion:

 1. it must never LIE — whatever it returns has to add up exactly and end on a double. Checked
    exhaustively for every finishable score, because a route that doesn't finish is worse than no
    route at all (you'd throw at it).
 2. on the finishes players know by heart, it should say what they'd say. A technically-valid but
    weird route ("T18 D3" for 60) destroys trust in the whole feature.
"""
import json
from pathlib import Path

import pytest

from trainer.games.base import points
from trainer.games.finish import checkout_route, visit_plan_kind, visit_suggestion

STYLES = ("d20", "d16", "aggressive")
BOGEY = {169, 168, 166, 165, 163, 162, 159}


def _sums_to(route, n):
    return sum(points(d) for d in route) == n


@pytest.mark.parametrize("rem,want", [
    (170, ["T20", "T20", "BULL"]),      # the big fish
    (167, ["T20", "T19", "BULL"]),
    (161, ["T20", "T17", "BULL"]),
    (100, ["T20", "D20"]),
    (81,  ["T19", "D12"]),
    (60,  ["S20", "D20"]),              # NOT "T18 D3" — the whole point of the preference order
    (50,  ["BULL"]),
    (40,  ["D20"]),
    (36,  ["D18"]),
    (32,  ["D16"]),
    (3,   ["S1", "D1"]),
    (2,   ["D1"]),
])
def test_known_finishes(rem, want):
    assert checkout_route(rem, 3) == want


def test_never_returns_a_route_that_does_not_finish():
    """Exhaustive: every route it EVER offers must add up and end on a double."""
    for rem in range(2, 171):
        for darts in (1, 2, 3):
            for style in STYLES:
                r = checkout_route(rem, darts, style=style)
                if r is None:
                    continue
                assert len(r) <= darts, (rem, darts, style, r)
                assert _sums_to(r, rem), (rem, darts, style, r)
                assert r[-1].startswith("D") or r[-1] == "BULL", (rem, darts, style, r)


def test_no_route_when_there_cannot_be_one():
    assert checkout_route(171, 3) is None        # over the max
    assert checkout_route(1, 3) is None          # can't finish on 1 (and can't leave it)
    assert checkout_route(0, 3) is None
    assert checkout_route(-5, 3) is None
    assert checkout_route(100, 1) is None        # not in one dart
    assert checkout_route(170, 2) is None        # not in two


def test_fewer_darts_left_still_finds_the_short_routes():
    assert checkout_route(40, 1) == ["D20"]
    assert checkout_route(100, 2) == ["T20", "D20"]
    assert checkout_route(100, 3) == ["T20", "D20"]   # doesn't pad to 3 darts


def test_every_finishable_score_has_a_route_in_three():
    """2..170 minus the famous bogey numbers (169/168/166/165/163/162/159) must all be gettable."""
    for rem in range(2, 171):
        if rem == 1 or rem in BOGEY:
            continue
        for style in STYLES:
            assert checkout_route(rem, 3, style=style) is not None, (rem, style)


@pytest.mark.parametrize("style,rem,want", [
    # already a double — every style throws it
    ("d20", 40, ["D20"]),
    ("d16", 40, ["D20"]),
    ("aggressive", 40, ["D20"]),
    ("d16", 32, ["D16"]),
    ("d20", 100, ["T20", "D20"]),
    ("d16", 100, ["T20", "D20"]),
    ("aggressive", 100, ["T20", "D20"]),
    # don't set up on a double unless that's the only out
    ("d20", 62, ["T10", "D16"]),
    ("d16", 62, ["T10", "D16"]),
    ("aggressive", 62, ["D11", "D20"]),
    ("d20", 74, ["T14", "D16"]),
    ("d16", 74, ["T14", "D16"]),
    ("aggressive", 74, ["D17", "D20"]),
    ("d20", 80, ["T20", "D10"]),
    # D16 at 80 now starts on T20 — a miss into S20 leaves 60
    # (S20 · D20), where the old T16 · D16's S16 left 64 (needs a treble). Was T16 · D16.
    ("d16", 80, ["T20", "D10"]),
    ("aggressive", 80, ["D20", "D20"]),
    ("d20", 70, ["T20", "D5"]),
    ("d16", 70, ["T18", "D8"]),
    ("aggressive", 70, ["T10", "D20"]),
    ("d20", 140, ["T20", "T20", "D10"]),
    ("d16", 140, ["T20", "T16", "D16"]),
    ("aggressive", 140, ["T20", "D20", "D20"]),
])
def test_style_locked_examples(style, rem, want):
    assert checkout_route(rem, 3, style=style) == want


@pytest.mark.parametrize("rem,want", [
    (53, ["S13", "D20"]),
    (55, ["S15", "D20"]),
    (56, ["S16", "D20"]),
    (57, ["S17", "D20"]),
    (58, ["S18", "D20"]),
    (59, ["S19", "D20"]),
    (113, ["T20", "S13", "D20"]),
    (115, ["T20", "S15", "D20"]),
    (116, ["T20", "S16", "D20"]),
    (117, ["T20", "S17", "D20"]),
    (118, ["T20", "S18", "D20"]),
])
def test_d16_takes_a_single_to_d20_instead_of_a_treble_to_d16(rem, want):
    """Nobody T7·D16s a 53 when S13·D20 exists. Same class: 55–59, and the safe T20 three-darts
    (119 starts T19 instead because S20 leaves 99, unfinishable in two)."""
    assert checkout_route(rem, 3, style="d16") == want


@pytest.mark.parametrize("style,rem,want", [
    # 119: T20 -> S20 leaves 99 (2-dart bogey). T19 -> S19 leaves 100 (T20·D20).
    ("d20", 119, ["T19", "T10", "D16"]),
    ("d16", 119, ["T19", "T10", "D16"]),
    ("aggressive", 119, ["T19", "D11", "D20"]),
    # Same single-miss trap class: 122, 123, 125, 126, 128, 129, 132, 135.
    ("d20", 122, ["T18", "T12", "D16"]),
    ("d20", 123, ["T19", "T14", "D12"]),
    ("d20", 125, ["T18", "T13", "D16"]),
    ("d20", 126, ["T19", "T15", "D12"]),
    ("d20", 128, ["T18", "T14", "D16"]),
    ("d20", 129, ["T19", "T16", "D12"]),
    ("d20", 132, ["BULL", "T14", "D20"]),
    ("d20", 135, ["BULL", "T15", "D20"]),
])
def test_three_dart_single_miss_safe_examples(style, rem, want):
    assert checkout_route(rem, 3, style=style) == want


def test_three_dart_checkout_avoids_single_miss_traps_exhaustively():
    """Exhaustive: whenever a 3-dart finish has an opening dart whose single-bed miss ALSO leaves
    a 2-dart finish, checkout_route must pick such a safe opener (never T20 on 119 -> S20=99)."""
    from trainer.games.finish import _SETUP_AGG, _SETUP_CLEAN, _miss_value, _value

    for rem in range(2, 171):
        if rem in BOGEY:
            continue
        for style in STYLES:
            r = checkout_route(rem, 3, style=style)
            assert r is not None
            if len(r) < 3:
                continue
            setup = _SETUP_AGG if style == "aggressive" else _SETUP_CLEAN
            has_safe = False
            for kind, n in setup:
                v = _value(kind, n)
                if v >= rem or rem - v < 2 or not checkout_route(rem - v, 2, style=style):
                    continue
                mv = _miss_value(kind, n)
                if mv is None or (rem - mv >= 2 and checkout_route(rem - mv, 2, style=style)):
                    has_safe = True
                    break
            if not has_safe:
                continue
            first = r[0]
            kind = "BULL" if first == "BULL" else ("S" if first == "25" else first[0])
            num = 0 if first == "BULL" else (25 if first == "25" else int(first[1:]))
            mv = _miss_value(kind, num)
            if mv is not None:
                assert checkout_route(rem - mv, 2, style=style) is not None, (
                    rem, style, r, "single miss leaves %d (dead)" % (rem - mv))


def test_two_dart_never_trebles_when_a_number_single_setup_exists():
    """If Sx·Dy is legal, the setup dart is that single — not T7 / 25 / a double.

    D16's preference order used to win on the first double that had *any* setup, so 53
    became T7·D16. D20/Aggressive already took the single (D20 sits first and 53–60
    leave S13–S20). This is the class lock, not just the six numbers.
    """
    for rem in range(2, 171):
        has_single = any(1 <= rem - 2 * d <= 20 for d in range(1, 21))
        if not has_single:
            continue
        for style in STYLES:
            r = checkout_route(rem, 2, style=style)
            if r is None or len(r) == 1:
                continue          # already a double / BULL — spec: throw it
            assert r[0].startswith("S") and r[0][1:].isdigit(), (rem, style, r)
            assert 1 <= int(r[0][1:]) <= 20, (rem, style, r)


def test_unknown_style_falls_back_to_d20():
    assert checkout_route(80, 3, style="nope") == checkout_route(80, 3, style="d20")


def test_checkout_route_is_still_none_when_this_visit_cannot_finish():
    assert checkout_route(75, 1, style="d16") is None
    assert checkout_route(120, 2, style="d20") is None
    assert checkout_route(169, 3, style="d20") is None


def test_visit_suggestion_leaves_a_finishable_score_when_this_visit_cannot_finish():
    """Slots keep showing a setup for the NEXT visit."""
    r = visit_suggestion(75, 1, style="d16")
    assert r and len(r) == 1
    left = 75 - points(r[0])
    assert checkout_route(left, 3, style="d16") is not None
    r2 = visit_suggestion(120, 2, style="d20")
    assert r2
    left2 = 120 - sum(points(d) for d in r2)
    assert left2 >= 2 and checkout_route(left2, 3, style="d20") is not None


def test_visit_suggestion_scoring_phase_is_empty():
    assert visit_suggestion(501, 3, style="d20") == []
    assert visit_suggestion(171, 3, style="d16") == []


def test_visit_suggestion_never_lies_as_a_finish_or_leave():
    """A suggestion is either a real checkout, or a leave onto a 3-dart-finishable even."""
    for rem in range(2, 171):
        for darts in (1, 2, 3):
            for style in STYLES:
                r = visit_suggestion(rem, darts, style=style)
                if not r:
                    continue
                assert len(r) <= darts, (rem, darts, style, r)
                spent = sum(points(d) for d in r)
                if spent == rem:
                    assert r[-1].startswith("D") or r[-1] == "BULL", (rem, r)
                else:
                    left = rem - spent
                    assert left >= 2 and left not in BOGEY, (rem, darts, style, r, left)
                    assert checkout_route(left, 3, style=style) is not None, (rem, r, left)


def _is_double(label: str) -> bool:
    return label == "BULL" or label.startswith("D")


def test_leaves_do_not_set_up_on_a_double_when_an_equal_alternative_exists():
    """Do not set up on a double.

    The finish path never did this; the LEAVE path did, and not because a double was better —
    the tiebreak was `(quality, n_darts, route)`, and comparing the label LIST sorts
    "BULL" < "D.." < "S.." < "T..", so an equal-quality double always won. 42 left with one
    dart advised D1 where S2 leaves the same 40. 149 leave routes were affected.

    A double may still appear when it is genuinely the best leave available — that is the
    spec's "unless that is the only legal out". What must never happen is choosing it over an
    equally good non-double.
    """
    from trainer.games.finish import _leave_quality, _setup_darts

    def leftover(rem, route):
        vals = dict(_setup_darts())
        return rem - sum(vals[d] for d in route)

    offenders = []
    for style in ("d20", "d16"):
        for rem in range(2, 181):
            for darts in (1, 2, 3):
                r = visit_suggestion(rem, darts, style=style)
                if not r or checkout_route(rem, darts, style=style):
                    continue                      # a finish, not a leave
                if not any(_is_double(d) for d in r):
                    continue
                want = _leave_quality(leftover(rem, r), style)
                plain = [(l, v) for l, v in _setup_darts() if not _is_double(l)]
                alt = None
                if len(r) == 1:
                    alt = next((l for l, v in plain
                                if v < rem
                                and _leave_quality(rem - v, style) == want
                                and checkout_route(rem - v, 3, style=style)), None)
                else:
                    for l, v in plain:
                        if v >= rem:
                            continue
                        alt = next((l2 for l2, v2 in plain
                                    if v2 < rem - v
                                    and _leave_quality(rem - v - v2, style) == want
                                    and checkout_route(rem - v - v2, 3, style=style)), None)
                        if alt:
                            break
                if alt:
                    offenders.append((style, rem, darts, r, "equal-quality alternative", alt))
    assert not offenders, offenders[:10]


@pytest.mark.parametrize("rem,expect", [(42, "S2"), (60, "S20"), (64, "T8")])
def test_one_dart_leave_picks_the_big_target_not_the_double(rem, expect):
    """The three cases that made the bug obvious: same leave, bigger target."""
    assert visit_suggestion(rem, 1, style="d20") == [expect]


def test_aggressive_still_allows_a_double_setup():
    """Aggressive opted INTO double-as-setup; the fix must not take it away."""
    used = sum(
        1
        for rem in range(2, 181)
        for darts in (1, 2, 3)
        if (r := visit_suggestion(rem, darts, style="aggressive"))
        and not checkout_route(rem, darts, style="aggressive")
        and any(_is_double(d) for d in r)
    )
    assert used > 0


@pytest.mark.parametrize("rem", sorted(BOGEY))
@pytest.mark.parametrize("style", ["d20", "d16"])
def test_bogey_with_three_darts_uses_all_three(rem, style):
    """On a bogey you cannot check out and you WILL throw all three darts.

    The two-dart answer was a leave the third dart destroys — 168 said "T16 T20, leaves 60"
    while the chart play T20 T20 S16 leaves 32. Advice that assumes the player stops throwing
    is not advice.
    """
    r = visit_suggestion(rem, 3, style=style)
    assert len(r) == 3, (rem, style, r)
    left = rem - sum(points(d) for d in r)
    assert left not in BOGEY and left >= 2
    assert checkout_route(left, 3, style=style) is not None, (rem, r, left)


def test_three_dart_leave_matches_an_exhaustive_search():
    """The third dart is chosen from a precomputed table, not a loop, so it must be pinned
    against brute force — an optimisation that quietly changes the answer is worse than a
    slow one."""
    from trainer.games.finish import _acceptable_leftovers, _leave_rank, _setup_darts

    def brute(rem, style):
        ok = _acceptable_leftovers(style)
        best = None
        for l1, v1 in _setup_darts():
            if v1 >= rem:
                continue
            r1 = rem - v1
            for l2, v2 in _setup_darts():
                if v2 >= r1:
                    continue
                r2 = r1 - v2
                if r2 < 2:
                    continue
                for l3, v3 in _setup_darts():
                    if v3 >= r2 or (r2 - v3) not in ok:
                        continue
                    cand = _leave_rank([l1, l2, l3], r2 - v3, style)
                    if cand is not None and (best is None or cand < best):
                        best = cand
        return best[5] if best else None

    for rem in sorted(BOGEY):
        for style in ("d20", "d16", "aggressive"):
            assert visit_suggestion(rem, 3, style=style) == brute(rem, style), (rem, style)


def test_leaves_throw_biggest_scoring_dart_first():
    """Setup/leave routes never open with a single before a treble (no S11·T19·T20 on 168)."""
    assert visit_suggestion(168, 3, style="d16") == ["T20", "T20", "S16"]
    assert visit_suggestion(168, 3, style="d20") == ["T20", "T20", "S8"]
    assert visit_suggestion(169, 3, style="d20") == ["T20", "T20", "S9"]
    assert visit_suggestion(109, 2, style="d20") == ["T20", "S9"]
    assert visit_suggestion(119, 2, style="d20") == ["T20", "S19"]
    for rem in range(2, 171):
        for darts in (2, 3):
            for style in STYLES:
                if checkout_route(rem, darts, style=style):
                    continue
                r = visit_suggestion(rem, darts, style=style)
                vals = [points(d) for d in r]
                assert vals == sorted(vals, reverse=True), (rem, darts, style, r)


def test_non_aggressive_leaves_avoid_doubles_when_a_clean_leave_exists():
    """d20/d16 never ask you to throw a double/BULL as a setup dart when a single/treble works
    (e.g. 54 with 1 dart left in d16 is S14->40, not D11->32)."""
    assert visit_suggestion(54, 1, style="d16") == ["S14"]
    assert visit_suggestion(62, 1, style="d20") == ["T10"]
    for style in ("d20", "d16"):
        for rem in range(2, 171):
            for darts in (1, 2, 3):
                if checkout_route(rem, darts, style=style):
                    continue
                r = visit_suggestion(rem, darts, style=style)
                assert not any(_is_double(d) for d in r), (style, rem, darts, r)


def test_visit_plan_kind_distinguishes_checkout_from_setup():
    """Checkout when finishable this visit; setup on bogeys (>3 darts) or after a miss; else None."""
    assert visit_plan_kind(170, 3) == "checkout"
    assert visit_plan_kind(119, 3) == "checkout"
    assert visit_plan_kind(40, 1) == "checkout"
    assert visit_plan_kind(168, 3) == "setup"          # bogey: >3 darts
    assert visit_plan_kind(169, 3, style="d16") == "setup"
    assert visit_plan_kind(150, 2) == "setup"          # missed dart 1 from 170
    assert visit_plan_kind(119, 2) == "setup"          # 2-dart impossible
    assert visit_plan_kind(41, 1) == "setup"           # 1-dart odd
    assert visit_plan_kind(501, 3) is None             # scoring phase
    assert visit_plan_kind(171, 3) is None
    assert visit_plan_kind(1, 3) is None


# --- scoring-bed setup for a lone dart above 100 ---
# One dart left on 101-170 can never check out; the setup stays on the scoring bed: T20, except
# 119 -> T19. Two darts left on 161-170 (no checkout): T20 · T20. Every style.

SCORING_BED_ONE_DART = {R: "T20" for R in range(101, 171)} | {119: "T19"}   # every style
SCORING_BED_TWO_DARTS = {R: ["T20", "T20"] for R in range(161, 171)}        # every style

# Every suggestion / route / plan kind for 2-180 x 1-3 darts x style, recorded before that change.
_BEFORE_A = json.loads((Path(__file__).parent / "fixtures" / "finish_before_a.json").read_text())["entries"]


def _a_keys() -> set[str]:
    keys = {"%s:%d:1" % (s, r) for s in STYLES for r in SCORING_BED_ONE_DART}
    return keys | {"%s:%d:2" % (s, r) for s in STYLES for r in SCORING_BED_TWO_DARTS}


@pytest.mark.parametrize("style", STYLES)
def test_scoring_bed_one_dart_golden(style):
    got = {r: visit_suggestion(r, 1, style=style) for r in SCORING_BED_ONE_DART}
    assert got == {r: [aim] for r, aim in SCORING_BED_ONE_DART.items()}


@pytest.mark.parametrize("style", STYLES)
def test_scoring_bed_two_darts_golden(style):
    got = {r: visit_suggestion(r, 2, style=style) for r in SCORING_BED_TWO_DARTS}
    assert got == SCORING_BED_TWO_DARTS


def test_127_with_one_dart_is_t20_not_t9():
    """127 with one dart left must say T20, not T9."""
    assert visit_suggestion(127, 1, style="d20") == ["T20"]
    assert visit_suggestion(119, 1, style="d20") == ["T19"]


def test_one_dart_above_100_always_aims_at_the_scoring_bed():
    """Exhaustive: one dart, remaining >= 101, no checkout possible -> the aim is T20 or T19."""
    for style in STYLES:
        for rem in range(101, 171):
            assert checkout_route(rem, 1, style=style) is None
            assert visit_suggestion(rem, 1, style=style) in (["T20"], ["T19"]), (style, rem)


def _finish_tier(left: int, style: str) -> int:
    """Finish scale: 0 = one-dart double, 1 = two-dart finish, 2 = three-dart finish, 3 = none.
    A finish that needs the bull counts one step worse (50 like two darts, T·BULL like three)."""
    for n in (1, 2, 3):
        r = checkout_route(left, n, style=style)
        if r:
            return n - 1 + (1 if r[-1] == "BULL" else 0)
    return 3


def test_scoring_bed_golden_is_the_hit_then_miss_ranking():
    """Recompute the ranking the scoring-bed rule was derived from (hit tier, then single-miss tier, then T20 first),
    so a later change to the finish tables cannot silently make the hard-coded rule wrong."""
    for style in STYLES:
        for rem in range(101, 171):
            def key(n, rem=rem, style=style):
                return (_finish_tier(rem - 3 * n, style), _finish_tier(rem - n, style), -n)
            best = min((20, 19), key=key)
            assert "T%d" % best == SCORING_BED_ONE_DART[rem], (style, rem)


def test_scoring_bed_change_counts():
    """How many suggestions the scoring-bed rule changed against the earlier snapshot."""
    one = {s: sum(_BEFORE_A["%s:%d:1" % (s, r)]["suggestion"] != [aim]
                  for r, aim in SCORING_BED_ONE_DART.items()) for s in STYLES}
    two = {s: sum(_BEFORE_A["%s:%d:2" % (s, r)]["suggestion"] != aims
                  for r, aims in SCORING_BED_TWO_DARTS.items()) for s in STYLES}
    assert one == {"d20": 54, "d16": 56, "aggressive": 57}
    assert two == {"d20": 10, "d16": 9, "aggressive": 10}


def test_scoring_bed_moves_nothing_else():
    """Every suggestion, checkout route and plan kind outside the scoring-bed tables is exactly
    what it was before that change; inside those tables only the suggestion moved (still a setup, never a route).
    The later table's cells are checked against the same snapshot in test_scoring_bed_table_moves_nothing_else."""
    a = _a_keys()
    b = _b_keys()
    moved = []
    for key, before in _BEFORE_A.items():
        style, rem_s, darts_s = key.split(":")
        rem, darts = int(rem_s), int(darts_s)
        now = {
            "suggestion": visit_suggestion(rem, darts, style=style),
            "route": checkout_route(rem, darts, style=style),
            "kind": visit_plan_kind(rem, darts, style=style),
        }
        if key in a:
            assert now["route"] is None and before["route"] is None, key
            assert now["kind"] == before["kind"] == "setup", key
        elif key in b:
            assert now["kind"] == before["kind"], key
        elif key in _path_keys():        # the path fix moves setups only, never a route
            assert now["route"] is None and before["route"] is None, key
            assert now["kind"] == before["kind"] == "setup", key
        elif now != before:
            moved.append((key, before, now))
    assert not moved, moved[:5]


@pytest.mark.parametrize("rem", sorted(BOGEY))
@pytest.mark.parametrize("style", STYLES)
def test_no_three_dart_setup_throws_its_last_dart_from_above_100(rem, style):
    """Why the scoring-bed rule needs no three-dart branch: a bogey's third dart is always thrown from 100 or less."""
    r = visit_suggestion(rem, 3, style=style)
    assert len(r) == 3
    assert rem - points(r[0]) - points(r[1]) <= 100, (rem, style, r)


# --- scoring-bed table, narrowed ----------------
# An EXPLICIT TABLE, not a general ranking rule (that one over-reaches).
# Three darts in hand: start on the scoring bed where a small treble was the shortest route.
# One dart left: the same scores, plus 95/98/99, aim at T19/T20 instead of a small treble/single.

SCORING_BED_THREE_DARTS = {
    73: ["T19", "D8"], 76: ["T20", "D8"], 77: ["T19", "D10"], 79: ["T19", "D11"], 88: ["T20", "D14"],
}                                                       # every style (D16 73/76 were already so)
SCORING_BED_D16_80 = ["T20", "D10"]                      # D16 only (D20 already, Aggressive D20 · D20)
SCORING_BED_TABLE_ONE_DART = {73: "T19", 76: "T20", 77: "T19", 79: "T19", 95: "T19", 98: "T20", 99: "T19"}

# The exact cells the table moves against the earlier snapshot, per style (darts in hand -> remaining).
SCORING_BED_TABLE_MOVED = {
    "d20": {3: {73, 76, 77, 79, 88}, 1: {73, 76, 77, 79, 95, 98, 99}},
    "d16": {3: {77, 79, 80, 88}, 1: {73, 76, 77, 79, 95, 98, 99}},
    "aggressive": {3: {73, 76, 77, 79, 88}, 1: {73, 76, 77, 79, 95, 98, 99}},
}


def _b_keys() -> set[str]:
    return {"%s:%d:%d" % (s, r, d) for s, by in SCORING_BED_TABLE_MOVED.items() for d, rs in by.items() for r in rs}


@pytest.mark.parametrize("style", STYLES)
def test_scoring_bed_table_three_darts_golden(style):
    want = dict(SCORING_BED_THREE_DARTS)
    if style == "d16":
        want[80] = SCORING_BED_D16_80
    for rem, route in want.items():
        assert checkout_route(rem, 3, style=style) == route, (style, rem)
        assert visit_suggestion(rem, 3, style=style) == route, (style, rem)
        assert visit_plan_kind(rem, 3, style=style) == "checkout", (style, rem)


@pytest.mark.parametrize("style", STYLES)
def test_scoring_bed_table_one_dart_golden(style):
    for rem, aim in SCORING_BED_TABLE_ONE_DART.items():
        assert visit_suggestion(rem, 1, style=style) == [aim], (style, rem)
        assert visit_plan_kind(rem, 1, style=style) == "setup", (style, rem)


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("rem", sorted(SCORING_BED_THREE_DARTS) + [80])
def test_scoring_bed_table_never_touches_two_darts_in_hand(style, rem):
    """There is no spare dart with two in hand: the shortest route stays, exactly as before."""
    key = "%s:%d:2" % (style, rem)
    assert checkout_route(rem, 2, style=style) == _BEFORE_A[key]["route"], key


def test_scoring_bed_table_routes_keep_a_finish_after_the_usual_miss():
    """The reason for the table: the single of the first treble leaves 60 or
    less and a two-dart finish; the hit leaves one dart at D4-D20."""
    routes = list(SCORING_BED_THREE_DARTS.items()) + [(80, SCORING_BED_D16_80)]
    for style in STYLES:
        for rem, (first, double) in routes:
            n = int(first[1:])
            assert first.startswith("T") and n >= 17, (rem, first)
            assert rem - 3 * n == points(double) and 4 <= int(double[1:]) <= 20, (rem, first, double)
            if rem != 88:          # 88: both singles leave more than 60; T20 is the taste call
                assert rem - n <= 60, (rem, first)
            assert checkout_route(rem - n, 2, style=style), (style, rem, first)


def test_scoring_bed_table_one_dart_setups_leave_a_finish():
    """Each one-dart aim, if hit, leaves a score the next visit can finish."""
    for style in STYLES:
        for rem, aim in SCORING_BED_TABLE_ONE_DART.items():
            left = rem - points(aim)
            assert checkout_route(left, 3, style=style), (style, rem, aim, left)


def test_scoring_bed_table_moves_nothing_else():
    """Against the earlier snapshot: the suggestions the table moves are exactly the listed cells per style
    (no listed cell is a no-op), two darts in hand move only where the path fix says so
    (PATH_CONSISTENT_TWO_DARTS, below — not the table); every other cell outside the scoring-bed
    tables is unchanged in route and kind too (test_scoring_bed_moves_nothing_else)."""
    moved: dict[str, dict[int, set[int]]] = {s: {1: set(), 2: set(), 3: set()} for s in STYLES}
    a = _a_keys()
    for key, before in _BEFORE_A.items():
        if key in a:
            continue
        style, rem_s, darts_s = key.split(":")
        rem, darts = int(rem_s), int(darts_s)
        if visit_suggestion(rem, darts, style=style) != before["suggestion"]:
            moved[style][darts].add(rem)
    for style in STYLES:
        assert moved[style][2] == set(PATH_CONSISTENT_TWO_DARTS[style]), style   # the path fix, not the table
        assert moved[style][3] == SCORING_BED_TABLE_MOVED[style][3], style
        assert moved[style][1] == SCORING_BED_TABLE_MOVED[style][1], style


# --- Path consistency ("if the suggestion hits the first dart it should stay
# on that path, of course!") ----------------------------------------------------------------
# After the first suggested dart hits, the board recomputes with one dart less; that suggestion
# must be the rest of the one it showed. The one-dart scoring-bed table broke this for two-dart setups:
# 133 with two darts said T20 · T11, and after the T20 the one-dart rule said T19 at 73.

# The two-dart setups this moved (against the table). The first dart stays everywhere except Aggressive
# 155, T19 · D19 -> T20 · T19: the same leftover 38 either way, and the bigger bed first.
PATH_CONSISTENT_TWO_DARTS = {
    "d20": {133: ["T20", "T19"], 136: ["T20", "T20"], 137: ["T20", "T19"], 139: ["T20", "T19"],
            155: ["T20", "T19"], 158: ["T20", "T20"], 159: ["T20", "T19"]},
    "d16": {133: ["T20", "T19"], 136: ["T20", "T20"], 137: ["T20", "T19"], 139: ["T20", "T19"],
            155: ["T20", "T19"], 158: ["T20", "T20"], 159: ["T20", "T19"]},
    "aggressive": {133: ["T20", "T19"], 136: ["T20", "T20"], 139: ["T20", "T19"],
                   155: ["T20", "T19"], 158: ["T20", "T20"], 159: ["T20", "T19"]},
}


def _path_keys() -> set[str]:
    return {"%s:%d:2" % (s, r) for s, by in PATH_CONSISTENT_TWO_DARTS.items() for r in by}


@pytest.mark.parametrize("style", STYLES)
def test_path_consistent_two_dart_setups_golden(style):
    for rem, route in PATH_CONSISTENT_TWO_DARTS[style].items():
        assert visit_suggestion(rem, 2, style=style) == route, (style, rem)
        assert visit_plan_kind(rem, 2, style=style) == "setup", (style, rem)


def test_a_hit_first_dart_keeps_the_rest_of_the_suggestion():
    broken = []
    for style in STYLES:
        for darts in (2, 3):
            for rem in range(2, 502):
                s = visit_suggestion(rem, darts, style=style)
                if not s:
                    continue
                rest = rem - points(s[0])
                if rest < 2:            # the first dart busts or finishes: no next suggestion
                    continue
                if visit_suggestion(rest, darts - 1, style=style) != s[1:]:
                    broken.append((style, rem, darts, s, visit_suggestion(rest, darts - 1, style=style)))
    assert not broken, broken
