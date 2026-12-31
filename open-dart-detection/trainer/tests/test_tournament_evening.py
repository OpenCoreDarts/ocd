"""What people do to a tournament on a real evening: go away in the middle, tap twice, take a dart back."""
from __future__ import annotations

import itertools

import pytest

from trainer.tests.test_tournament_doubles_match import SIX, get, new, row, start, visit, win_leg
from trainer.tests.test_tournament_recovery import _app, _journal_events, _throw


def post(c, path, status=200, **body):
    r = c.post(path, json=body)
    assert r.status_code == status, r.text
    return r.json()


def pool(c, *names, legs=1, starter="off", fmt="open_pool"):
    return post(c, "/tournament/new", name="evening", format=fmt, legs_to_win=legs, ranked=False,
                starter_mode=starter, entrants=[{"name": n} for n in names])["tournament_id"]


def eid(c, tid, name):
    return next(e for e, v in get(c, tid)["entrants"].items() if v["name"] == name)


def restarted(tmp_path):
    return _app(tmp_path)


# --- away and leaving ----------------------------------------------------------------------------------
def test_away_during_their_own_doubles_match_counts_from_the_next(tmp_path):
    c = _app(tmp_path)
    tid = new(c, *SIX)
    start(c, tid, "Ann", "Dan", "Bob", "Cat")
    post(c, "/tournament/%s/away" % tid, entrant_id=eid(c, tid, "Dan"), away=True)
    win_leg(c)
    st = get(c, tid)
    assert not st["in_flight"] and row(c, tid, "Dan")["wins"] == 1
    last = st["last_match"]
    assert {st["entrants"][e]["name"] for e in last["winners"]} == {"Ann", "Dan"} and last["legs"] == [1, 0]
    assert eid(c, tid, "Dan") not in {st["next_match"][k] for k in ("a", "b", "a2", "b2")}
    assert get(restarted(tmp_path), tid)["standings"] == st["standings"]


def test_a_doubles_match_does_not_need_the_number_before_it(tmp_path):
    from trainer.tournament.formats import DoublesPool, Result
    p = DoublesPool(list("abcdef"), 1)
    p.record_result(Result("dbl-1-0.1-2.3", "a", (1, 0)))
    p.void_result("dbl-1-0.1-2.3")
    p.record_result(Result("dbl-2-0.2-1.4", "a", (1, 0)))
    assert p.next_match().slot_id.startswith("dbl-3-")
    for bad in ("dbl-9-0.0-1.2", "dbl-9-0.1-2.9", "nonsense"):
        with pytest.raises(ValueError, match="unknown slot"):
            p.record_result(Result(bad, "a", (1, 0)))


def test_whoever_left_does_not_play_the_deciding_leg(tmp_path):
    from trainer.tournament.formats import Result, RoundRobin
    rr = RoundRobin(["ann", "bob", "cat"], 1)
    beats = {"ann": "bob", "bob": "cat", "cat": "ann"}
    for i, (a, b) in enumerate(rr.schedule):
        rr.record_result(Result("rr-m%d" % i, a if beats[a] == b else b, (1, 0)))
    tb = rr.next_match()
    assert tb.slot_id.startswith("rr-tb")
    while wave := rr.retire("ann"):
        for res in wave:
            assert res.winner != "ann"
            rr.record_result(res)
    while (s := rr.next_match()) is not None:
        assert "ann" not in s.entrants
        rr.record_result(Result(s.slot_id, s.a, (1, 0)))
    assert rr.is_complete()


@pytest.mark.parametrize("fmt", ["single_elim", "groups_finals"])
def test_a_name_entered_by_mistake_goes_before_the_draw(tmp_path, fmt):
    c = _app(tmp_path)
    tid = post(c, "/tournament/new", name="cup", format=fmt, legs_to_win=1, ranked=False)["tournament_id"]
    for n in ("Ann", "Bbo", "Cat"):
        post(c, "/tournament/%s/entrant" % tid, name=n)
    post(c, "/tournament/%s/retire" % tid, entrant_id=eid(c, tid, "Bbo"))
    assert [e["name"] for e in get(c, tid)["entrants"].values()] == ["Ann", "Cat"]
    post(c, "/tournament/%s/entrant" % tid, name="Bob")
    assert [e["name"] for e in get(restarted(tmp_path), tid)["entrants"].values()] == ["Ann", "Cat", "Bob"]


def test_who_leaves_a_pool_without_a_match_leaves_no_row(tmp_path):
    c = _app(tmp_path)
    tid = pool(c, "Ann", "Bob", "Cat", "Dna")
    post(c, "/tournament/%s/retire" % tid, entrant_id=eid(c, tid, "Dna"))
    names = [get(c, tid)["entrants"][r["entrant"]]["name"] for r in get(c, tid)["standings"]]
    assert sorted(names) == ["Ann", "Bob", "Cat"]


# --- void ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fmt", ["open_pool", "open_doubles", "round_robin"])
def test_a_match_voided_twice_does_not_close_the_tournament(tmp_path, fmt):
    c = _app(tmp_path)
    tid = pool(c, *SIX, fmt=fmt)
    if fmt == "round_robin":
        post(c, "/tournament/%s/draw" % tid)
    post(c, "/tournament/%s/match/start" % tid)
    mid = get(c, tid)["live_match"]["match_id"]
    post(c, "/tournament/%s/match/void" % tid, match_id=mid, running=True)
    before = _journal_events(tmp_path, tid)
    assert "not running" in post(c, "/tournament/%s/match/void" % tid, 409, match_id=mid, running=True)["detail"]
    assert "not running" in post(c, "/tournament/%s/match/void" % tid, 409, match_id=mid)["detail"]
    assert _journal_events(tmp_path, tid) == before and get(c, tid)["next_match"]


def test_a_journal_with_such_a_void_opens_again(tmp_path):
    c = _app(tmp_path)
    tid = pool(c, "Ann", "Bob", "Cat")
    c.app.state.ctx.tournaments._safe_append(tid, [{"type": "match_voided", "match_id": tid + "/pool-0-1"}])
    assert get(restarted(tmp_path), tid)["next_match"]


def test_the_void_of_a_running_match_leaves_its_result_alone(tmp_path):
    c = _app(tmp_path)
    tid = pool(c, "Ann", "Bob", "Cat")
    post(c, "/tournament/%s/match/start" % tid)
    mid = get(c, tid)["live_match"]["match_id"]
    win_leg(c)
    post(c, "/tournament/%s/match/void" % tid, 409, match_id=mid, running=True)
    assert row(c, tid, "Ann")["wins"] == 1
    post(c, "/tournament/%s/match/void" % tid, match_id=mid)
    assert row(c, tid, "Ann")["wins"] == 0


# --- who throws first ------------------------------------------------------------------------------------
@pytest.mark.parametrize("first, decider", itertools.product((0, 1), (0, 1)))
def test_the_deciding_leg_can_be_resumed_whoever_starts_it(tmp_path, monkeypatch, first, decider):
    import random
    picks = iter([first] + [decider] * 9)
    monkeypatch.setattr(random.Random, "randrange", lambda *_a, **_k: next(picks))
    monkeypatch.setattr(random.Random, "randint", lambda *_a, **_k: next(picks))
    monkeypatch.setattr(random.Random, "choice", lambda _self, seq: seq[next(picks)])
    monkeypatch.setattr(random, "randrange", lambda *_a, **_k: next(picks))
    c = _app(tmp_path)
    tid = pool(c, "Ann", "Bob", legs=2, starter="random")
    post(c, "/tournament/%s/match/start" % tid)
    win_leg(c)                                       # whoever opens the match
    post(c, "/visit/new")
    win_leg(c)                                       # the other one opens leg 2: one leg each
    post(c, "/visit/new")
    game = c.app.state.ctx.st.game
    assert list(game.legs) == [1, 1]
    visit(c, "T20", "T20", "T20")
    new_c = restarted(tmp_path)
    post(new_c, "/tournament/%s/match/resume" % tid)
    again = new_c.app.state.ctx.st.game
    assert (again.cur, again.legs, [g.score for g in again.games]) == \
        (game.cur, game.legs, [g.score for g in game.games])


def test_a_restart_in_the_bull_off_starts_the_bull_off_again(tmp_path):
    c = _app(tmp_path)
    tid = pool(c, "Ann", "Bob", "Cat", starter="bulloff_nearest")
    post(c, "/tournament/%s/match/start" % tid)
    assert c.app.state.ctx.st.game.name == "bulloff"
    mid = get(c, tid)["live_match"]["match_id"]
    c = restarted(tmp_path)
    post(c, "/tournament/%s/match/resume" % tid)
    assert c.app.state.ctx.st.game.name == "bulloff"
    assert get(c, tid)["live_match"]["match_id"] == mid


# --- the winning dart -------------------------------------------------------------------------------------
def almost(c, tid):
    """Ann's match up to the dart that wins it."""
    post(c, "/tournament/%s/match/start" % tid)
    for _ in range(2):
        visit(c, "T20", "T20", "T20")
        visit(c, "MISS", "MISS", "MISS")
    for d in ("T20", "T19"):
        _throw(c, d)


def test_a_dart_corrected_to_the_winning_one_wins_the_match(tmp_path):
    from trainer.tests.test_tournament_match_flow import _mm
    c = _app(tmp_path)
    tid = pool(c, "Ann", "Bob", "Cat")
    almost(c, tid)
    _throw(c, "MISS")
    post(c, "/correct", contact_mm=_mm("D12"))
    st = get(c, tid)
    assert not st["in_flight"] and row(c, tid, "Ann")["wins"] == 1
    assert get(restarted(tmp_path), tid)["standings"] == st["standings"]


@pytest.mark.parametrize("how", ["correct", "undo"])
def test_a_winning_dart_taken_back_opens_the_match_again(tmp_path, how):
    from trainer.tests.test_tournament_match_flow import _mm
    c = _app(tmp_path)
    tid = pool(c, "Ann", "Bob")
    almost(c, tid)
    _throw(c, "D12")
    assert row(c, tid, "Ann")["wins"] == 1 and not get(c, tid)["in_flight"]
    if how == "correct":
        post(c, "/correct", contact_mm=_mm("MISS"))
    else:
        post(c, "/undo")
        _throw(c, "MISS")
    st = get(c, tid)
    assert st["in_flight"] and row(c, tid, "Ann")["wins"] == 0
    post(c, "/visit/new")
    c = restarted(tmp_path)                          # the journal tells the same
    post(c, "/tournament/%s/match/resume" % tid)
    assert c.app.state.ctx.st.game.current_player == "Bob"
    for _ in range(2):
        visit(c, "T20", "T20", "T20")
        visit(c, "MISS", "MISS", "MISS")
    for d in ("T20", "T19", "D12"):
        _throw(c, d)
    assert (row(c, tid, "Ann")["wins"], row(c, tid, "Bob")["wins"]) == (0, 1)


def test_a_result_the_tournament_was_built_on_stands(tmp_path):
    from trainer.tests.test_tournament_match_flow import _mm
    c = _app(tmp_path)
    tid = pool(c, "Ann", "Bob", "Cat")
    almost(c, tid)
    _throw(c, "D12")
    post(c, "/tournament/%s/playoffs" % tid, size=0, legs_to_win=1)
    assert "its result stands" in post(c, "/correct", 409, contact_mm=_mm("MISS"))["detail"]
    assert "its result stands" in post(c, "/undo", 409)["detail"]
    assert c.app.state.ctx.st.game.is_over


def test_a_pull_that_won_the_match_can_be_reverted(tmp_path):
    from trainer.tests.test_resume_whose_turn import Board
    b = Board(tmp_path)
    tid = b.ok("/tournament/new", name="evening", format="open_pool", legs_to_win=1, ranked=False,
               starter_mode="off", start=170, entrants=[{"name": n} for n in ("Ann", "Bob")])["tournament_id"]
    b.ok("/tournament/%s/match/start" % tid)
    at = {"T20": 103.0, "BULL": 1.0, "MISS": 200.0}
    for d in ("T20", "T20", "BULL"):
        b.ok("/review/add", contact_mm={"x": 0.0, "y": at[d]})
    b.seen_pull()
    assert row(b.cl, tid, "Ann")["wins"] == 1
    b.ok("/visit/resume")
    assert get(b.cl, tid)["in_flight"] and row(b.cl, tid, "Ann")["wins"] == 0
    b.ok("/review/correct", idx=2, contact_mm={"x": 0.0, "y": at["MISS"]})
    b.seen_pull()
    assert b.st.game.current_player == "Bob"
    for d in ("T20", "T20", "BULL"):
        b.ok("/review/add", contact_mm={"x": 0.0, "y": at[d]})
    b.seen_pull()
    assert (row(b.cl, tid, "Ann")["wins"], row(b.cl, tid, "Bob")["wins"]) == (0, 1)
    assert not get(b.cl, tid)["in_flight"]


# --- the table and the order ---------------------------------------------------------------------------------
@pytest.mark.parametrize("size, bronze", [(4, False), (4, True), (8, False)])
def test_out_in_the_same_round_the_better_seed_is_above(size, bronze):
    from trainer.tournament.formats import OpenPool, Result
    ids = list("abcdefgh")
    p = OpenPool(ids, 1)
    p.start_playoffs(size, 1, 1, bronze, seeds=ids[:size])
    def order():
        return "".join(r["entrant"] for r in p.standings())

    assert order() == "abcdefgh"
    while (s := p.next_match()) is not None:
        p.record_result(Result(s.slot_id, min(s.a, s.b), (1, 0)))
    assert order() == "abcdefgh"


@pytest.mark.parametrize("n", [4, 6, 7, 9])
def test_the_ids_do_not_decide_who_plays(n):
    """The overview is worked out with other ids than the tournament gets."""
    from trainer.tournament.formats import DoublesPool, Result
    def evening(ids):
        p, seen = DoublesPool(ids, 1), []
        for _ in range(8):
            s = p.next_match()
            seen.append([ids.index(e) for e in s.entrants])
            p.record_result(Result(s.slot_id, s.a, (1, 0)))
        return seen
    up = ["%02d" % i for i in range(n)]
    assert evening(up) == evening(up[::-1]) == evening(up[1::2] + up[::2])


# --- something else on the board ------------------------------------------------------------------------------
def test_no_match_starts_over_an_online_one(tmp_path, monkeypatch):
    c = _app(tmp_path)
    tid = pool(c, "Ann", "Bob")
    monkeypatch.setattr("trainer.tournament.runner.live_match_port", lambda _ctx: object())
    assert "online match" in post(c, "/tournament/%s/match/start" % tid, 409)["detail"]


# --- the matches already played --------------------------------------------------------------------------
@pytest.mark.parametrize("fmt, names", [("open_pool", ("Ann", "Bob", "Cat", "Dan")),
                                        ("open_doubles", ("Ann", "Bob", "Cat", "Dan", "Eve"))])
def test_a_pools_results_say_who_played_whom_and_in_which_order(tmp_path, fmt, names):
    """The page lists the played matches from this alone: ids that name the players by their place
    in `order`, in the order they were played."""
    c = _app(tmp_path)
    tid = pool(c, *names, fmt=fmt)

    def played(st):
        out = []
        for sid, res in st["engine"]["results"].items():
            sides = [[st["order"][int(i)] for i in side.split(".")] for side in sid.split("-")[-2:]]
            won = 0 if res["winner"] in sides[0] else 1
            out.append({"winners": sides[won], "losers": sides[1 - won], "legs": res["legs"]})
        return out
    told = []
    for _ in range(3):
        post(c, "/tournament/%s/match/start" % tid)
        win_leg(c)
        told.append(get(c, tid)["last_match"])
    st = get(c, tid)
    assert played(st) == [{k: m[k] for k in ("winners", "losers", "legs")} for m in told]
    assert played(get(restarted(tmp_path), tid)) == played(st)
    post(c, "/tournament/%s/match/void" % tid, match_id="%s/%s" % (tid, told[-1]["slot_id"]))
    assert played(get(c, tid)) == played(st)[:-1]
