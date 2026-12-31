"""Open doubles: everybody enters alone, partners change every match, one final of the top four."""
from __future__ import annotations

import collections

import pytest

from trainer.tournament.formats import DoublesPool, Result
from trainer.tournament.plan import plan


def names(n):
    return ["p%d" % i for i in range(1, n + 1)]


def four(slot):
    return (slot.a, slot.b, slot.a2, slot.b2)


def play(eng, slot=None, winner=None, legs=(1, 0)):
    slot = slot or eng.next_match()
    eng.record_result(Result(slot.slot_id, winner or slot.a, legs))
    return slot


def evening(n, matches, pool=None, winner=None):
    """The suggested match, again and again. Returns the pool and who stood at the board."""
    pool, seen = pool or DoublesPool(names(n), 1), []
    for _ in range(matches):
        seen.append(play(pool, winner=winner and winner(pool.next_match())))
    return pool, seen


def test_a_match_is_two_pairs_of_four_people():
    s = DoublesPool(names(6), 1).next_match()
    assert len(set(four(s))) == 4 and None not in four(s)
    assert s.ranked_allowed is False


def test_it_takes_four():
    with pytest.raises(ValueError, match="at least 4"):
        DoublesPool(names(3), 1)


@pytest.mark.parametrize("n", range(8, 17))
def test_everybody_plays_as_often_as_the_others(n):
    pool, _ = evening(n, n * 5 // 4 + 2)
    games = pool.played().values()
    assert max(games) - min(games) <= 1


@pytest.mark.parametrize("n", range(9, 17))
def test_nobody_plays_twice_in_a_row_while_four_others_are_here(n):
    _pool, seen = evening(n, 20)
    assert all(not set(four(a)) & set(four(b)) for a, b in zip(seen, seen[1:]) if n >= 8)


def mates(seen):
    return collections.Counter(frozenset(p) for s in seen for p in ((s.a, s.a2), (s.b, s.b2)))


@pytest.mark.parametrize("n", range(4, 17))
def test_partners_change_every_match(n):
    _pool, seen = evening(n, 12)
    assert all(not {frozenset((a.a, a.a2)), frozenset((a.b, a.b2))}
               & {frozenset((b.a, b.a2)), frozenset((b.b, b.b2))} for a, b in zip(seen, seen[1:]))
    if n >= 8:
        # 24 pairs: the last four of a round may have no other choice, once
        assert sum(n - 1 for n in mates(seen).values()) <= 1


def test_eight_people_mix_and_are_not_two_groups_of_four():
    _pool, seen = evening(8, 12)
    assert len(mates(seen)) == 24                                 # of 28 there are
    turns = {p: "".join("x" if p in four(s) else "." for s in seen) for p in names(8)}
    assert not any("xxx" in t for t in turns.values())


def test_four_people_play_on_the_same_three_matches_come_again():
    pool, seen = evening(4, 7)
    assert len({s.slot_id for s in seen}) == 7                    # each has its own number
    assert collections.Counter(mates(seen).values()) in ({2: 4, 3: 2},)
    assert pool.next_match() is not None


def test_who_wins_does_not_change_who_plays():
    one = [four(s) for s in evening(9, 14)[1]]
    assert one == [four(s) for s in evening(9, 14, winner=lambda s: s.b)[1]]


def test_the_tapped_people_play_in_the_best_pairs():
    pool, seen = evening(8, 4)
    who = ["p1", "p2", "p3", "p4"]
    got = pool.matches(who)
    assert len(got) == 3 and all(set(four(s)) == set(who) for s in got)       # all three ways
    had = mates(seen)
    first = max(had[frozenset(p)] for p in ((got[0].a, got[0].a2), (got[0].b, got[0].b2)))
    assert first == min(max(had[frozenset(p)] for p in ((s.a, s.a2), (s.b, s.b2))) for s in got)
    some = pool.matches(["p7", "p2"])
    assert some and all({"p7", "p2"} <= set(four(s)) for s in some)
    assert len({frozenset(four(s)) for s in some}) == len(some)               # other people each time
    assert pool.matches(["p1", "p2", "p3", "p4", "p5"]) == []
    assert pool.matches(["nobody"]) == []


def test_the_list_stays_short():
    assert 1 < len(DoublesPool(names(16), 1).playable_slots()) <= 6


def test_any_four_who_are_here_can_be_started_whether_suggested_or_not():
    pool = DoublesPool(names(8), 1)
    slot = pool.open_slot("dbl-1-7.3-1.4")
    assert slot is not None and slot.a == "p8"
    pool.retire_entrant("p8")
    for sid in ("dbl-1-7.3-1.4", "dbl-2-0.1-2.3", "dbl-1-0.1-1.2", "dbl-1-0.1-2.9", "dbl-1-0.1", "pool-0-1",
                "dbl-x-0.1-2.3", "dbl-1-0.a-2.3"):
        assert pool.open_slot(sid) is None, sid


def test_a_latecomer_joins_with_the_next_match():
    pool, _ = evening(8, 6)
    pool.add_entrant("late")
    assert "late" in four(pool.next_match())


def test_whoever_left_is_not_asked_and_their_results_stand():
    pool, _ = evening(6, 5)
    before = pool.played()["p1"]
    pool.retire_entrant("p1")
    assert all("p1" not in four(s) for s in evening(6, 4, pool)[1])
    assert pool.played()["p1"] == before > 0
    pool.retire_entrant("p2"), pool.retire_entrant("p3")
    assert pool.next_match() is None and not pool.is_complete()


def test_each_person_has_their_own_row():
    pool = DoublesPool(names(4), 2)
    play(pool, pool.open_slot("dbl-1-0.1-2.3"), "p1", (2, 1))
    rows = {r["entrant"]: r for r in pool.table()}
    assert [(rows[p]["wins"], rows[p]["losses"], rows[p]["leg_diff"]) for p in names(4)] == [
        (1, 0, 1), (1, 0, 1), (0, 1, -1), (0, 1, -1)]


def test_the_winner_is_named_by_either_of_the_pair():
    for who in ("p1", "p2"):
        pool = DoublesPool(names(4), 1)
        play(pool, pool.open_slot("dbl-1-0.1-2.3"), who)
        assert [r["wins"] for r in sorted(pool.table(), key=lambda r: r["entrant"])] == [1, 1, 0, 0]
    with pytest.raises(ValueError, match="not in slot"):
        pool.record_result(Result("dbl-2-0.1-2.3", "p9", (1, 0)))


def test_a_match_two_people_played_together_does_not_order_them():
    """Wins against each other say little here: they were partners as often as opponents."""
    pool = DoublesPool(names(4), 1)
    play(pool, pool.open_slot("dbl-1-0.1-2.3"), "p1")       # 1 2 beat 3 4
    play(pool, pool.open_slot("dbl-2-0.2-1.3"), "p1")       # 1 3 beat 2 4
    assert pool.level() == [[1, 2]]                          # 2 and 3: the same in everything


def test_a_voided_match_gives_its_number_back():
    pool = DoublesPool(names(5), 1)
    s = play(pool)
    pool.void_result(s.slot_id)
    assert pool.next_match() == s and pool.played()["p1"] == 0


def ready_for_the_final():
    """p1 won all, p4 the fewest."""
    pool = DoublesPool(names(5), 1)
    for sid, w in (("dbl-1-0.1-2.3", "p1"), ("dbl-2-0.2-3.4", "p1"), ("dbl-3-0.1-2.4", "p1"), ("dbl-4-1.2-3.4", "p2")):
        play(pool, pool.open_slot(sid), w)
    return pool


def test_the_final_is_first_and_fourth_against_second_and_third():
    pool = ready_for_the_final()
    top = pool.seeds()[:4]
    pool.start_playoffs(4, 2)
    s = pool.next_match()
    assert (s.a, s.a2, s.b, s.b2) == (top[0], top[3], top[1], top[2]) and s.legs_to_win == 2
    assert [x.slot_id for x in pool.playable_slots()] == [s.slot_id] == ["po-final"]
    assert pool.open_slot(s.slot_id) == s and pool.open_slot("dbl-5-0.1-2.3") is None
    play(pool, s, s.b2, (2, 0))
    assert pool.is_complete() and pool.next_match() is None
    rows = pool.standings()
    assert [r["entrant"] for r in rows[:4]] == [top[1], top[2], top[0], top[3]]
    assert [r["rank"] for r in rows] == [1, 1, 3, 3, 5]
    assert [r["note"] for r in rows] == ["winner", "winner", "", "", ""]
    pool.void_result("po-final")
    assert not pool.is_complete()


def test_the_seeds_that_were_frozen_are_the_ones_used():
    pool = ready_for_the_final()
    pool.start_playoffs(4, 1, seeds=["p5", "p2", "p3", "p1"])
    assert four(pool.next_match()) == ("p5", "p2", "p1", "p3")


@pytest.mark.parametrize("size", [2, 3, 5, 8])
def test_there_is_one_final_of_four(size):
    with pytest.raises(ValueError, match="top 4"):
        ready_for_the_final().start_playoffs(size, 1)
    with pytest.raises(ValueError, match="third place"):
        ready_for_the_final().start_playoffs(4, 1, bronze=True)


def test_the_leader_can_be_crowned_instead():
    pool = ready_for_the_final()
    pool.start_playoffs(0, 1)
    assert pool.is_complete() and pool.standings()[0]["entrant"] == "p1"
    assert [r["note"] for r in pool.standings()] == ["winner", "", "", "", ""]


def test_leaving_before_the_final_gives_it_to_the_other_pair():
    pool = ready_for_the_final()
    top = pool.seeds()[:4]
    pool.start_playoffs(4, 1)
    assert all(pool.still_in(e) for e in top) and not pool.still_in("p5" if "p5" not in top else top[0])
    [walk] = pool.retire(top[2])
    assert walk.winner == top[0] and walk.legs == (0, 0)
    pool.record_result(walk)
    assert pool.is_complete() and pool.retire(top[0]) == []


def test_the_pool_is_closed_once_the_final_is_set():
    pool = ready_for_the_final()
    pool.start_playoffs(4, 1)
    with pytest.raises(ValueError, match="playoffs have started"):
        pool.add_entrant("late")
    with pytest.raises(ValueError, match="results stand"):
        pool.void_result("dbl-1-0.1-2.3")


def test_state_says_what_the_page_needs():
    pool = ready_for_the_final()
    st = pool.state()
    assert st["format"] == "open_doubles" and st["phase"] == "pool" and st["playoffs"] is None
    assert st["results"]["dbl-1-0.1-2.3"] == {"winner": "p1", "legs": [1, 0]}
    pool.start_playoffs(4, 1)
    po = pool.state()["playoffs"]
    assert po["size"] == 4 and po["final"] == ["p1", pool.playoff_seeds[1], pool.playoff_seeds[3], pool.playoff_seeds[2]]


def test_the_final_stays_in_the_plan_once_it_is_played():
    pool, _ = evening(6, 5)
    pool.start_playoffs(4, 2)
    before = plan(pool)
    assert before is not None
    play(pool)
    assert pool.is_complete() and plan(pool) == before
    match = before["sections"][0]["rounds"][0]["matches"][0]
    assert match["id"] == "po-final" and None not in (match["a"], match["a2"], match["b"], match["b2"])
    crowned, _ = evening(6, 5)
    crowned.start_playoffs(0, 1)
    assert plan(crowned) is None
