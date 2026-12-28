"""A round robin that ends level is settled by deciding legs, and is read back from its journal like
any other match. Those legs exist only once the schedule is played, so a refold has to make them."""
from trainer.tests.test_tournament_runner import StubPipe, stub_ctx
from trainer.tournament.formats import Result, RoundRobin
from trainer.tournament.runner import TournamentRunner


def _runner(tmp_path):
    ctx, pipe = stub_ctx(tmp_path), StubPipe()
    pipe.st = ctx.st
    return TournamentRunner(ctx, pipe)


def _win(r, tid, winner):
    live = r._live
    r._safe_append(tid, [{"type": "match_won", "match_id": live["match_id"], "set": 1,
                          "winner_entrant": winner, "legs": [1, 0]}])
    r._live = None
    r.ctx.st.game = None


def _circle(tmp_path):
    """Ann beats Bob, Bob beats Cat, Cat beats Ann: all level after the schedule."""
    r = _runner(tmp_path)
    tid = r.create("cup", "round_robin", 1)["tournament_id"]
    ids = [r.add_entrant(tid, n)["entrant_id"] for n in ("Ann", "Bob", "Cat")]
    r.draw(tid, order=ids)
    beats = {frozenset(ids[:2]): ids[0], frozenset(ids[1:]): ids[1], frozenset((ids[0], ids[2])): ids[2]}
    for _ in range(3):
        r.start_next_match(tid)
        _win(r, tid, beats[frozenset(r._live["entrants"])])
    return r, tid, ids


def test_a_round_robin_that_ends_level_can_be_finished(tmp_path):
    r, tid, ids = _circle(tmp_path)
    n = 0
    while not r.tournament(tid).completed:
        r.start_next_match(tid)
        assert r._live["slot_id"].startswith("rr-tb-")
        _win(r, tid, min(r._live["entrants"], key=ids.index))
        n += 1
        assert n < 10
    assert r.state(tid)["standings"][0]["entrant"] == ids[0]
    fresh = _runner(tmp_path)
    assert fresh.state(tid) == r.state(tid)


def test_deciding_legs_are_the_same_however_the_table_was_read():
    asked, silent = (RoundRobin(["a", "b", "c"], 1) for _ in range(2))
    for sid, w in (("rr-m0", "b"), ("rr-m1", "a"), ("rr-m2", "c")):
        for eng in (asked, silent):
            pair = eng.schedule[int(sid[4:])]
            eng.record_result(Result(sid, w if w in pair else pair[0], (1, 0)))
        asked.next_match()
        asked.is_complete()
    while (s := asked.next_match()) is not None:
        asked.record_result(Result(s.slot_id, s.a, (1, 0)))
        silent.record_result(Result(s.slot_id, s.a, (1, 0)))
    assert asked.state() == silent.state()


def test_one_unreadable_tournament_does_not_hide_the_others(tmp_path):
    r = _runner(tmp_path)
    good = r.create("good", "round_robin", 1)["tournament_id"]
    bad = r.create("bad", "round_robin", 1)["tournament_id"]
    ids = [r.add_entrant(bad, n)["entrant_id"] for n in ("Ann", "Bob")]
    r.draw(bad, order=ids)
    r._journal(bad).append_all([
        {"type": "match_started", "match_id": bad + "/rr-m7", "slot_id": "rr-m7", "run_id": None,
         "entrants": ids, "ranked": False, "legs_to_win": 1, "set": 1},
        {"type": "match_won", "match_id": bad + "/rr-m7", "set": 1, "winner_entrant": ids[0], "legs": [1, 0]}])
    rows = {x["tournament_id"]: x for x in r.list_tournaments()}
    assert rows[good]["name"] == "good" and rows[bad]["corrupt"] is True
    assert {x["tournament_id"] for x in r.resume_scan()} == {good, bad}
