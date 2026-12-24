"""A retired entrant gets no more matches (`entrant_retired`:
"remaining matches become walkovers"). Before 0.11.37 a retire walked over only the slots
already seated; a retired player seated LATER (a bracket that moved on) was offered as a match,
and a double elim where all but one retired never completed."""
from trainer.tests.test_tournament_recovery import _app, _journal_events, _throw
from trainer.tests.test_tournament_runner import StubPipe, stub_ctx
from trainer.tournament.runner import TournamentRunner


def _win_match_for_first_thrower(c):
    """legs_to_win=1, starter off: seat a throws first and checks out in nine darts."""
    for visit in (("T20",) * 3, ("MISS",) * 3, ("T20",) * 3, ("MISS",) * 3):
        for s in visit:
            _throw(c, s)
        c.post("/visit/new")
    for s in ("T20", "T19", "D12"):
        _throw(c, s)


def test_a_retired_winner_seated_later_is_walked_over_and_the_cup_completes(tmp_path):
    c = _app(tmp_path)
    tid = c.post("/tournament/new", json={"name": "retire night", "format": "single_elim",
                                          "legs_to_win": 1, "ranked": False}).json()["tournament_id"]
    ids = {n: c.post("/tournament/%s/entrant" % tid, json={"name": n}).json()["entrant_id"]
           for n in ("ann", "bob", "cid", "dan")}
    order = [ids[n] for n in ("ann", "bob", "cid", "dan")]   # seats: ann v dan, bob v cid
    assert c.post("/tournament/%s/draw" % tid, json={"order": order}).status_code == 200
    assert c.post("/tournament/%s/match/start" % tid, json={}).status_code == 200
    _win_match_for_first_thrower(c)                           # ann beats dan
    r = c.post("/tournament/%s/retire" % tid, json={"entrant_id": ids["ann"]})
    assert r.status_code == 200 and r.json()["walkovers"] == 0   # her final is not seated yet
    s = c.post("/tournament/%s/match/start" % tid, json={})
    assert s.status_code == 200, s.text
    _win_match_for_first_thrower(c)                           # bob beats cid
    st = c.get("/tournament/%s" % tid).json()
    assert st["completed"] is True, st
    assert st["next_match"] is None
    assert st["standings"][0]["entrant"] == ids["bob"]
    final = [e for e in _journal_events(tmp_path, tid)
             if e["type"] == "match_won" and e["match_id"].endswith("se-r2-m0")]
    assert final and final[0]["walkover"] is True and final[0]["winner_entrant"] == ids["bob"]


def test_double_elim_completes_when_all_but_one_retire(tmp_path):
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("last one standing", "double_elim", legs_to_win=1)["tournament_id"]
    ids = [r.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob", "cid", "dan")]
    r.draw(tid, order=ids)
    for eid in ids[:3]:
        r.retire(tid, eid)
    t = r.tournament(tid)
    assert t.completed, t.engine.state()
    assert t.engine.standings()[0]["entrant"] == ids[3]
    assert any(e["type"] == "completed" for e in r._events(tid))


def test_no_match_is_ever_offered_with_a_retired_entrant(tmp_path):
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("five", "double_elim", legs_to_win=1)["tournament_id"]
    ids = [r.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob", "cid", "dan", "eve")]
    r.draw(tid, order=ids)
    r.retire(tid, ids[1])
    r.retire(tid, ids[4])
    t = r.tournament(tid)
    retired = {ids[1], ids[4]}
    for s in t.engine.playable_matches():
        assert not ({s.a, s.b} & retired), s


def test_the_board_says_who_can_still_be_retired(tmp_path):
    """The in-page Retire list offers only entrants a retire applies to."""
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("who is in", "single_elim", legs_to_win=1)["tournament_id"]
    ids = [r.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob", "cid", "dan")]
    assert r.state(tid)["retirable"] == []                  # before the draw: nothing to retire
    r.draw(tid, order=ids)
    assert r.state(tid)["retirable"] == ids
    r.retire(tid, ids[3])                                   # dan out: ann walks over him
    assert r.state(tid)["retirable"] == ids[:3]
    r.retire(tid, ids[2])                                   # cid out: bob walks over him
    assert r.state(tid)["retirable"] == ids[:2]             # the knocked-out are not offered


def _four(c, fmt="single_elim"):
    tid = c.post("/tournament/new", json={"name": "four", "format": fmt, "legs_to_win": 1,
                                          "ranked": False}).json()["tournament_id"]
    ids = {n: c.post("/tournament/%s/entrant" % tid, json={"name": n}).json()["entrant_id"]
           for n in ("ann", "bob", "cid", "dan")}
    order = [ids[n] for n in ("ann", "bob", "cid", "dan")]   # seats: ann v dan, bob v cid
    assert c.post("/tournament/%s/draw" % tid, json={"order": order}).status_code == 200
    return tid, ids


def test_a_retire_during_a_live_match_never_loses_that_match(tmp_path):
    """A walkover is journaled as a match_started + match_won pair; written while another match
    is in flight it would take that match's place in the fold. The walkover waits for the live
    match's result, and the live match's result lands in the bracket."""
    c = _app(tmp_path)
    tid, ids = _four(c)
    assert c.post("/tournament/%s/match/start" % tid, json={}).status_code == 200   # ann v dan
    r = c.post("/tournament/%s/retire" % tid, json={"entrant_id": ids["cid"]})
    assert r.status_code == 200, r.text
    tr = c.app.state.ctx.tournaments
    assert tr.tournament(tid).live_match is not None
    _win_match_for_first_thrower(c)                           # ann beats dan
    st = c.get("/tournament/%s" % tid).json()
    res = st["engine"]["results"]
    assert res["se-r1-m0"]["winner"] == ids["ann"], res
    assert res["se-r1-m1"]["winner"] == ids["bob"] and res["se-r1-m1"]["legs"] == [0, 0], res
    assert st["next_match"]["slot_id"] == "se-r2-m0"


def test_a_retire_while_a_match_is_paused_never_loses_that_match(tmp_path):
    """The same with the match paused (New game → Abandon & continue), then resumed."""
    c = _app(tmp_path)
    tid, ids = _four(c)
    assert c.post("/tournament/%s/match/start" % tid, json={}).status_code == 200
    _throw(c, "T20")
    assert c.post("/game/abandon", json={"reason": "new_game"}).status_code == 200
    assert c.post("/tournament/%s/retire" % tid, json={"entrant_id": ids["cid"]}).status_code == 200
    # a second tablet cannot start another match over the paused one
    s = c.post("/tournament/%s/match/start" % tid, json={})
    assert s.status_code == 409 and "in flight" in s.json()["detail"], s.text
    assert c.post("/tournament/%s/match/resume" % tid).status_code == 200
    for s in ("T20", "T20"):
        _throw(c, s)
    c.post("/visit/new")
    for visit in (("MISS",) * 3, ("T20",) * 3, ("MISS",) * 3):
        for s in visit:
            _throw(c, s)
        c.post("/visit/new")
    for s in ("T20", "T19", "D12"):
        _throw(c, s)
    res = c.get("/tournament/%s" % tid).json()["engine"]["results"]
    assert res["se-r1-m0"]["winner"] == ids["ann"], res
    assert res["se-r1-m1"]["winner"] == ids["bob"], res


def test_a_void_pays_the_walkovers_it_reopens(tmp_path):
    """A void of the live match drops it; a retire that waited on it is paid at once."""
    c = _app(tmp_path)
    tid, ids = _four(c)
    assert c.post("/tournament/%s/match/start" % tid, json={}).status_code == 200
    assert c.post("/tournament/%s/retire" % tid, json={"entrant_id": ids["cid"]}).status_code == 200
    mid = c.get("/tournament/%s" % tid).json()["live_match"]["match_id"]
    assert c.post("/tournament/%s/match/void" % tid, json={"match_id": mid}).status_code == 200
    res = c.get("/tournament/%s" % tid).json()["engine"]["results"]
    assert res["se-r1-m1"]["winner"] == ids["bob"], res


def test_retiring_a_retired_entrant_is_refused(tmp_path):
    c = _app(tmp_path)
    tid, ids = _four(c)
    assert c.post("/tournament/%s/retire" % tid, json={"entrant_id": ids["cid"]}).status_code == 200
    r = c.post("/tournament/%s/retire" % tid, json={"entrant_id": ids["cid"]})
    assert r.status_code == 422 and "already retired" in r.json()["detail"], r.text
    assert sum(1 for e in _journal_events(tmp_path, tid) if e["type"] == "entrant_retired") == 1


def test_a_start_after_the_sweep_paid_walkovers_says_the_bracket_moved(tmp_path):
    """An old stuck cup: the page offers the match it last saw; the sweep pays a walkover first,
    so that slot may not be next any more — the board says the bracket was updated."""
    c = _app(tmp_path)
    tid, ids = _four(c)
    tr = c.app.state.ctx.tournaments
    tr._journal(tid).append({"type": "entrant_retired", "entrant_id": ids["dan"]})  # unpaid
    r = c.post("/tournament/%s/match/start" % tid, json={"slot_id": "se-r1-m0"})
    assert r.status_code == 409 and "bracket was updated" in r.json()["detail"], r.text
    st = c.get("/tournament/%s" % tid).json()
    assert st["engine"]["results"]["se-r1-m0"]["winner"] == ids["ann"]
    assert c.post("/tournament/%s/match/start" % tid,
                  json={"slot_id": st["next_match"]["slot_id"]}).status_code == 200
