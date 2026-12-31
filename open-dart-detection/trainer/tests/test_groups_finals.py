"""Groups and finals: two groups, then a match for every place, so everybody keeps playing."""
import itertools

import pytest

from trainer.tournament.formats import OFFLINE_FORMATS, GroupsFinals, Result, make_format

P = ["p%d" % i for i in range(1, 11)]


def made(n, **kw):
    return make_format("groups_finals", P[:n], kw.pop("legs", 1), kw.pop("final", None), **kw)


def play(f, sid, winner, legs=None):
    f.record_result(Result(sid, winner, legs or (f.legs_to_win, 0)))


def go(f, **kw):
    """The finals as they were planned, or changed."""
    f.start_finals(**{"semis": f.semis, "legs_to_win": f.legs_to_win,
                      "final_legs_to_win": f.final_legs_to_win, **kw})


def groups_played(n, pick=lambda s: s.a, **kw):
    f = made(n, **kw)
    while (s := f.next_match()) is not None:
        play(f, s.slot_id, pick(s))
    return f


def play_out(f, pick=lambda s: s.a):
    """Everything in the suggested order. Returns the slots as they were played."""
    out = []
    while True:
        if f.groups_done() and not f.finals_open:
            go(f)
        if (s := f.next_match()) is None:
            break
        play(f, s.slot_id, pick(s), (s.legs_to_win, 0))
        out.append(s)
        assert len(out) < 60
    return out


def games(slots):
    n = dict.fromkeys(P, 0)
    for s in slots:
        n[s.a] += 1
        n[s.b] += 1
    return {e: k for e, k in n.items() if k}


def pair(f, a, b):
    return next(sid for sid, _k, _r, x, y in f.schedule if {x, y} == {a, b})


def beat(f, w, l, legs=(1, 0)):
    play(f, pair(f, w, l), w, legs)


def test_it_is_played_on_the_board():
    assert "groups_finals" in OFFLINE_FORMATS


@pytest.mark.parametrize("n", [2, 5, 11])
def test_it_takes_six_to_ten_players(n):
    with pytest.raises(ValueError, match="6 to 10 players"):
        GroupsFinals((P + ["p11"])[:n], 1)


@pytest.mark.parametrize("n, semis, sizes, matches, each", [
    (6, True, (3, 3), 11, (3, 4)), (7, True, (4, 3), 16, (4, 5)), (8, True, (4, 4), 20, (5, 5)),
    (9, True, (5, 4), 24, (4, 6)), (10, True, (5, 5), 29, (5, 6)),
    (6, False, (3, 3), 9, (3, 3)), (7, False, (4, 3), 12, (3, 4)), (8, False, (4, 4), 16, (4, 4)),
    (9, False, (5, 4), 20, (4, 5)), (10, False, (5, 5), 25, (5, 5))])
@pytest.mark.parametrize("pick", [lambda s: s.a, lambda s: s.b, lambda s: min(s.a, s.b)])
def test_everybody_keeps_playing(n, semis, sizes, matches, each, pick):
    f = made(n, semis=semis)
    assert tuple(len(g) for g in f.groups) == sizes
    assert f.games_each() == each
    played = play_out(f, pick)
    assert len(played) == matches
    assert (min(games(played).values()), max(games(played).values())) == each
    assert f.is_complete()
    rows = f.standings()
    assert [r["rank"] for r in rows] == list(range(1, n + 1))
    assert sorted(r["entrant"] for r in rows) == sorted(P[:n])


def test_eight_players_upper_and_lower_half():
    f = made(8)
    a, b = f.groups
    assert (a, b) == (["p1", "p4", "p5", "p8"], ["p2", "p3", "p6", "p7"])       # the draw folds back
    for x, y in itertools.chain(itertools.combinations(a, 2), itertools.combinations(b, 2)):
        beat(f, x, y)
    go(f)
    assert [m.slot_id for m in f.after] == ["p5-s0", "p5-s1", "p1-s0", "p1-s1", "p7-m", "p5-m", "p3-m", "p1-m"]
    assert sorted((s.slot_id, s.a, s.b) for s in f.playable_slots()) == [
        ("p1-s0", "p1", "p3"), ("p1-s1", "p2", "p4"), ("p5-s0", "p5", "p7"), ("p5-s1", "p6", "p8")]
    for sid, w in (("p5-s0", "p7"), ("p5-s1", "p6"), ("p1-s0", "p1"), ("p1-s1", "p4")):
        play(f, sid, w)
    assert sorted((s.slot_id, s.a, s.b) for s in f.playable_slots()) == [
        ("p1-m", "p1", "p4"), ("p3-m", "p3", "p2"), ("p5-m", "p7", "p6"), ("p7-m", "p5", "p8")]
    assert f.playable_slots()[-1].slot_id == "p1-m"
    for sid, w in (("p7-m", "p8"), ("p5-m", "p6"), ("p3-m", "p2"), ("p1-m", "p4")):
        play(f, sid, w)
    assert [r["entrant"] for r in f.standings()] == ["p4", "p1", "p2", "p3", "p6", "p7", "p8", "p5"]
    assert f.standings()[0]["note"] == "winner"


def test_without_semi_finals_each_place_is_one_match():
    f = made(6, semis=False)
    a, b = f.groups
    for x, y in itertools.chain(itertools.combinations(a, 2), itertools.combinations(b, 2)):
        beat(f, x, y)
    go(f)
    assert [m.slot_id for m in f.after] == ["p5-m", "p3-m", "p1-m"]
    assert {s.slot_id: (s.a, s.b) for s in f.playable_slots()} == {
        "p5-m": (a[2], b[2]), "p3-m": (a[1], b[1]), "p1-m": (a[0], b[0])}


def test_seven_players_the_last_three_all_meet():
    f = made(7)
    a, b = f.groups
    for x, y in itertools.chain(itertools.combinations(a, 2), itertools.combinations(b, 2)):
        beat(f, x, y)
    go(f)
    last = {a[2], a[3], b[2]}
    three = [s for s in f.playable_slots() if s.slot_id.startswith("p5-")]
    assert {frozenset((s.a, s.b)) for s in three} == {frozenset(x) for x in itertools.combinations(last, 2)}
    for s in three:
        play(f, s.slot_id, a[3] if a[3] in (s.a, s.b) else b[2])
    play_out(f)
    assert [r["entrant"] for r in f.standings()][4:] == [a[3], b[2], a[2]]


@pytest.mark.parametrize("n", [6, 7, 8, 9, 10])
@pytest.mark.parametrize("semis", [True, False])
@pytest.mark.parametrize("pick", [lambda s: s.a, lambda s: s.b, lambda s: min(s.a, s.b)])
def test_nobody_plays_twice_in_a_row(n, semis, pick):
    """Six or seven players do not always leave a way around it once, after the groups: the final
    stays the last match."""
    played = play_out(made(n, semis=semis), pick)
    twice = [(x.slot_id, y.slot_id) for x, y in itertools.pairwise(played) if {x.a, x.b} & {y.a, y.b}]
    assert len(twice) <= (1 if n < 8 else 0), twice
    assert not [t for t in twice if t[1].startswith("g")], twice
    assert played[-1].slot_id == "p1-m"


@pytest.mark.parametrize("n", [6, 7, 8, 9, 10])
def test_in_the_groups_nobody_waits_much_longer_than_the_others(n):
    f = made(n)
    done = dict.fromkeys(P[:n], 0)
    for _sid, k, _r, a, b in f.schedule:
        done[a] += 1
        done[b] += 1
        in_group = [done[e] for e in f.groups[k]]
        assert max(in_group) - min(in_group) <= 2


def test_the_suggestion_skips_who_just_played():
    f = made(8)
    first, second = f.schedule[0], f.schedule[1]
    play(f, second[0], second[3])                       # started out of order
    assert not {f.next_match().a, f.next_match().b} & {second[3], second[4]}
    assert first[0] in [s.slot_id for s in f.playable_slots()]


def test_nine_players_the_fifth_of_the_big_group_is_ninth():
    f = made(9)
    play_out(f)
    last = f.standings()[-1]
    assert last["entrant"] in f.groups[0] and last["rank"] == 9


def test_only_the_match_for_first_place_is_longer():
    f = made(8, legs=1, final=3)
    legs = {s.slot_id: s.legs_to_win for s in play_out(f)}
    assert legs.pop("p1-m") == 3 and set(legs.values()) == {1}
    assert [s.ranked_allowed for s in [made(8, legs=2).next_match(), made(8).next_match()]] == [True, False]


# -- who stands where in a group -----------------------------------------------------------------

def group_order(f, k=0):
    return f.group_tables()[k]


def test_level_on_wins_the_leg_difference_decides():
    f = made(8, legs=2)
    a = f.groups[0]                     # p1 p4 p5 p8, in a ring of three behind nobody
    beat(f, a[0], a[1], (2, 1))
    beat(f, a[1], a[2], (2, 0))
    beat(f, a[2], a[0], (2, 1))
    for e in a[:3]:
        beat(f, e, a[3], (2, 0))
    rows = group_order(f)
    assert [r["entrant"] for r in rows] == [a[1], a[0], a[2], a[3]]
    assert [(r["wins"], r["losses"], r["leg_diff"]) for r in rows] == [(2, 1, 3), (2, 1, 2), (2, 1, 1), (0, 3, -6)]


def test_then_the_match_between_the_two():
    f = made(8)
    a = f.groups[0]
    for w, l in ((1, 0), (0, 2), (0, 3), (1, 2), (3, 1), (2, 3)):       # a0 and a1 both 2-1, a1 beat a0
        beat(f, a[w], a[l])
    assert [r["entrant"] for r in group_order(f)][:2] == [a[1], a[0]]


def ring(f, avgs):
    """a0 > a1 > a2 > a0, all beat a3; everybody's points and darts as given."""
    a = f.groups[0]
    for w, l in ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)):
        sid = pair(f, a[w], a[l])
        play(f, sid, a[w])
        f.add_totals(sid, {a[i]: (avgs[i] * 10, 30) for i in (w, l) if avgs[i]})
    return a


def test_then_the_better_average():
    f = made(8)
    a = ring(f, [40, 55, 47, 90])
    rows = group_order(f)
    assert [r["entrant"] for r in rows] == [a[1], a[2], a[0], a[3]]
    assert [r["avg"] for r in rows] == [55.0, 47.0, 40.0, 90.0]


def test_an_average_nobody_can_compare_leaves_the_draw():
    f = made(8)
    a = ring(f, [40, 0, 47, 0])         # a1 only has walkovers: no darts
    assert [r["entrant"] for r in group_order(f)] == a
    assert group_order(f)[1]["avg"] is None


# -- taking a result back, leaving, reading it back ------------------------------------------------

def test_a_result_is_taken_back_only_while_nothing_was_built_on_it():
    f = made(8)
    first = f.next_match().slot_id
    play(f, first, "p1")
    f.add_totals(first, {"p1": (301, 20)})
    f.void_result(first)
    assert group_order(f)[0]["avg"] is None and f.next_match().slot_id == first
    play_out(f)
    with pytest.raises(ValueError, match="void it first"):
        f.void_result(first)
    with pytest.raises(ValueError, match="void it first"):
        f.void_result("p1-s0")
    f.void_result("p1-m")
    f.void_result("p3-m")
    f.void_result("p1-s0")
    assert not f.is_complete() and f.next_match().slot_id == "p1-s0"
    with pytest.raises(ValueError):
        f.void_result("p1-s0")


def test_a_result_must_fit_its_match():
    f = made(8)
    with pytest.raises(ValueError, match="unknown slot"):
        play(f, "nope", "p1")
    with pytest.raises(ValueError, match="not in slot"):
        play(f, "p1-m", "p1")
    s = f.next_match()
    play(f, s.slot_id, s.a)
    with pytest.raises(ValueError, match="already has a result"):
        play(f, s.slot_id, s.a)


def test_whoever_leaves_gives_their_matches_away():
    f = made(8)
    gone = "p1"
    assert f.still_in(gone)
    waves = 0
    while not f.is_complete():
        for r in f.retire(gone):
            waves += 1
            assert r.legs == (0, 0) and r.winner != gone
            f.record_result(r)
        if f.groups_done() and not f.finals_open:
            go(f)
            continue
        s = f.next_match()
        if s is None:
            break
        assert gone not in (s.a, s.b)
        play(f, s.slot_id, s.a)
    assert f.is_complete() and waves == 5
    assert f.standings()[-1]["entrant"] == gone
    assert not f.still_in(gone)


def test_who_is_still_in():
    f = groups_played(9)
    fifth = f.group_tables()[0][4]["entrant"]
    go(f)
    assert not f.still_in(fifth)
    assert f.still_in(f.group_tables()[0][0]["entrant"])


def test_places_on_the_way():
    """Before the end the rows stand in the order of the best place everybody can still reach."""
    f = groups_played(8)
    assert {r["note"] for r in f.standings()} == {""}
    go(f)
    while (s := f.next_match()) and s.slot_id != "p1-m":
        play(f, s.slot_id, s.a)
    a, b = f.groups
    rows = f.standings()
    assert {r["entrant"] for r in rows[:2]} == {f.next_match().a, f.next_match().b}
    assert rows[0]["note"] == ""


def test_the_state_is_plain_data():
    import json
    f = made(7)
    play_out(f)
    s = json.loads(json.dumps(f.state()))
    assert s["format"] == "groups_finals" and s["complete"] is True and s["semis"] is True
    assert [len(g) for g in s["groups"]] == [4, 3] and len(s["results"]) == 16


# -- the finals are set once the groups are done ---------------------------------------------------

def test_the_finals_wait_until_they_are_set():
    f = made(8)
    with pytest.raises(ValueError, match="groups are not finished"):
        go(f)
    f = groups_played(8)
    assert f.groups_done() and not f.finals_open
    assert f.next_match() is None and f.playable_slots() == []
    assert f._pairs()["p1-s0"] == ("p1", "p3")             # who would play is known already
    assert f.state()["finals"] == {"open": False, "fixed": False, "legs_to_win": 1, "final_legs_to_win": 1}
    go(f)
    assert f.finals_open and len(f.playable_slots()) == 4
    assert f.state()["finals"]["open"] is True


@pytest.mark.parametrize("n", [6, 7, 8, 9, 10])
@pytest.mark.parametrize("planned", [True, False])
def test_the_semi_finals_can_be_changed_after_the_groups(n, planned):
    f, other = groups_played(n, semis=planned), made(n, semis=not planned)
    tables = f.group_tables()
    go(f, semis=not planned)
    assert f.semis is (not planned) and f.after == other.after and f.games_each() == other.games_each()
    assert f.group_tables() == tables                      # what was played stays
    play_out(f)
    assert f.is_complete() and [r["rank"] for r in f.standings()] == list(range(1, n + 1))


def test_the_finals_can_have_their_own_length():
    f = groups_played(8)
    go(f, legs_to_win=2, final_legs_to_win=3)
    legs = {s.slot_id: s.legs_to_win for s in play_out(f)}
    assert legs.pop("p1-m") == 3 and set(legs.values()) == {2}
    f = groups_played(8, legs=2)
    go(f, legs_to_win=1, final_legs_to_win=None)
    assert f._legs("g0-m0") == 2                           # the groups keep theirs
    assert {s.legs_to_win for s in play_out(f)} == {1}


@pytest.mark.parametrize("kw", [{"legs_to_win": 0}, {"final_legs_to_win": -1}])
def test_a_finals_match_has_at_least_one_leg(kw):
    f = groups_played(8)
    with pytest.raises(ValueError, match="at least 1"):
        go(f, **kw)
    assert not f.finals_open and f.semis


def test_the_finals_can_be_changed_until_one_was_played():
    f = groups_played(8)
    go(f)
    go(f, semis=False)
    assert {s.slot_id for s in f.playable_slots()} == {"p1-m", "p3-m", "p5-m", "p7-m"}
    go(f, semis=True)
    play(f, "p5-s0", f._pairs()["p5-s0"][0])
    assert f.state()["finals"]["fixed"] is True
    with pytest.raises(ValueError, match="already been played"):
        go(f, semis=False)
    assert f.semis
    f.void_result("p5-s0")
    go(f, semis=False)


def test_whoever_left_gives_the_finals_away_as_they_are_set():
    f = groups_played(8)
    gone = f._pairs()["p1-s0"][0]
    assert f.still_in(gone) and f.retire(gone) == []       # nothing to give away yet
    go(f)
    (r,) = f.retire(gone)
    f.record_result(r)
    assert r.slot_id == "p1-s0" and f.state()["finals"]["fixed"] is False
    go(f, semis=False)                                     # changed again: the walkover is not kept
    assert not [sid for sid in f.results if sid.startswith("p")]
    (r,) = f.retire(gone)
    f.record_result(r)
    assert r.slot_id == "p1-m"
    f.void_result(f.schedule[0][0])                        # a walkover does not hold a group match
    assert not f.finals_open and len(f.results) == 11


def test_a_group_match_taken_back_asks_for_the_finals_again():
    f = groups_played(8)
    go(f, semis=False, legs_to_win=2)
    first = f.schedule[0]
    f.void_result(first[0])
    assert not f.finals_open and [s.slot_id for s in f.playable_slots()] == [first[0]]
    play(f, first[0], first[4])
    assert f.next_match() is None
    assert (f.semis, f.state()["finals"]["legs_to_win"]) == (False, 2)      # the last choice is what is offered
    go(f, legs_to_win=2)
    assert len(f.playable_slots()) == 4
