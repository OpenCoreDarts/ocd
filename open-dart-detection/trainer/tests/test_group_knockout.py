"""GroupKnockout (online cups): group stage(s) -> deciders -> semis -> final.

The engine stays pure: these tests drive it only through record_result / void_result / retire /
set_tiebreak_stats and read it back through playable_matches / standings / state."""
import json

import pytest

from trainer.tournament.formats import (OFFLINE_FORMATS, DoubleElim, GroupKnockout, Result,
                                        RoundRobin, SingleElim, Slot, make_format)

P8 = ["s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8"]


def win(fmt, sid, winner, legs=None):
    s = {x.slot_id: x for x in fmt.playable_matches()}.get(sid)
    lw = legs if legs is not None else ((s.legs_to_win, 0) if s else (1, 0))
    fmt.record_result(Result(sid, winner, lw))


def play_out(fmt, pick=lambda s: s.a):
    played = []
    while (s := fmt.next_match()) is not None:
        fmt.record_result(Result(s.slot_id, pick(s), (s.legs_to_win, 0)))
        played.append(s.slot_id)
        assert len(played) < 200
    return played


def group_pair(fmt, a, b):
    for sid, _k, _r, x, y in fmt.schedule:
        if {x, y} == {a, b}:
            return sid, x, y
    raise AssertionError("no match %s-%s" % (a, b))


def beat(fmt, w, l, legs=(2, 0)):
    sid, _x, _y = group_pair(fmt, w, l)
    fmt.record_result(Result(sid, w, legs))


# --- construction -------------------------------------------------------------------------------

def test_slot_keeps_positional_construction_and_defaults_flag():
    s = Slot("x", "a", "b", 2, True)
    assert s.higher_seed_starts is False


@pytest.mark.parametrize("n", [0, 1, 2, 9, 10])
def test_entrant_count_out_of_range_raises(n):
    with pytest.raises(ValueError):
        GroupKnockout(P8[:n] if n <= 8 else ["e%d" % i for i in range(n)], 2)


def test_four_player_round_order_is_the_spec_berger_order():
    f = GroupKnockout(["A", "B", "C", "D"], 2)
    assert [(sid, a, b) for sid, _k, _r, a, b in f.schedule] == [
        ("g0-m0", "A", "B"), ("g0-m1", "C", "D"),
        ("g0-m2", "A", "C"), ("g0-m3", "B", "D"),
        ("g0-m4", "A", "D"), ("g0-m5", "B", "C")]


@pytest.mark.parametrize("n", [3, 4, 5, 6, 7, 8])
def test_every_pair_in_a_group_plays_exactly_once_and_rounds_are_disjoint(n):
    f = GroupKnockout(P8[:n], 1)
    for k, g in enumerate(f.groups):
        pairs = [frozenset((a, b)) for _sid, kk, _r, a, b in f.schedule if kk == k]
        assert len(pairs) == len(set(pairs)) == len(g) * (len(g) - 1) // 2
        rounds = {}
        for _sid, kk, r, a, b in f.schedule:
            if kk == k:
                rounds.setdefault(r, []).extend([a, b])
        for players in rounds.values():
            assert len(players) == len(set(players))


def test_snake_seeding_two_groups():
    f = GroupKnockout(P8, 2)
    assert f.groups == [["s1", "s4", "s5", "s8"], ["s2", "s3", "s6", "s7"]]
    assert f.schedule[0][0] == "g0-m0" and any(sid.startswith("g1-m") for sid, *_ in f.schedule)
    f7 = GroupKnockout(P8[:7], 2)
    assert f7.groups == [["s1", "s4", "s5"], ["s2", "s3", "s6", "s7"]]
    f6 = GroupKnockout(P8[:6], 2)
    assert f6.groups == [["s1", "s4", "s5"], ["s2", "s3", "s6"]]
    assert GroupKnockout(P8[:5], 2).groups == [P8[:5]]


# --- full runs ----------------------------------------------------------------------------------

@pytest.mark.parametrize("n", [3, 4, 5, 6, 7, 8])
@pytest.mark.parametrize("pick", [lambda s: s.a, lambda s: s.b])
def test_complete_run(n, pick):
    f = GroupKnockout(P8[:n], 2, bronze=True)
    played = play_out(f, pick)
    assert f.is_complete()
    assert played[-1] in ("ko-final", "ko-bronze")
    assert "ko-final" in played
    rows = f.standings()
    assert sorted(r["entrant"] for r in rows) == sorted(P8[:n])
    assert [r["rank"] for r in rows] == list(range(1, n + 1))
    assert rows[0]["note"] == "winner"
    assert rows[0]["entrant"] == f.results["ko-final"].winner
    json.dumps(f.state())


def test_higher_seed_wins_everything_n8():
    f = GroupKnockout(P8, 2)
    play_out(f)
    ko = {s["slot_id"]: s for s in f.state()["knockout"]}
    assert (ko["ko-sf0"]["a"], ko["ko-sf0"]["b"]) == ("s1", "s3")   # A1 v B2
    assert (ko["ko-sf1"]["a"], ko["ko-sf1"]["b"]) == ("s2", "s4")   # B1 v A2
    assert [r["entrant"] for r in f.standings()[:2]] == ["s1", "s2"]


def test_n3_top_seed_gets_bye_to_final():
    f = GroupKnockout(["A", "B", "C"], 2)
    play_out_until_ko(f)
    assert f.byes() == [("ko-final", "A")]
    (sf,) = f.playable_matches()
    assert (sf.slot_id, sf.a, sf.b, sf.higher_seed_starts) == ("ko-sf0", "B", "C", True)
    win(f, "ko-sf0", "C")
    (final,) = f.playable_matches()
    assert (final.slot_id, final.a, final.b) == ("ko-final", "A", "C")
    win(f, "ko-final", "C")
    assert f.is_complete()
    assert [r["entrant"] for r in f.standings()] == ["C", "A", "B"]


def play_out_until_ko(f, pick=lambda s: s.a):
    while (s := f.next_match()) is not None and not s.slot_id.startswith("ko-"):
        f.record_result(Result(s.slot_id, pick(s), (s.legs_to_win, 0)))


def test_n4_straight_to_semis_higher_seed_is_a_and_starts():
    f = GroupKnockout(["A", "B", "C", "D"], 2)
    play_out_until_ko(f, pick=lambda s: s.b)    # lower seed wins every group match: D, C, B, A
    sf = {s.slot_id: s for s in f.playable_matches()}
    assert set(sf) == {"ko-sf0", "ko-sf1"}
    assert (sf["ko-sf0"].a, sf["ko-sf0"].b) == ("D", "A")    # #1 v #4
    assert (sf["ko-sf1"].a, sf["ko-sf1"].b) == ("C", "B")    # #2 v #3
    assert all(s.higher_seed_starts for s in sf.values())
    assert f.byes() == []


def test_seed_adv_semis_off_clears_the_flag():
    f = GroupKnockout(["A", "B", "C", "D"], 2, seed_adv_semis=False)
    play_out_until_ko(f)
    assert not any(s.higher_seed_starts for s in f.playable_matches())


def test_n5_top_four_go_through():
    f = GroupKnockout(P8[:5], 1)
    play_out_until_ko(f)
    sf = {s.slot_id: (s.a, s.b) for s in f.playable_matches()}
    assert sf == {"ko-sf0": ("s1", "s4"), "ko-sf1": ("s2", "s3")}
    assert f.standings()[-1]["entrant"] == "s5"


def test_knockout_not_offered_before_group_stage_complete():
    f = GroupKnockout(["A", "B", "C", "D"], 2)
    for s in list(f.playable_matches())[:1]:
        win(f, s.slot_id, s.a)
    assert not any(s.slot_id.startswith("ko-") for s in f.playable_matches())
    assert not any(k["a"] for k in f.state()["knockout"])


# --- legs ---------------------------------------------------------------------------------------

def test_ko_and_final_legs():
    f = GroupKnockout(["A", "B", "C", "D"], 2, final_legs_to_win=4, ko_legs_to_win=3, bronze=True)
    assert all(s.legs_to_win == 2 and s.ranked_allowed for s in f.playable_matches())
    play_out_until_ko(f)
    assert {s.legs_to_win for s in f.playable_matches()} == {3}
    win(f, "ko-sf0", "A")
    win(f, "ko-sf1", "B")
    legs = {s.slot_id: s.legs_to_win for s in f.playable_matches()}
    assert legs == {"ko-bronze": 3, "ko-final": 4}


def test_final_defaults_to_ko_legs():
    f = GroupKnockout(["A", "B", "C"], 1, ko_legs_to_win=3)
    play_out_until_ko(f)
    win(f, "ko-sf0", "B")
    (final,) = f.playable_matches()
    assert final.legs_to_win == 3 and final.ranked_allowed


def test_bronze_match():
    f = GroupKnockout(["A", "B", "C", "D"], 1, bronze=True)
    play_out_until_ko(f)
    win(f, "ko-sf0", "D")
    win(f, "ko-sf1", "B")
    sl = {s.slot_id: (s.a, s.b) for s in f.playable_matches()}
    assert sl == {"ko-bronze": ("A", "C"), "ko-final": ("D", "B")}
    win(f, "ko-final", "D")
    assert not f.is_complete()                 # bronze still open
    win(f, "ko-bronze", "C")
    assert f.is_complete()
    assert [r["entrant"] for r in f.standings()] == ["D", "B", "C", "A"]


def test_bronze_needs_two_semis():
    f = GroupKnockout(["A", "B", "C"], 1, bronze=True)
    play_out(f)
    assert f.is_complete() and "ko-bronze" not in f.results
    assert all(k["slot_id"] != "ko-bronze" for k in f.state()["knockout"])


# --- ranking and deciders -----------------------------------------------------------------------

def cycle3(f, a, b, c):
    beat(f, a, b)
    beat(f, b, c)
    beat(f, c, a)


def test_n3_cycle_schedules_deciders_for_the_bye():
    f = GroupKnockout(["A", "B", "C"], 2)
    cycle3(f, "A", "B", "C")
    (d,) = f.playable_matches()
    assert (d.slot_id, d.a, d.b, d.legs_to_win, d.ranked_allowed) == ("g0-tb-0", "B", "C", 1, False)
    assert any(r["note"].startswith("TBD") for r in f.standings())
    assert f.byes() == []
    f.record_result(Result("g0-tb-0", "C", (1, 0)))
    (d,) = f.playable_matches()
    assert (d.slot_id, d.a, d.b) == ("g0-tb-1", "A", "C")
    f.record_result(Result("g0-tb-1", "C", (1, 0)))
    assert f.byes() == [("ko-final", "C")]
    (sf,) = f.playable_matches()
    assert (sf.slot_id, sf.a, sf.b) == ("ko-sf0", "A", "B")   # rest ordered by seed


def test_head_to_head_orders_a_two_way_tie():
    # A, B both 2 wins? impossible in a 3-group; use 4: A beats B; B, A tie on wins+diff.
    f = GroupKnockout(["A", "B", "C", "D"], 2)
    beat(f, "B", "A")
    beat(f, "A", "C")
    beat(f, "A", "D")
    beat(f, "B", "C", (2, 1))
    beat(f, "D", "B", (2, 1))
    beat(f, "C", "D")
    # A: 2 wins, diff +2; B: 2 wins, diff +2-... compute: B: +2 +1 -1 = +2. Equal -> h2h B.
    order = [r["entrant"] for r in f.standings()]
    assert order[:2] == ["B", "A"]


def test_leg_diff_before_head_to_head():
    f = GroupKnockout(["A", "B", "C", "D"], 2)
    beat(f, "B", "A", (2, 1))       # B wins h2h ...
    beat(f, "A", "C")
    beat(f, "A", "D")
    beat(f, "C", "B")               # ... but B has the worse leg diff
    beat(f, "B", "D", (2, 1))
    beat(f, "C", "D")
    order = [r["entrant"] for r in f.standings()]
    assert order.index("A") < order.index("B")


def test_average_breaks_a_cycle_and_no_decider_is_needed():
    f = GroupKnockout(["A", "B", "C"], 2)
    cycle3(f, "A", "B", "C")
    f.set_tiebreak_stats({"A": 40.0, "B": 45.0, "C": 50.0})
    assert f.byes() == [("ko-final", "C")]
    (sf,) = f.playable_matches()
    assert (sf.a, sf.b) == ("B", "A")


def test_missing_average_is_not_usable():
    f = GroupKnockout(["A", "B", "C"], 2)
    cycle3(f, "A", "B", "C")
    f.set_tiebreak_stats({"A": 40.0, "C": 50.0})
    assert f.playable_matches()[0].slot_id == "g0-tb-0"


def test_tie_that_changes_nothing_orders_by_seed_without_decider():
    # Cycle, but averages only separate the top: B/C stay tied for #2/#3 (both play the semi).
    f = GroupKnockout(["A", "B", "C"], 2)
    cycle3(f, "A", "B", "C")
    f.set_tiebreak_stats({"A": 60.0, "B": 50.0, "C": 50.0})
    (sf,) = f.playable_matches()
    assert (sf.slot_id, sf.a, sf.b) == ("ko-sf0", "B", "C")
    assert not any(r["note"] for r in f.standings())


def test_n4_never_needs_a_decider():
    f = GroupKnockout(["A", "B", "C", "D"], 1)
    cycle3(f, "A", "B", "C")
    beat(f, "A", "D", (1, 0))
    beat(f, "B", "D", (1, 0))
    beat(f, "C", "D", (1, 0))
    assert {s.slot_id for s in f.playable_matches()} == {"ko-sf0", "ko-sf1"}


def test_stats_before_or_after_results_give_the_same_state():
    def run(stats_first):
        f = GroupKnockout(["A", "B", "C"], 2)
        if stats_first:
            f.set_tiebreak_stats({"A": 60.0, "B": 60.0, "C": 50.0})
        cycle3(f, "A", "B", "C")
        # A/B tied on everything incl. average, straddling the bye: one decider A v B
        f.record_result(Result("g0-tb-0", "B", (1, 0)))
        if not stats_first:
            f.set_tiebreak_stats({"A": 60.0, "B": 60.0, "C": 50.0})
        f.set_tiebreak_stats({"A": 60.0, "B": 60.0, "C": 50.0})   # idempotent
        return f
    a, b = run(True), run(False)
    assert a.state() == b.state()
    assert a.byes() == [("ko-final", "B")]
    assert [s.slot_id for s in a.playable_matches()] == ["ko-sf0"]


def test_n6_cycle_schedules_decider_for_the_cut():
    f = GroupKnockout(P8[:6], 2)                 # group A = s1, s4, s5
    cycle3(f, "s1", "s4", "s5")
    for sid, k, _r, a, _b in f.schedule:
        if k == 1:
            f.record_result(Result(sid, a, (2, 0)))
    ds = [s for s in f.playable_matches() if "-tb-" in s.slot_id]
    assert [(s.slot_id, s.a, s.b) for s in ds] == [("g0-tb-0", "s1", "s4")]
    assert not any(s.slot_id.startswith("ko-") for s in f.playable_matches())
    f.record_result(Result("g0-tb-0", "s1", (1, 0)))   # s1 safe; s4 must beat s5
    (d,) = f.playable_matches()
    assert (d.slot_id, d.a, d.b) == ("g0-tb-1", "s4", "s5")
    f.record_result(Result("g0-tb-1", "s5", (1, 0)))   # s4 out
    sf = {s.slot_id: (s.a, s.b) for s in f.playable_matches()}
    assert sf == {"ko-sf0": ("s1", "s3"), "ko-sf1": ("s2", "s5")}
    assert f.standings()[-1]["entrant"] in ("s4", "s6")


def _n5_bottom_cycle(f):
    for top in ("s1", "s2"):
        for other in ("s3", "s4", "s5"):
            beat(f, top, other)
    beat(f, "s1", "s2")
    cycle3(f, "s3", "s4", "s5")


def test_n5_three_way_bottom_tie_straddling_the_cut():
    f = GroupKnockout(P8[:5], 2)
    _n5_bottom_cycle(f)
    (d,) = f.playable_matches()
    assert (d.slot_id, d.a, d.b) == ("g0-tb-0", "s3", "s4")


def test_n5_fourth_fifth_cut_line_decider():
    f = GroupKnockout(P8[:5], 2)
    _n5_bottom_cycle(f)
    f.set_tiebreak_stats({"s1": 70, "s2": 60, "s3": 50.0, "s4": 40.0, "s5": 40.0})
    (d,) = f.playable_matches()
    assert (d.slot_id, d.a, d.b) == ("g0-tb-0", "s4", "s5")
    f.record_result(Result("g0-tb-0", "s5", (1, 0)))
    sf = {s.slot_id: (s.a, s.b) for s in f.playable_matches()}
    assert sf == {"ko-sf0": ("s1", "s5"), "ko-sf1": ("s2", "s3")}
    assert f.standings()[-1]["entrant"] == "s4"


def test_voided_decider_reopens_the_deadlock():
    f = GroupKnockout(["A", "B", "C"], 2)
    cycle3(f, "A", "B", "C")
    f.record_result(Result("g0-tb-0", "B", (1, 0)))
    with pytest.raises(ValueError):
        f.void_result("g0-m0")                  # a decider depends on it — void that first
    f.void_result("g0-tb-0")
    assert [s.slot_id for s in f.playable_matches()] == ["g0-tb-0"]


def test_decider_result_for_another_deadlock_is_ignored():
    f = GroupKnockout(["A", "B", "C"], 2)
    cycle3(f, "A", "B", "C")
    f.record_result(Result("g0-tb-0", "A", (1, 0)))   # A is not in g0-tb-0 (B v C)
    assert f.state()["ignored_results"] == ["g0-tb-0"]
    assert [s.slot_id for s in f.playable_matches()] == ["g0-tb-0"]
    f.record_result(Result("g0-tb-0", "B", (1, 0)))   # replaces the ignored one
    assert f.state()["ignored_results"] == []


# --- playable_matches ---------------------------------------------------------------------------

def test_playable_matches_round_one_and_busy():
    f = GroupKnockout(["A", "B", "C", "D"], 2)
    assert [(s.slot_id, s.a, s.b) for s in f.playable_matches()] == [
        ("g0-m0", "A", "B"), ("g0-m1", "C", "D")]
    busy = f.playable_matches({"A"})
    assert busy and all("A" not in (s.a, s.b) for s in busy)
    assert f.next_match().slot_id == "g0-m0"


def test_playable_matches_on_existing_formats():
    se = SingleElim(["a", "b", "c", "d"], 1)
    assert [s.slot_id for s in se.playable_matches()] == ["se-r1-m0", "se-r1-m1"]
    assert [s.slot_id for s in se.playable_matches({"a"})] == ["se-r1-m1"]
    rr = RoundRobin(["a", "b", "c", "d"], 1)
    got = rr.playable_matches()
    assert got[0] == rr.next_match()
    players = [p for s in got for p in (s.a, s.b)]
    assert len(players) == len(set(players)) == 4
    de = DoubleElim(["a", "b", "c", "d"], 1)
    assert [s.slot_id for s in de.playable_matches()] == ["wb-r1-m0", "wb-r1-m1"]


# --- retire / void ------------------------------------------------------------------------------

def record_all(f, results):
    for r in results:
        f.record_result(r)


def test_retire_before_knockout():
    f = GroupKnockout(["A", "B", "C", "D"], 2)
    out = f.retire("D")
    assert sorted(r.slot_id for r in out) == ["g0-m1", "g0-m3", "g0-m4"]
    assert all(r.legs == (0, 0) and r.winner != "D" for r in out)
    record_all(f, out)
    assert f.retire("D") == []
    play_out_until_ko(f)
    sf0 = next(s for s in f.playable_matches() if s.slot_id == "ko-sf0")
    assert sf0.b == "D"                         # D still went through as #4 (all 4 advance)
    (wo,) = f.retire("D")
    assert (wo.slot_id, wo.winner, wo.legs) == ("ko-sf0", sf0.a, (0, 0))


def test_retire_during_knockout():
    f = GroupKnockout(["A", "B", "C", "D"], 2)
    play_out_until_ko(f)
    win(f, "ko-sf0", "A")
    win(f, "ko-sf1", "B")
    (wo,) = f.retire("B")
    assert (wo.slot_id, wo.winner) == ("ko-final", "A")
    f.record_result(wo)
    assert f.is_complete()


def test_void_result_rules():
    f = GroupKnockout(["A", "B", "C", "D"], 2)
    with pytest.raises(ValueError):
        f.void_result("g0-m0")
    play_out_until_ko(f)
    win(f, "ko-sf0", "A")
    with pytest.raises(ValueError):
        f.void_result("g0-m0")                  # knockout already played on top of it
    win(f, "ko-sf1", "B")
    win(f, "ko-final", "A")
    with pytest.raises(ValueError):
        f.void_result("ko-sf0")
    f.void_result("ko-final")
    f.void_result("ko-sf0")
    f.void_result("ko-sf1")
    f.void_result("g0-m0")
    assert [s.slot_id for s in f.playable_matches()] == ["g0-m0"]


def test_record_result_rejects_bad_input():
    f = GroupKnockout(["A", "B", "C", "D"], 2)
    with pytest.raises(ValueError):
        f.record_result(Result("g0-m0", "C", (2, 0)))
    with pytest.raises(ValueError):
        f.record_result(Result("nope", "A", (2, 0)))
    with pytest.raises(ValueError):
        f.record_result(Result("ko-bronze", "A", (2, 0)))   # bronze off
    f.record_result(Result("g0-m0", "A", (2, 0)))
    with pytest.raises(ValueError):
        f.record_result(Result("g0-m0", "A", (2, 0)))


# --- factory / offline --------------------------------------------------------------------------

def test_make_format_passes_params():
    f = make_format("group_knockout", ["A", "B", "C", "D"], 2, 3, ko_legs_to_win=2, bronze=True,
                    seed_adv_semis=False)
    assert isinstance(f, GroupKnockout) and f.bronze and not f.seed_adv_semis
    assert f.final_legs_to_win == 3
    with pytest.raises(TypeError):
        make_format("single_elim", ["a", "b"], 2, bronze=True)


def test_offline_formats_exclude_group_knockout(tmp_path):
    from trainer.tests.test_tournament_runner import StubPipe, stub_ctx
    from trainer.tournament.runner import TournamentRunner
    assert OFFLINE_FORMATS == ("single_elim", "round_robin", "double_elim", "open_pool", "open_doubles",
                               "groups_finals")
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    with pytest.raises(ValueError, match="group_knockout"):
        r.create("cup", "group_knockout", legs_to_win=2)


def test_state_is_json_and_shaped():
    f = GroupKnockout(P8[:6], 2)
    st = f.state()
    json.dumps(st)
    assert st["format"] == "group_knockout"
    for key in ("groups", "schedule", "results", "deciders", "knockout", "standings", "complete"):
        assert key in st


# --- the hub's fold: every result first, then set_tiebreak_stats -------------------------------

def _replay(n, history, stats, stats_first):
    f = GroupKnockout(P8[:n], 2)
    if stats_first:
        f.set_tiebreak_stats(stats)
    for r in history:
        f.record_result(r)
    if not stats_first:
        f.set_tiebreak_stats(stats)
    return f


def _live_history(n, group_results, stats):
    """Play live (stats always current), return the Results in the order they were recorded."""
    f = GroupKnockout(P8[:n], 2)
    f.set_tiebreak_stats(stats)
    hist = list(group_results)
    for r in hist:
        f.record_result(r)
    while (s := f.next_match()) is not None:
        r = Result(s.slot_id, s.b, (s.legs_to_win, 0))
        f.record_result(r)
        hist.append(r)
    assert f.is_complete()
    return hist


def test_hub_fold_n3_averages_decide_bye_and_semi():
    f0 = GroupKnockout(P8[:3], 2)
    cycle3(f0, "s1", "s2", "s3")
    stats = {"s1": 40.0, "s2": 45.0, "s3": 50.0}
    hist = _live_history(3, list(f0.results.values()), stats)
    assert [r.slot_id for r in hist][-2:] == ["ko-sf0", "ko-final"]
    a, b = _replay(3, hist, stats, True), _replay(3, hist, stats, False)
    assert a.state() == b.state() and a.is_complete() and a.state()["ignored_results"] == []


def test_hub_fold_n6_averages_shrink_the_deadlock():
    f0 = GroupKnockout(P8[:6], 2)
    cycle3(f0, "s1", "s4", "s5")
    for sid, k, _r, x, _y in f0.schedule:
        if k == 1:
            f0.record_result(Result(sid, x, (2, 0)))
    stats = {"s1": 60.0, "s4": 50.0, "s5": 50.0, "s2": 1.0, "s3": 1.0, "s6": 1.0}
    hist = _live_history(6, list(f0.results.values()), stats)
    tb = [r for r in hist if "-tb-" in r.slot_id]
    assert [r.slot_id for r in tb] == ["g0-tb-0"]          # s4 v s5 only, with averages
    a, b = _replay(6, hist, stats, True), _replay(6, hist, stats, False)
    assert a.state() == b.state() and a.is_complete() and a.state()["ignored_results"] == []


def test_standings_columns_are_group_stage_only():
    """W/L sit beside the group-only leg_diff under the GROUP heading — knockout wins must not
    leak in (Ann once showed W 3 L 0 +2 on the podium after one group win and two KO wins)."""
    f = GroupKnockout(P8[:4], 1, bronze=True)
    play_out(f)
    group_ids = {sid for sid, *_ in f.schedule}
    for r in f.standings():
        e = r["entrant"]
        played = [f.results[sid] for sid in group_ids if sid in f.results
                  and e in (f._match[sid][1], f._match[sid][2])]
        assert r["wins"] == sum(1 for x in played if x.winner == e)
        assert r["wins"] + r["losses"] == len(played)
