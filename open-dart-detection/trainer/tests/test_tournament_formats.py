"""Format engine property tests. The engine is pure: no I/O, no clock, no randomness."""
import itertools
import pytest

from trainer.tournament.formats import Result, SingleElim, RoundRobin, make_format


def play_out(fmt, pick=lambda s: s.a):
    """Play every offered slot to completion; return ordered list of played slot_ids."""
    played = []
    while (s := fmt.next_match()) is not None:
        fmt.record_result(Result(s.slot_id, pick(s), (s.legs_to_win, 0)))
        played.append(s.slot_id)
    return played


def test_single_elim_4_players_completes():
    f = SingleElim(["a", "b", "c", "d"], legs_to_win=2)
    assert f.byes() == []
    played = play_out(f)                        # first-listed always wins
    assert played == ["se-r1-m0", "se-r1-m1", "se-r2-m0"]
    assert f.is_complete()
    assert f.standings()[0]["entrant"] == "a"


def test_single_elim_bye_is_explicit_fact():
    f = SingleElim(["a", "b", "c"], legs_to_win=1)
    # seed 1 had no opponent — advanced by fact, not magic (top seed gets the bye)
    assert f.byes() == [("se-r1-m0", "a")]
    s = f.next_match()
    assert (s.a, s.b) == ("b", "c")
    f.record_result(Result(s.slot_id, "b", (1, 0)))
    final = f.next_match()
    assert {final.a, final.b} == {"a", "b"}


def test_single_elim_final_uses_final_legs():
    f = SingleElim(["a", "b", "c", "d"], legs_to_win=1, final_legs_to_win=3)
    r1 = f.next_match()
    assert r1.legs_to_win == 1 and r1.ranked_allowed is False   # first-to-1: never ranked
    play_out(f)                                  # walk to the end…
    f2 = SingleElim(["a", "b", "c", "d"], legs_to_win=1, final_legs_to_win=3)
    for _ in range(2):
        s = f2.next_match()
        f2.record_result(Result(s.slot_id, s.a, (1, 0)))
    final = f2.next_match()
    assert final.slot_id == "se-r2-m0" and final.legs_to_win == 3 and final.ranked_allowed


def test_void_reopens_exactly_one_slot():
    f = SingleElim(["a", "b", "c", "d"], legs_to_win=1)
    s = f.next_match()
    f.record_result(Result(s.slot_id, "a", (1, 0)))
    f.void_result(s.slot_id)
    assert f.next_match().slot_id == s.slot_id   # offered again


def test_void_blocked_when_downstream_played():
    f = SingleElim(["a", "b", "c", "d"], legs_to_win=1)
    play_out(f)
    with pytest.raises(ValueError):
        f.void_result("se-r1-m0")               # the final consumed a's win already


def test_retire_is_pure_and_wave_based():
    f = SingleElim(["a", "b", "c", "d"], legs_to_win=1)
    recorded = []
    while (wave := f.retire("b")):
        for w in wave:
            f.record_result(w)                 # the CALLER records — retire() itself is pure
            recorded.append(w)
    assert [w.winner for w in recorded] == ["c"]   # standard seats: 1v4, 2v3
    assert f.retire("b") == []                 # nothing left, nothing re-offered
    play_out(f)
    assert f.is_complete()


@pytest.mark.parametrize("n", range(2, 17))
def test_every_field_size_completes_and_places_everyone(n):
    ids = ["p%02d" % i for i in range(n)]
    f = SingleElim(ids, legs_to_win=1)
    for slot_id, ent in f.byes():
        assert ent in ids
    play_out(f)
    assert f.is_complete()
    placed = {row["entrant"] for row in f.standings()}
    assert placed == set(ids)


def test_make_format_factory():
    f = make_format("single_elim", ["a", "b"], 2)
    assert isinstance(f, SingleElim)
    with pytest.raises(ValueError):
        make_format("swiss", ["a", "b"], 2)


def test_round_robin_schedule_all_pairs_once():
    f = RoundRobin(["a", "b", "c", "d"], legs_to_win=1)
    seen = set()
    while (s := f.next_match()) is not None:
        seen.add(frozenset((s.a, s.b)))
        f.record_result(Result(s.slot_id, s.a, (1, 0)))
    assert seen == {frozenset(p) for p in itertools.combinations("abcd", 2)}
    assert f.is_complete()


def test_round_robin_tiebreak_head_to_head():
    f = RoundRobin(["a", "b", "c"], legs_to_win=1)
    while (s := f.next_match()) is not None:
        order = {"a": 0, "b": 1, "c": 2}
        winner = s.a if order[s.a] < order[s.b] else s.b
        f.record_result(Result(s.slot_id, winner, (1, 0)))
    rows = f.standings()
    assert [r["entrant"] for r in rows] == ["a", "b", "c"]
    assert f.is_complete() and f.next_match() is None


def test_round_robin_full_tie_schedules_deciding_leg():
    f = RoundRobin(["a", "b", "c"], legs_to_win=1)
    cycle = {frozenset("ab"): "a", frozenset("bc"): "b", frozenset("ac"): "c"}
    while (s := f.next_match()) is not None and not s.slot_id.startswith("rr-tb"):
        f.record_result(Result(s.slot_id, cycle[frozenset((s.a, s.b))], (1, 0)))
    tb = f.next_match()
    assert tb is not None and tb.slot_id == "rr-tb-0"
    assert tb.legs_to_win == 1 and tb.ranked_allowed is False
    assert not f.is_complete()
    assert any(r["note"] == "TBD — deciding leg" for r in f.standings())
    f.record_result(Result(tb.slot_id, tb.a, (1, 0)))
    while (s := f.next_match()) is not None:
        f.record_result(Result(s.slot_id, s.a, (1, 0)))
    assert f.is_complete()


def test_round_robin_retire_walks_over():
    f = RoundRobin(["a", "b", "c"], legs_to_win=1)
    wo = f.retire("c")
    assert all(w.winner in ("a", "b") for w in wo) and len(wo) == 2
    for w in wo:
        f.record_result(w)
    assert f.retire("c") == []


from trainer.tournament.formats import DoubleElim


def losses(fmt, entrant):
    n = 0
    for res in fmt.results.values():
        loser = fmt.loser_of(res)
        if loser == entrant:
            n += 1
    return n


@pytest.mark.parametrize("n", [2, 3, 4, 5, 8])
def test_double_elim_invariants(n):
    ids = ["p%d" % i for i in range(n)]
    f = DoubleElim(ids, legs_to_win=1)
    # safety against infinite loops
    steps = 0
    while (s := f.next_match()) is not None:
        f.record_result(Result(s.slot_id, s.a, (1, 0)))
        steps += 1
        assert steps < 200, "hung at n=%d seats=%s" % (n, f.seats)
    assert f.is_complete()
    champ = f.standings()[0]["entrant"]
    for e in ids:
        if e == champ:
            assert losses(f, e) <= 1
        else:
            assert 1 <= losses(f, e) <= 2


def test_double_elim_gf_loser_stays_lost():
    f = DoubleElim(["a", "b", "c", "d"], legs_to_win=1)
    while (s := f.next_match()) is not None:
        winner = s.b if s.slot_id == "gf" else s.a
        f.record_result(Result(s.slot_id, winner, (1, 0)))
    assert f.is_complete()
    assert f.next_match() is None


def test_double_elim_gf_uses_final_legs():
    f = DoubleElim(["a", "b", "c", "d"], legs_to_win=1, final_legs_to_win=3)
    while (s := f.next_match()) is not None:
        if s.slot_id == "gf":
            assert s.legs_to_win == 3 and s.ranked_allowed
        f.record_result(Result(s.slot_id, s.a, (s.legs_to_win, 0)))


def test_standings_carry_w_l_all_formats():
    """(after the first completed tournament): standings should read W/L.
    Every format's rows carry wins+losses; a completed bracket's winner is losslessly counted."""
    se = SingleElim(["a", "b", "c", "d"], legs_to_win=1)
    play_out(se)
    rows = {r["entrant"]: r for r in se.standings()}
    assert rows["a"]["wins"] == 2 and rows["a"]["losses"] == 0        # champion: 2-0
    assert rows["b"]["wins"] == 1 and rows["b"]["losses"] == 1        # runner-up: 1-1 (1v4, 2v3)
    assert rows["d"]["wins"] == 0 and rows["d"]["losses"] == 1

    rr = RoundRobin(["a", "b", "c"], legs_to_win=1)
    while (s := rr.next_match()) is not None:
        rr.record_result(Result(s.slot_id, s.a, (1, 0)))
    for r in rr.standings():
        assert r["wins"] + r["losses"] == 2                           # everyone played everyone

    de = DoubleElim(["a", "b", "c", "d"], legs_to_win=1)
    while (s := de.next_match()) is not None:
        de.record_result(Result(s.slot_id, s.a, (1, 0)))
    top = de.standings()[0]
    assert top["note"] == "winner" and top["losses"] <= 1
