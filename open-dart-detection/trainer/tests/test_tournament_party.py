"""The evening tournament on the board: an open pool, any ready match, own rules per player,
playoffs picked when the group is ready for them."""
import json
import threading

import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_tournament_concurrency import _slow, _start_in_thread
from trainer.tests.test_tournament_recovery import _app, _frames, _Sub, _throw
from trainer.tests.test_tournament_runner import StubPipe, stub_ctx
from trainer.tournament.runner import DuplicateEntrant, TournamentRunner


class _Pipe(StubPipe):
    def abandon_game(self, reason="abandon", run_ids=None):
        self.st.game = None
        return {"ok": True}


def runner(tmp_path):
    ctx, pipe = stub_ctx(tmp_path), _Pipe()
    pipe.st = ctx.st
    return TournamentRunner(ctx, pipe)


def people(*names):
    return [{"name": n} for n in names]


def pool(r, *names, **kw):
    tid = r.create("evening", "open_pool", **{"legs_to_win": 1, "ranked": False, **kw,
                                             "entrants": people(*names)})["tournament_id"]
    return tid, list(r.tournament(tid).entrants)


def types(r, tid):
    return [e["type"] for e in r._events(tid)]


def decide(r, tid, winner=None, **more):
    """The live match ends: what on_throw journals for its last dart."""
    live = r._live
    winner = winner or live["entrants"][0]
    r._safe_append(tid, [{"type": "match_won", "match_id": live["match_id"], "set": 1,
                          "winner_entrant": winner, "legs": [live["legs_to_win"], 0], **more}])
    r._live = None
    r.ctx.st.game = None


def play(r, tid, slot_id=None, winner=None, **more):
    r.start_next_match(tid, slot_id=slot_id)
    decide(r, tid, winner, **more)


def refolds(r, tid):
    """A restart reads the same tournament from the journal."""
    fresh = TournamentRunner(stub_ctx(r.ctx.out_dir), StubPipe())
    assert fresh.state(tid) == r.state(tid)


# -- the pool is open as soon as two are in ------------------------------------------------------

def test_a_pool_made_with_its_players_can_start_at_once(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "Ann", "Bob", "Cat", "Dan")
    s = r.state(tid)
    assert types(r, tid) == ["created"] + ["entrant_added"] * 4
    assert s["order"] == ids and s["engine"]["phase"] == "pool"
    assert len(s["playable_slots"]) == 6 and s["playable_slots"][0] == s["next_match"]
    r.start_next_match(tid)
    refolds(r, tid)


def test_the_second_player_opens_the_pool(tmp_path):
    r = runner(tmp_path)
    tid, _ = pool(r)
    r.add_entrant(tid, "Ann")
    assert r.state(tid)["engine"] is None and r.state(tid)["playable_slots"] == []
    with pytest.raises(ValueError):
        r.start_next_match(tid)
    r.add_entrant(tid, "Bob")
    assert r.state(tid)["next_match"]["slot_id"] == "pool-0-1"
    with pytest.raises(ValueError, match="no draw"):
        r.draw(tid)


def test_a_latecomer_joins_while_a_match_is_on_the_board(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "Ann", "Bob")
    r.start_next_match(tid)
    late = r.add_entrant(tid, "Cat")["entrant_id"]
    decide(r, tid)
    assert {late} < {e for s in r.state(tid)["playable_slots"] for e in (s["a"], s["b"])}
    with pytest.raises(DuplicateEntrant):
        r.add_entrant(tid, " cat ")
    refolds(r, tid)


def test_a_new_tournament_is_all_or_nothing(tmp_path):
    r = runner(tmp_path)
    for bad in (dict(start=701), dict(start=True), dict(out="master"), dict(target_games=9),
                dict(entrants=people("Ann", "ann")), dict(entrants=[{"name": "Ann", "start": 301}]),
                dict(entrants=[{"name": "Ann", "out": "straight"}]),
                dict(handicap=True, entrants=[{"name": "Ann", "start": 77}])):
        with pytest.raises(ValueError):
            r.create("evening", "open_pool", **{"legs_to_win": 1, **bad})
    assert r.list_tournaments() == []


def test_one_leg_in_a_pool_starts_with_a_bull_off(tmp_path):
    r = runner(tmp_path)

    def mode(**kw):
        return r.tournament(r.create("x", **kw)["tournament_id"]).cfg["starter_mode"]
    assert mode(format_name="open_pool", legs_to_win=1) == "bulloff_nearest"
    assert mode(format_name="open_pool", legs_to_win=2) == "off"
    assert mode(format_name="open_pool", legs_to_win=1, starter_mode="off") == "off"
    assert mode(format_name="single_elim", legs_to_win=1) == "off"      # as it always was


@pytest.mark.parametrize("kw, own", [({}, {}), ({"start": 301}, {}),
                                     ({"handicap": True}, {"start": 301, "out": "straight"})])
def test_a_big_pool_still_fits_the_smallest_reply(tmp_path, kw, own):
    """A page that reaches the board from outside gets at most 15 KB per answer, and every open pair
    is in this one: 120 of them with sixteen players."""
    r = runner(tmp_path)
    tid = r.create("evening", "open_pool", 2, ranked=True, target_games=3, **kw, entrants=[
        {"name": "Annika-Roberta%02d" % i, **(own if i % 2 else {})} for i in range(16)])["tournament_id"]
    top = 0
    for k in range(20):
        top = max(top, len(json.dumps(r.state(tid), separators=(",", ":"))))
        play(r, tid)
    assert len(r.state(tid)["playable_slots"]) == 100
    assert top < 15 * 1024 - 100, top


def test_a_pool_takes_sixteen_players(tmp_path):
    r = runner(tmp_path)
    names = ["Player%02d" % i for i in range(16)]
    with pytest.raises(ValueError, match="16 players"):
        pool(r, *names, "Zoe")
    tid, ids = pool(r, *names)
    with pytest.raises(ValueError, match="16 players"):
        r.add_entrant(tid, "Zoe")
    r.retire(tid, ids[0])
    r.add_entrant(tid, "Zoe")                      # somebody went home: there is room again
    assert r.create("cup", "single_elim", 1, entrants=people(*names, "Zoe"))


# -- any ready match -----------------------------------------------------------------------------

def test_any_ready_match_can_be_started(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "Ann", "Bob", "Cat", "Dan")
    r.start_next_match(tid, slot_id="pool-1-3")
    assert r.live()["entrants"] == [ids[1], ids[3]]
    decide(r, tid, ids[3])
    with pytest.raises(ValueError, match="not open"):
        r.start_next_match(tid, slot_id="pool-1-3")
    with pytest.raises(ValueError, match="not open"):
        r.start_next_match(tid, slot_id="nonsense")
    refolds(r, tid)


@pytest.mark.parametrize("fmt", ["single_elim", "double_elim", "round_robin"])
def test_a_bracket_can_be_played_in_any_order_too(tmp_path, fmt):
    r = runner(tmp_path)
    tid = r.create("cup", fmt, 1, entrants=people("Ann", "Bob", "Cat", "Dan"))["tournament_id"]
    r.draw(tid, order=list(r.tournament(tid).entrants))
    n = 0
    while not r.tournament(tid).completed:
        play(r, tid, r.state(tid)["playable_slots"][-1]["slot_id"])
        n += 1
        assert n < 20
    refolds(r, tid)


def test_a_match_that_closed_while_the_board_was_starting_is_dropped(tmp_path):
    r, pipe, _ctx = _slow(tmp_path)
    tid, _ids = pool(r, "Ann", "Bob", "Cat")
    r._journal(tid).append_all([
        {"type": "match_started", "match_id": tid + "/pool-0-1", "slot_id": "pool-0-1", "run_id": "x",
         "entrants": _ids[:2], "ranked": False, "legs_to_win": 1, "set": 1},
        {"type": "match_won", "match_id": tid + "/pool-0-1", "set": 1, "winner_entrant": _ids[0],
         "legs": [1, 0]}])
    th, out = _start_in_thread(r, tid)
    assert pipe.entered.wait(5)
    r.start_playoffs(tid, 2, 1)
    pipe.release.set()
    th.join()
    assert "changed while the match was starting" in out.get("err", ""), out
    assert pipe.abandoned == ["tournament_start_superseded"] and r.live() is None


def test_a_latecomer_during_the_start_does_not_drop_the_match(tmp_path):
    """The suggestion may move on; the match that was picked is still open."""
    r, pipe, _ctx = _slow(tmp_path)
    tid, _ids = pool(r, "Ann", "Bob", "Cat")
    th, out = _start_in_thread(r, tid)
    assert pipe.entered.wait(5)
    r.add_entrant(tid, "Dan")
    pipe.release.set()
    th.join()
    assert "view" in out, out
    assert r.live()["slot_id"] == "pool-0-1"


# -- the rules of a match ------------------------------------------------------------------------

def started(r):
    return r.pipe.started[-1][2]


def test_a_match_plays_the_tournaments_rules(tmp_path):
    r = runner(tmp_path)
    tid, _ = pool(r, "Ann", "Bob", start=301, out="straight", legs_to_win=2)
    assert r.tournament(tid).cfg["double_out"] is False
    r.start_next_match(tid)
    assert (started(r)["start"], started(r)["double_out"], started(r)["legs"]) == (301, False, 2)
    ev = r._events(tid)[-1]
    assert (ev["start"], ev["double_out"]) == (301, False)


def test_a_handicap_is_set_once_and_seated_with_its_player(tmp_path):
    r = runner(tmp_path)
    tid = r.create("evening", "open_pool", 1, handicap=True, ranked=True, entrants=[
        {"name": "Ann"}, {"name": "Bob", "start": 301, "out": "straight"},
        {"name": "Cat", "start": 301, "out": "straight"}])["tournament_id"]
    r.start_next_match(tid, slot_id="pool-0-1")
    assert started(r)["start"] == [501, 301] and started(r)["double_out"] == [True, False]
    ev = r._events(tid)[-1]
    assert ev["start"] == [501, 301] and ev["double_out"] == [True, False] and ev["ranked"] is False
    decide(r, tid)
    r.start_next_match(tid, slot_id="pool-1-2")        # level again: one value, not a list
    assert started(r)["start"] == 301 and started(r)["double_out"] is False
    decide(r, tid)
    late = r.add_entrant(tid, "Dan", start=170)["entrant_id"]
    assert r.tournament(tid).entrants[late]["start"] == 170
    rows = {s["slot_id"]: s for s in r.state(tid)["playable_slots"]}      # ranked was asked for
    assert rows["pool-0-2"]["friendly"] == "handicap"
    refolds(r, tid)


def test_a_handicap_needs_the_switch(tmp_path):
    r = runner(tmp_path)
    tid, _ = pool(r, "Ann", "Bob")
    for kw in ({"start": 301}, {"out": "straight"}):
        with pytest.raises(ValueError, match="handicap"):
            r.add_entrant(tid, "Cat", **kw)
    assert len(r.tournament(tid).entrants) == 2


@pytest.fixture
def everyone_may_rank(monkeypatch):
    from trainer import board_ids, send_consent
    monkeypatch.setattr(board_ids, "signed_in_at_start", lambda ctx: lambda name: True)
    monkeypatch.setattr(send_consent, "may_send", lambda ctx, p: True)
    monkeypatch.setattr(send_consent, "may_rank", lambda ctx, p: True)


@pytest.mark.parametrize("kw, ranked, why", [
    ({}, True, None), ({"legs_to_win": 1}, False, "legs"), ({"start": 301}, False, "start"),
    ({"start": 170}, False, "start"), ({"out": "straight"}, False, "out"),
    ({"ranked": False}, False, None)])
def test_only_a_standard_501_match_can_be_ranked(tmp_path, everyone_may_rank, kw, ranked, why):
    r = runner(tmp_path)
    r.ctx.identity = object()
    tid, _ = pool(r, "Ann", "Bob", **{"legs_to_win": 2, "ranked": True, **kw})
    assert r.state(tid)["next_match"].get("friendly") == why
    r.start_next_match(tid)
    assert started(r)["ranked"] is ranked


def test_a_handicapped_pair_is_friendly_and_a_level_one_is_not(tmp_path, everyone_may_rank):
    r = runner(tmp_path)
    r.ctx.identity = object()
    tid = r.create("evening", "open_pool", 2, ranked=True, handicap=True, entrants=[
        {"name": "Ann"}, {"name": "Bob"}, {"name": "Cat", "start": 301},
        {"name": "Dan", "start": 301}])["tournament_id"]
    for slot, ranked in (("pool-0-1", True), ("pool-0-2", False), ("pool-2-3", False)):
        r.start_next_match(tid, slot_id=slot)
        assert started(r)["ranked"] is ranked, slot
        decide(r, tid)


def test_an_old_journal_without_the_new_fields_is_501_double_out(tmp_path):
    r = runner(tmp_path)
    tid = r.create("old", "single_elim", 1, entrants=people("Ann", "Bob"))["tournament_id"]
    path = r.dir / (tid + ".jsonl")
    ids = list(r.tournament(tid).entrants)
    r.draw(tid, order=ids)
    r._journal(tid).append({"type": "match_started", "match_id": tid + "/se-r1-m0", "slot_id": "se-r1-m0",
                            "run_id": "x", "entrants": ids, "ranked": False, "legs_to_win": 1, "set": 1})
    new = {"start", "double_out", "out", "handicap", "target_games"}
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert new <= {k for row in rows for k in row.get("cfg", {})}       # there to be taken out
    for row in rows:
        for facts in (row, row.get("cfg", {})):
            for k in new & set(facts):
                del facts[k]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    live = TournamentRunner(stub_ctx(tmp_path), StubPipe()).tournament(tid).live_match
    assert (live["start"], live["double_out"]) == (501, True)


def test_a_handicapped_match_survives_a_restart(tmp_path):
    """Played on the real board code, then resumed by a new process from the journal."""
    c = _app(tmp_path)
    tr = c.app.state.ctx.tournaments
    tid = tr.create("evening", "open_pool", 2, handicap=True, ranked=False, entrants=[
        {"name": "ann"}, {"name": "bob", "start": 170, "out": "straight"}])["tournament_id"]
    tr.start_next_match(tid)
    assert c.get("/status").json()["state"]["remaining"] == [501, 170]
    for s in ("T20", "T20", "T20"):
        _throw(c, s)
    c.post("/visit/new")
    for s in ("T20", "T20", "MISS"):
        _throw(c, s)
    c.post("/visit/new")
    want = c.get("/status").json()["state"]
    assert want["remaining"] == [321, 50]

    c2 = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                               submitter=_Sub(), telemetry_start=False))
    tr2 = c2.app.state.ctx.tournaments
    tr2.resume_match(tid)
    got = c2.get("/status").json()["state"]
    assert (got["remaining"], got["current"], got["legs"]) == (want["remaining"], want["current"], want["legs"])
    assert c2.app.state.ctx.st.config["start"] == [501, 170]
    assert c2.app.state.ctx.st.config["double_out"] == [True, False]
    for s in ("MISS", "MISS", "MISS"):
        _throw(c2, s)
    c2.post("/visit/new")
    _throw(c2, "S20")
    _throw(c2, "S10")
    _throw(c2, "S20")                                  # 50 left, straight out: bob takes the leg
    assert c2.get("/status").json()["state"]["legs"] == [0, 1]


# -- leaving -------------------------------------------------------------------------------------

def test_leaving_the_pool_gives_nobody_a_win(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "Ann", "Bob", "Cat")
    play(r, tid, "pool-0-1", ids[0])
    assert r.state(tid)["retirable"] == ids
    assert r.retire(tid, ids[0]) == {"walkovers": 0}
    s = r.state(tid)
    assert [x["slot_id"] for x in s["playable_slots"]] == ["pool-1-2"]
    assert next(x for x in s["standings"] if x["entrant"] == ids[0])["left"] is True
    assert s["retirable"] == ids[1:]
    refolds(r, tid)


def test_whoever_left_the_pool_can_come_back(tmp_path):
    """The same player, not a second one: the results count and nobody is met twice."""
    r = runner(tmp_path)
    tid, ids = pool(r, "Ann", "Bob", "Cat")
    play(r, tid, "pool-0-1", ids[0])
    r.retire(tid, ids[0])
    assert r.add_entrant(tid, " ann ") == {"entrant_id": ids[0]}
    s = r.state(tid)
    assert list(s["entrants"]) == ids and s["retirable"] == ids
    assert {x["slot_id"] for x in s["playable_slots"]} == {"pool-0-2", "pool-1-2"}
    row = next(x for x in s["standings"] if x["entrant"] == ids[0])
    assert (row["wins"], row["left"]) == (1, False)
    with pytest.raises(DuplicateEntrant):              # in again: a second tap adds nobody
        r.add_entrant(tid, "Ann")
    refolds(r, tid)
    r.retire(tid, ids[0])                              # and may leave again
    assert r.state(tid)["retirable"] == ids[1:]


def own_rules(r, tid, eid):
    return tuple(r.tournament(tid).entrants[eid].get(k) for k in ("start", "out", "retired"))


def test_coming_back_keeps_the_players_rules_unless_new_ones_are_picked(tmp_path):
    """Also the way to put a wrong handicap right: retire, then add with the right one."""
    r = runner(tmp_path)
    tid = r.create("evening", "open_pool", 1, ranked=False, handicap=True, entrants=[
        {"name": "Ann", "start": 170, "out": "straight"}, {"name": "Bob"}])["tournament_id"]
    ann = next(iter(r.tournament(tid).entrants))
    r.retire(tid, ann)
    with pytest.raises(ValueError):
        r.add_entrant(tid, "Ann", start=77)
    assert r.tournament(tid).entrants[ann]["retired"] is True
    r.add_entrant(tid, "Ann")                          # nothing said: the rules they had
    assert own_rules(r, tid, ann) == (170, "straight", None)
    r.retire(tid, ann)
    r.add_entrant(tid, "Ann", start=501)
    assert own_rules(r, tid, ann) == (501, "straight", None)
    refolds(r, tid)


def test_a_full_pool_has_no_place_to_come_back_to(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, *["Player %02d" % i for i in range(16)])
    r.retire(tid, ids[0])
    r.add_entrant(tid, "Zoe")
    with pytest.raises(ValueError, match="up to 16"):
        r.add_entrant(tid, "Player 00")


def test_nobody_comes_back_into_a_cup_or_the_playoffs(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "Ann", "Bob", "Cat")
    play(r, tid, "pool-1-2", ids[1])
    r.retire(tid, ids[0])
    r.start_playoffs(tid, 2, 1)
    with pytest.raises(ValueError, match="playoffs have started"):
        r.add_entrant(tid, "Ann")
    cup = r.create("cup", "round_robin", 1, ranked=False,
                   entrants=people("Ann", "Bob", "Cat"))["tournament_id"]
    r.draw(cup)
    r.retire(cup, next(iter(r.tournament(cup).entrants)))
    with pytest.raises(ValueError, match="entrants are closed"):
        r.add_entrant(cup, "Ann")


def test_leaving_the_playoffs_is_a_walkover_with_the_playoffs_length(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "Ann", "Bob", "Cat", "Dan", "Eve")
    play(r, tid)
    r.start_playoffs(tid, 4, 2, final_legs_to_win=3)
    seeds = r.tournament(tid).engine.playoff_seeds
    assert set(r.state(tid)["retirable"]) == set(seeds)
    assert r.retire(tid, seeds[3]) == {"walkovers": 1}
    ev = [e for e in r._events(tid) if e.get("walkover")]
    assert [e["type"] for e in ev] == ["match_started", "match_won"]
    assert ev[0]["slot_id"] == "po-se-r1-m0" and ev[0]["legs_to_win"] == 2
    assert ev[0]["entrants"] == [seeds[0], seeds[3]] and ev[1]["winner_entrant"] == seeds[0]
    refolds(r, tid)


# -- playoffs ------------------------------------------------------------------------------------

def test_playoffs_are_journaled_with_their_seeds(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "Ann", "Bob", "Cat", "Dan")
    play(r, tid, "pool-1-3", ids[3])
    r.start_playoffs(tid, 2, 2, final_legs_to_win=None)
    ev = r._events(tid)[-1]
    assert ev["type"] == "playoffs_started"
    assert {k: ev[k] for k in ("size", "legs_to_win", "final_legs_to_win", "bronze", "seeds")} == {
        "size": 2, "legs_to_win": 2, "final_legs_to_win": None, "bronze": False, "seeds": [ids[3], ids[1]]}
    refolds(r, tid)
    play(r, tid)
    s = r.state(tid)
    assert s["completed"] and s["standings"][0]["entrant"] == ids[3]
    refolds(r, tid)


def test_the_final_writes_the_finish(tmp_path):
    """On the real board code: the last dart of the playoffs completes the tournament."""
    from trainer.tests.test_tournament_retire import _win_match_for_first_thrower
    c = _app(tmp_path)
    tr = c.app.state.ctx.tournaments
    tid = tr.create("evening", "open_pool", 1, ranked=False, starter_mode="off",
                    entrants=people("ann", "bob"))["tournament_id"]
    tr.start_next_match(tid)
    _win_match_for_first_thrower(c)
    assert tr.tournament(tid).completed is False and tr.live() is None
    tr.start_playoffs(tid, 2, 1)
    tr.start_next_match(tid)
    _win_match_for_first_thrower(c)
    assert tr.tournament(tid).completed is True
    assert tr._events(tid)[-1]["type"] == "completed"


def test_crowning_the_leader_finishes_the_tournament(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "Ann", "Bob", "Cat")
    with pytest.raises(ValueError):
        r.start_playoffs(tid, 0, 1)                    # nobody has played yet
    play(r, tid, "pool-0-2", ids[2])
    r.start_playoffs(tid, 0, 1)
    assert types(r, tid)[-2:] == ["playoffs_started", "completed"]
    s = r.state(tid)
    assert s["completed"] and s["standings"][0]["note"] == "winner"
    assert s["standings"][0]["entrant"] == ids[2]
    for call in (lambda: r.add_entrant(tid, "Dan"), lambda: r.start_playoffs(tid, 2, 1),
                 lambda: r.start_next_match(tid)):
        with pytest.raises(ValueError):
            call()
    refolds(r, tid)


def one_win_each(r, tid, a, b, c, d):
    """Ann and Bob each won their only match: level but for their averages, 30 and 40."""
    play(r, tid, "pool-0-2", a, totals={a: [300, 30], c: [100, 30]})
    play(r, tid, "pool-1-3", b, totals={b: [400, 30], d: [100, 30]})
    return r.state(tid)


def test_the_average_decides_a_tie(tmp_path):
    r = runner(tmp_path)
    tid, (a, b, c, d) = pool(r, "ann", "bob", "cat", "dan")
    s = one_win_each(r, tid, a, b, c, d)
    assert [x["entrant"] for x in s["standings"]][:2] == [b, a]
    assert {x["entrant"]: x["avg"] for x in s["standings"]}[b] == 40.0
    assert s["engine"]["level"] == [[2, 3]]
    refolds(r, tid)


@pytest.mark.parametrize("ann, first", [(501, "bob"), (301, "ann")])
def test_with_a_handicap_the_average_counts_against_the_own_start(tmp_path, ann, first):
    """30 a visit is more of 301 than 40 is of 501."""
    r = runner(tmp_path)
    tid, ids = pool(r, "ann", "bob", "cat", "dan", handicap=True)
    if ann != 501:
        r.retire(tid, ids[0])
        r.add_entrant(tid, "ann", start=ann)            # back, with her own start
    s = one_win_each(r, tid, *ids)
    assert s["entrants"][s["standings"][0]["entrant"]]["name"] == first
    assert [x["entrant"] for x in s["standings"] if x.get("by_start")][:2] == [x["entrant"] for x in s["standings"]][:2]
    assert s["engine"]["level"] == [[2, 3]]             # Cat and Dan: the same darts, the same start
    refolds(r, tid)


def test_an_average_keeps_the_start_it_was_played_from(tmp_path):
    """Ann comes back with another start: what she threw from 301 still counts as 301."""
    r = runner(tmp_path)
    tid, ids = pool(r, "ann", "bob", "cat", "dan", handicap=True)
    r.retire(tid, ids[0])
    r.add_entrant(tid, "ann", start=301)
    one_win_each(r, tid, *ids)
    r.retire(tid, ids[0])
    r.add_entrant(tid, "ann", start=501)
    assert r.state(tid)["standings"][0]["entrant"] == ids[0]


def test_a_handicap_pool_from_before_that_rule_keeps_its_order(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "ann", "bob", "cat", "dan", handicap=True)
    s = one_win_each(r, tid, *ids)
    assert s["standings"][0]["entrant"] == ids[1]
    path = r.dir / ("%s.jsonl" % tid)
    path.write_text(path.read_text().replace('"average_by_start": true', '"x": 1').replace('"average_by_start":true', '"x":1'))
    old = TournamentRunner(stub_ctx(tmp_path), StubPipe()).state(tid)
    assert "average_by_start" not in old["cfg"]
    assert old["standings"][0]["entrant"] == ids[0] and old["engine"]["level"] == [[0, 1], [2, 3]]


# -- away for a bit ------------------------------------------------------------------------------
def pairs_with(s, eid):
    return [x["slot_id"] for x in s["playable_slots"] if eid in (x["a"], x["b"])]


def test_whoever_is_away_gets_no_match_and_keeps_their_row(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "ann", "bob", "cat", "dan")
    play(r, tid, "pool-0-1", ids[0])
    before = r.state(tid)
    r.set_away(tid, ids[0], True)
    s = r.state(tid)
    assert s["engine"]["away"] == [ids[0]]
    assert pairs_with(before, ids[0]) and not pairs_with(s, ids[0]) and s["next_match"]
    assert s["standings"] == before["standings"]         # nothing in the table moves
    assert s["engine"]["need"] == before["engine"]["need"]
    with pytest.raises(ValueError, match="not open right now"):
        r.start_next_match(tid, slot_id=pairs_with(before, ids[0])[0])
    refolds(r, tid)
    r.set_away(tid, ids[0], False)
    assert r.state(tid) == before
    n = len(r._events(tid))
    r.set_away(tid, ids[0], False)                       # said twice: written once
    assert len(r._events(tid)) == n


def test_whoever_is_away_when_the_playoffs_start_keeps_their_place(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "ann", "bob", "cat")
    play(r, tid, "pool-0-1", ids[0])
    r.set_away(tid, ids[0], True)
    assert r.start_playoffs(tid, 2, 1)["seeds"][0] == ids[0]
    s = r.state(tid)
    assert s["engine"]["away"] == [] and pairs_with(s, ids[0])
    with pytest.raises(ValueError, match="running pool"):
        r.set_away(tid, ids[0], True)
    refolds(r, tid)


def test_away_can_be_said_during_the_own_match_and_ends_with_leaving(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "ann", "bob", "cat", "dan")
    r.start_next_match(tid, slot_id="pool-0-1")
    r.set_away(tid, ids[0], True)
    decide(r, tid, ids[0])
    s = r.state(tid)
    assert s["standings"][0]["entrant"] == ids[0] and not pairs_with(s, ids[0])
    r.retire(tid, ids[0])
    with pytest.raises(ValueError, match="ann has left"):
        r.set_away(tid, ids[0], False)
    r.add_entrant(tid, "ann")
    assert r.state(tid)["engine"]["away"] == [] and pairs_with(r.state(tid), ids[0])
    with pytest.raises(ValueError):
        r.set_away(tid, "ghost", True)
    refolds(r, tid)


def test_only_a_pool_has_players_away(tmp_path):
    r = runner(tmp_path)
    cup = r.create("cup", "single_elim", legs_to_win=1, entrants=people("ann", "bob"), draw=True)["tournament_id"]
    waiting, ids = pool(r, "ann")
    for tid, eid in ((cup, next(iter(r.tournament(cup).entrants))), (waiting, ids[0])):
        with pytest.raises(ValueError, match="running pool"):
            r.set_away(tid, eid, True)


def test_doubles_are_drawn_from_who_is_here(tmp_path):
    r = runner(tmp_path)
    names = ["ann", "bob", "cat", "dan", "eve"]
    tid = r.create("evening", "open_doubles", legs_to_win=1, entrants=people(*names))["tournament_id"]
    ids = list(r.tournament(tid).entrants)
    r.set_away(tid, ids[1], True)
    s = r.state(tid)
    assert s["playable_slots"]
    assert all(ids[1] not in (x["a"], x["a2"], x["b"], x["b2"]) for x in s["playable_slots"])
    assert r.matches(tid, [ids[1]]) == {"matches": []}
    with pytest.raises(ValueError, match="not open right now"):
        r.start_next_match(tid, slot_id="dbl-1-0.1-2.3")
    r.set_away(tid, ids[2], True)
    assert r.state(tid)["playable_slots"] == []
    refolds(r, tid)


def test_who_is_level_can_be_seated_by_hand(tmp_path):
    r = runner(tmp_path)
    tid, (a, b, c, d) = pool(r, "ann", "bob", "cat", "dan")
    play(r, tid, "pool-0-1", a)
    r.retire(tid, d)
    for bad in ([a, d], [a, a], [a], [a, "ghost"], [a, b, c]):
        with pytest.raises(ValueError):
            r.start_playoffs(tid, 2, 1, seeds=bad)
    assert "playoffs_started" not in types(r, tid)
    assert r.start_playoffs(tid, 2, 1, seeds=[a, c])["seeds"] == [a, c]
    assert r._events(tid)[-1]["seeds"] == [a, c]
    refolds(r, tid)


def test_the_playoffs_can_be_looked_at_first(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, *("p%d" % i for i in range(7)))
    play(r, tid, "pool-0-1", ids[0])
    before = r._events(tid)
    ahead = r.preview_playoffs(tid, 6, 1, 2, bronze=True)
    assert ahead["left"] == 6
    first, *_rest, last = ahead["plan"]["sections"][0]["rounds"]
    assert [m.get("note") for m in first["matches"]] == ["bye", None, "bye", None]
    assert sorted(m.get("legs", 1) for m in last["matches"]) == [1, 2]      # third place, final
    assert first["matches"][0]["a"] == ids[0]
    assert r.preview_playoffs(tid, 2, 1, seeds=[ids[5], ids[6]])["plan"]["sections"][0]["rounds"][0][
        "matches"][0]["a"] == ids[5]
    assert r.preview_playoffs(tid, 0, 1) == {"plan": None, "left": 0}
    with pytest.raises(ValueError):
        r.preview_playoffs(tid, 8, 1)
    assert r._events(tid) == before and r.tournament(tid).engine.phase == "pool"


def test_playoffs_wait_for_the_match_in_flight(tmp_path):
    r = runner(tmp_path)
    tid, _ = pool(r, "Ann", "Bob", "Cat")
    play(r, tid)
    r.start_next_match(tid)
    with pytest.raises(ValueError, match="in flight"):
        r.start_playoffs(tid, 2, 1)
    r.pause_live()                                     # New game took the board; the match waits
    with pytest.raises(ValueError, match="in flight"):
        r.start_playoffs(tid, 2, 1)
    assert "playoffs_started" not in types(r, tid)


def test_a_pool_result_cannot_be_voided_after_the_playoffs_started(tmp_path):
    r = runner(tmp_path)
    tid, ids = pool(r, "Ann", "Bob", "Cat")
    play(r, tid, "pool-0-1")
    r.void_match(tid, tid + "/pool-0-1")               # in the pool: played again
    assert r.state(tid)["next_match"]["slot_id"] == "pool-0-1"
    play(r, tid, "pool-0-1")
    r.start_playoffs(tid, 2, 1)
    n = len(r._events(tid))
    with pytest.raises(ValueError):
        r.void_match(tid, tid + "/pool-0-1")
    with pytest.raises(ValueError, match="playoffs have started"):
        r.add_entrant(tid, "Dan")
    assert len(r._events(tid)) == n
    refolds(r, tid)


def test_only_an_open_pool_has_playoffs(tmp_path):
    r = runner(tmp_path)
    tid = r.create("cup", "round_robin", 1, entrants=people("Ann", "Bob"))["tournament_id"]
    with pytest.raises(ValueError):
        r.start_playoffs(tid, 2, 1)
    r.draw(tid)
    with pytest.raises(ValueError):
        r.start_playoffs(tid, 2, 1)


def test_two_taps_on_start_playoffs_journal_one(tmp_path):
    r = runner(tmp_path)
    tid, _ = pool(r, "Ann", "Bob", "Cat", "Dan")
    errs = []

    def go():
        try:
            r.start_playoffs(tid, 4, 1)
        except ValueError as e:
            errs.append(str(e))
    th = [threading.Thread(target=go) for _ in range(2)]
    for x in th:
        x.start()
    for x in th:
        x.join()
    assert types(r, tid).count("playoffs_started") == 1 and len(errs) == 1
    refolds(r, tid)
