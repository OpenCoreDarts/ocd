"""Any-order match picking on every format, and the open pool: the format for an evening where
people come and go. Pure engine tests: no I/O, no clock."""
import random

import pytest

from trainer.tournament.formats import (OFFLINE_FORMATS, OpenPool, Result, Slot, _disjoint,
                                        make_format)


def names(n):
    return ["p%02d" % i for i in range(n)]


def win(eng, slot, winner=None, legs=None):
    eng.record_result(Result(slot.slot_id, winner or slot.a, legs or (slot.legs_to_win, 0)))


def beat(pool, winner, loser, legs=(1, 0)):
    """`winner` beats `loser` in the pool, whichever of them joined first."""
    slot = next(s for s in pool.playable_slots() if {s.a, s.b} == {winner, loser})
    pool.record_result(Result(slot.slot_id, winner, legs))
    return slot.slot_id


def pairs(slots):
    return [frozenset((s.a, s.b)) for s in slots]


# -- any order, every format --------------------------------------------------------------------

@pytest.mark.parametrize("fmt, sizes", [("single_elim", range(2, 12)), ("double_elim", range(2, 12)),
                                        ("round_robin", range(2, 9)), ("group_knockout", range(3, 9))])
def test_any_ready_match_can_be_played_and_every_order_finishes(fmt, sizes):
    for n in sizes:
        for seed in range(6):
            rng = random.Random(seed)
            eng = make_format(fmt, names(n), 1)
            for _ in range(200):
                slots = eng.playable_slots()
                assert (slots[0] if slots else None) == eng.next_match()
                assert _disjoint(slots) == eng.playable_matches()
                assert all(s.a is not None and s.b is not None for s in slots)
                assert not {s.slot_id for s in slots} & set(eng.results)
                if not slots:
                    break
                s = rng.choice(slots)
                win(eng, s, rng.choice([s.a, s.b]))
            assert eng.is_complete(), (fmt, n, seed)
            assert len(eng.standings()) == n


@pytest.mark.parametrize("fmt", ["single_elim", "double_elim", "round_robin", "group_knockout",
                                 "open_pool"])
def test_playable_slots_leaves_out_who_is_busy(fmt):
    eng = make_format(fmt, names(4), 1)
    first = eng.playable_slots()[0]
    left = eng.playable_slots(busy={first.a})
    assert left and all(first.a not in (s.a, s.b) for s in left)


def test_playable_slots_offers_matches_that_share_a_player():
    """playable_matches is for several boards at once; one board may pick any open pairing."""
    eng = make_format("round_robin", names(4), 1)
    assert len(eng.playable_slots()) == 6
    assert len(eng.playable_matches()) == 2


# -- the pool -----------------------------------------------------------------------------------

def test_open_pool_is_an_offline_format():
    assert "open_pool" in OFFLINE_FORMATS
    assert isinstance(make_format("open_pool", names(2), 1), OpenPool)
    with pytest.raises(ValueError):
        OpenPool(["solo"], 1)


def test_every_pair_meets_once():
    pool = OpenPool(names(5), 1)
    assert len(pool.playable_slots()) == 10
    assert pool.playable_slots()[0] == Slot("pool-0-1", "p00", "p01", 1, False)
    while (s := pool.next_match()) is not None:
        win(pool, s)
    assert len(pool.results) == 10 and len(set(pool.results)) == 10


def test_the_pool_never_ends_by_itself():
    pool = OpenPool(names(2), 1)
    win(pool, pool.next_match())
    assert pool.next_match() is None and pool.playable_slots() == []
    assert pool.is_complete() is False and pool.phase == "pool"


def test_the_suggestion_keeps_everyone_even():
    """Following the first suggestion, nobody is ever more than one game ahead of the rest
    until the pairs run out."""
    for n in range(4, 11):
        pool = OpenPool(names(n), 1)
        for _ in range(n):                             # two rounds' worth of games
            win(pool, pool.next_match())
            played = pool.played()
            assert max(played.values()) - min(played.values()) <= 2, (n, played)
        assert min(pool.played().values()) >= 1


def test_the_suggestion_avoids_two_games_in_a_row():
    pool = OpenPool(names(5), 1)
    win(pool, pool.next_match())                       # p00 - p01
    assert pairs([pool.next_match()]) == [frozenset(("p02", "p03"))]
    win(pool, pool.next_match())
    # p04 has not thrown yet; who joins them: p00/p01 rested, p02/p03 just played
    nxt = pool.next_match()
    assert "p04" in (nxt.a, nxt.b) and not {"p02", "p03"} & {nxt.a, nxt.b}


def test_a_latecomer_joins_and_is_suggested_first():
    pool = OpenPool(names(4), 1)
    for _ in range(4):
        win(pool, pool.next_match())
    pool.add_entrant("late")
    assert sum("late" in (s.a, s.b) for s in pool.playable_slots()) == 4
    nxt = pool.next_match()
    assert "late" in (nxt.a, nxt.b)
    with pytest.raises(ValueError):
        pool.add_entrant("late")


def test_slot_ids_are_the_pair_so_a_voided_match_is_played_again_under_its_own_id():
    pool = OpenPool(names(3), 1)
    sid = beat(pool, "p02", "p00")
    assert sid == "pool-0-2"
    with pytest.raises(ValueError):
        pool.record_result(Result(sid, "p00", (1, 0)))
    pool.void_result(sid)
    assert sid in [s.slot_id for s in pool.playable_slots()]
    assert pool.played() == {"p00": 0, "p01": 0, "p02": 0}
    with pytest.raises(ValueError):
        pool.void_result(sid)


@pytest.mark.parametrize("slot_id, winner", [("pool-0-9", "p00"), ("pool-1-0", "p00"), ("pool-1-1", "p01"),
                                             ("pool-0-1", "p02"), ("po-se-r1-m0", "p00"), ("nonsense", "p00")])
def test_a_result_that_fits_no_pair_is_refused(slot_id, winner):
    pool = OpenPool(names(3), 1)
    with pytest.raises(ValueError):
        pool.record_result(Result(slot_id, winner, (1, 0)))


def test_leaving_early_gives_nobody_a_win():
    pool = OpenPool(names(4), 1)
    beat(pool, "p00", "p01")
    pool.retire_entrant("p00")
    assert pool.retire("p00") == []                    # no walkovers in the pool
    assert all("p00" not in (s.a, s.b) for s in pool.playable_slots())
    rows = {r["entrant"]: r for r in pool.standings()}
    assert (rows["p00"]["wins"], rows["p00"]["left"]) == (1, True)
    assert (rows["p02"]["wins"], rows["p02"]["left"]) == (0, False)
    assert pool.seeds() == ["p01", "p02", "p03"]       # one played game ranks above none


# -- the table ----------------------------------------------------------------------------------

def table_of(records):
    """The table order for a list of (wins, losses), against opponents who only fill the games up."""
    ids = names(len(records))
    pool = OpenPool(ids + ["x%d" % i for i in range(8)], 1)
    for eid, (w, l) in zip(ids, records):
        for i in range(w + l):
            beat(pool, *((eid, "x%d" % i) if i < w else ("x%d" % i, eid)))
    return [records[ids.index(r["entrant"])] for r in pool.standings() if r["entrant"] in ids]


def test_the_table_is_fair_when_some_played_more():
    want = [(4, 0), (2, 0), (4, 1), (3, 1), (2, 1), (1, 0), (0, 0)]
    shuffled = list(want)
    for seed in range(5):
        random.Random(seed).shuffle(shuffled)
        assert table_of(shuffled) == want


def test_one_game_counts_in_full_until_somebody_has_two():
    pool = OpenPool(names(4), 1)
    beat(pool, "p02", "p00")
    rows = pool.standings()
    assert rows[0]["entrant"] == "p02" and rows[0]["qualified"] is True
    beat(pool, "p01", "p00")
    beat(pool, "p03", "p00")                           # p00 has three games now, the others one
    assert [r["qualified"] for r in pool.standings()] == [True, False, False, False]


def test_two_players_level_are_split_by_their_own_match():
    pool = OpenPool(names(4), 1)
    beat(pool, "p01", "p00")
    beat(pool, "p00", "p02")
    beat(pool, "p03", "p01")                           # p00 and p01 are both 1-1, level on legs
    order = [r["entrant"] for r in pool.standings()]
    assert order.index("p01") < order.index("p00")


def test_leg_difference_counts_per_game():
    pool = OpenPool(names(6), 2)
    beat(pool, "p01", "p02", (2, 0))
    beat(pool, "p01", "p03", (2, 0))
    beat(pool, "p00", "p02", (2, 1))
    beat(pool, "p00", "p03", (2, 1))
    order = [r["entrant"] for r in pool.standings()]
    assert order[:2] == ["p01", "p00"]
    assert pool.standings()[0]["leg_diff"] == 4


# -- playoffs, picked on the evening -------------------------------------------------------------

def played_pool(n, legs=1):
    """Everybody met everybody; whoever joined earlier won: the seeds are the join order."""
    pool = OpenPool(names(n), legs)
    while (s := pool.next_match()) is not None:
        win(pool, s, min(s.a, s.b))
    return pool


@pytest.mark.parametrize("size, matches", [(2, 1), (4, 3), (8, 7)])
def test_playoffs_of_every_size_finish(size, matches):
    pool = played_pool(9)
    assert pool.seeds()[:size] == names(size)
    pool.start_playoffs(size, 2, final_legs_to_win=3)
    assert pool.phase == "playoffs" and pool.is_complete() is False
    n = 0
    while (s := pool.next_match()) is not None:
        assert s.slot_id.startswith("po-")
        assert s.legs_to_win == (3 if n == matches - 1 else 2)
        win(pool, s, min(s.a, s.b))
        n += 1
    assert n == matches and pool.is_complete()
    rows = pool.standings()
    assert [r["rank"] for r in rows] == list(range(1, 10))
    assert rows[0]["entrant"] == "p00" and rows[0]["note"] == "winner"
    assert [r["entrant"] for r in rows[size:]] == names(9)[size:]


def test_the_top_two_can_only_meet_in_the_final():
    pool = played_pool(5)
    pool.start_playoffs(4, 1)
    assert pairs(pool.playable_slots()) == [frozenset(("p00", "p03")), frozenset(("p01", "p02"))]


def test_crowning_the_leader_ends_it_at_once():
    pool = played_pool(3)
    pool.start_playoffs(0, 1)
    assert pool.is_complete() and pool.playable_slots() == []
    assert [(r["entrant"], r["note"]) for r in pool.standings()] == [
        ("p00", "winner"), ("p01", ""), ("p02", "")]


def test_whoever_left_is_not_crowned_and_not_seeded():
    pool = played_pool(5)
    pool.retire_entrant("p00")
    assert pool.standings()[0]["entrant"] == "p00"     # the table stays honest
    assert pool.seeds() == ["p01", "p02", "p03", "p04"]
    crowned = played_pool(5)
    crowned.retire_entrant("p00")
    crowned.start_playoffs(0, 1)
    assert crowned.standings()[0]["entrant"] == "p01"
    pool.start_playoffs(4, 1)
    assert all("p00" not in (s.a, s.b) for s in pool.playable_slots())


def test_a_crown_needs_a_played_match():
    with pytest.raises(ValueError):
        OpenPool(names(3), 1).start_playoffs(0, 1)


@pytest.mark.parametrize("kw", [{"size": 3}, {"size": 8}, {"size": -1}, {"size": 2, "bronze": True},
                                {"size": 4, "legs_to_win": 0}, {"size": 4, "seeds": ["p00", "p00", "p01", "p02"]},
                                {"size": 4, "seeds": ["p00", "p01", "p02", "ghost"]}, {"size": 4, "seeds": ["p00"]}])
def test_playoffs_that_cannot_be_played_are_refused(kw):
    pool = played_pool(5)
    with pytest.raises(ValueError):
        pool.start_playoffs(**{"legs_to_win": 1, **kw})
    assert pool.phase == "pool" and pool.next_match() is None


def test_playoffs_close_the_pool():
    pool = OpenPool(names(5), 1)
    sid = beat(pool, "p00", "p01")
    pool.start_playoffs(4, 1)
    with pytest.raises(ValueError):
        pool.add_entrant("late")
    with pytest.raises(ValueError):
        pool.void_result(sid)                          # it decided who is seeded where
    with pytest.raises(ValueError):
        pool.record_result(Result("pool-2-3", "p02", (1, 0)))
    with pytest.raises(ValueError):
        pool.start_playoffs(2, 1)


def test_the_seeds_that_were_frozen_are_the_ones_used():
    pool = played_pool(5)
    pool.start_playoffs(4, 1, seeds=["p03", "p02", "p01", "p00"])
    assert pairs(pool.playable_slots()) == [frozenset(("p03", "p00")), frozenset(("p02", "p01"))]


def test_third_place_is_offered_before_the_final_and_must_be_played():
    pool = played_pool(4)
    pool.start_playoffs(4, 1, bronze=True)
    for s in pool.playable_slots():
        win(pool, s, min(s.a, s.b))
    assert [s.slot_id for s in pool.playable_slots()] == ["po-bronze", "po-se-r2-m0"]
    win(pool, pool.playable_slots()[1])
    assert pool.is_complete() is False
    win(pool, pool.next_match(), "p03")
    assert pool.is_complete()
    assert [r["entrant"] for r in pool.standings()] == ["p00", "p01", "p03", "p02"]


def test_a_playoff_match_can_be_voided_until_the_next_one_is_played():
    pool = played_pool(4)
    pool.start_playoffs(4, 1, bronze=True)
    for s in pool.playable_slots():
        win(pool, s, min(s.a, s.b))
    pool.void_result("po-se-r1-m1")
    assert [s.slot_id for s in pool.playable_slots()] == ["po-se-r1-m1"]
    win(pool, pool.next_match(), "p01")
    win(pool, pool.next_match())                       # third place
    with pytest.raises(ValueError):
        pool.void_result("po-se-r1-m1")                # its loser has played on
    pool.void_result("po-bronze")
    pool.void_result("po-se-r1-m1")


def test_leaving_in_the_playoffs_is_a_walkover():
    pool = played_pool(4)
    pool.start_playoffs(4, 2, bronze=True)
    pool.retire_entrant("p03")
    wave = pool.retire("p03")
    assert wave == [Result("po-se-r1-m0", "p00", (0, 0))]
    pool.record_result(wave[0])
    assert pool.retire("p03") == []
    win(pool, pool.next_match(), "p01")                # p01 - p02: p02 meets p03 for third place
    assert pool.retire("p03") == [Result("po-bronze", "p02", (0, 0))]


def test_who_can_still_leave():
    pool = played_pool(5)
    assert all(pool.still_in(e) for e in names(5))
    pool.start_playoffs(4, 1, bronze=True)
    assert not pool.still_in("p04")                    # not in the playoffs
    for s in pool.playable_slots():
        win(pool, s, min(s.a, s.b))
    assert all(pool.still_in(e) for e in names(4))     # the semi-final losers play for third
    win(pool, pool.next_match(), "p02")
    assert not pool.still_in("p02") and not pool.still_in("p03") and pool.still_in("p00")


def test_state_says_what_the_page_needs():
    pool = played_pool(4)
    s = pool.state()
    assert s["format"] == "open_pool" and s["phase"] == "pool" and s["playoffs"] is None
    assert len(s["results"]) == 6 and s["complete"] is False
    assert s["open_pairs"] == 0
    pool.start_playoffs(4, 1, bronze=True)
    po = pool.state()["playoffs"]
    assert (po["size"], po["n_rounds"], po["bronze"]) == (4, 2, True)
    assert po["rounds"][0] == ["p00", "p03", "p01", "p02"]
    win(pool, pool.next_match())
    po = pool.state()["playoffs"]
    assert po["results"] == {"po-se-r1-m0": {"winner": "p00", "legs": [1, 0]}}
