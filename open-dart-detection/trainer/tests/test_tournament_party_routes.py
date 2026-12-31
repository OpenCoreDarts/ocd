"""The open pool over HTTP: made in one call, any open match, playoffs."""
import pytest

from trainer.tests.test_tournament_recovery import _app


def _pool(c, *names, **kw):
    r = c.post("/tournament/new", json={
        "name": "evening", "format": "open_pool", "legs_to_win": 1, "ranked": False,
        "starter_mode": "off", "entrants": [n if isinstance(n, dict) else {"name": n} for n in names], **kw})
    assert r.status_code == 200, r.text
    return r.json()["tournament_id"]


def _get(c, tid):
    r = c.get("/tournament/%s" % tid)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_pool_is_made_with_its_players_and_any_match_starts(tmp_path):
    c = _app(tmp_path)
    tid = _pool(c, "ann", {"name": "bob", "start": 301, "out": "straight"}, "cat",
                handicap=True, target_games=3)
    s = _get(c, tid)
    assert s["cfg"]["target_games"] == 3 and s["cfg"]["handicap"] is True
    assert [x["slot_id"] for x in s["playable_slots"]] == ["pool-0-1", "pool-0-2", "pool-1-2"]
    r = c.post("/tournament/%s/match/start" % tid, json={"slot_id": "pool-1-2"})
    assert r.status_code == 200, r.text
    assert c.get("/status").json()["state"]["remaining"] == [301, 501]
    r = c.post("/tournament/%s/entrant" % tid, json={"name": "dan", "start": 170})
    assert r.status_code == 200, r.text
    assert _get(c, tid)["entrants"][r.json()["entrant_id"]]["start"] == 170
    assert c.post("/tournament/%s/match/start" % tid, json={}).status_code == 409


@pytest.mark.parametrize("bad, code", [
    ({"start": 701}, 422), ({"out": "master"}, 422), ({"target_games": 9}, 422),
    ({"entrants": [{"name": "ann"}, {"name": "Ann "}]}, 422), ({"entrants": [{"name": "al"}]}, 400),
    ({"entrants": [{"name": "player"}]}, 400), ({"entrants": [{"name": "ann", "start": 301}]}, 409),
    ({"legs_to_win": 0}, 409)])
def test_a_refused_tournament_leaves_nothing_behind(tmp_path, bad, code):
    c = _app(tmp_path)
    r = c.post("/tournament/new", json={"name": "evening", "format": "open_pool", "legs_to_win": 1, **bad})
    assert r.status_code == code, r.text
    assert c.get("/tournaments").json() == []


def test_the_old_calls_mean_what_they_meant(tmp_path):
    c = _app(tmp_path)
    tid = c.post("/tournament/new", json={"name": "cup", "format": "single_elim", "legs_to_win": 1,
                                          "ranked": False}).json()["tournament_id"]
    cfg = _get(c, tid)["cfg"]
    assert (cfg["start"], cfg["double_out"], cfg["starter_mode"], cfg["handicap"]) == (501, True, "off", False)
    assert _get(c, tid)["entrants"] == {} and _get(c, tid)["playable_slots"] == []


def test_playoffs_over_http(tmp_path):
    from trainer.tests.test_tournament_retire import _win_match_for_first_thrower
    c = _app(tmp_path)
    tid = _pool(c, "ann", "bob", "cat")
    url = "/tournament/%s/playoffs" % tid
    assert c.post(url, json={"size": 0, "legs_to_win": 1}).status_code == 409   # nothing played yet
    for size in (1, 9, 10, -1):
        assert c.post(url, json={"size": size, "legs_to_win": 1}).status_code == 422
    assert c.post(url, json={"size": 4, "legs_to_win": 1}).status_code == 409   # only three players
    assert c.post("/tournament/nope/playoffs", json={"size": 2, "legs_to_win": 1}).status_code == 404
    c.post("/tournament/%s/match/start" % tid, json={})
    assert c.post(url, json={"size": 2, "legs_to_win": 1}).status_code == 409   # a match is on the board
    _win_match_for_first_thrower(c)
    body = {"size": 3, "legs_to_win": 1, "final_legs_to_win": 2}
    ahead = c.post(url + "/preview", json=body)
    assert ahead.status_code == 200 and ahead.json()["left"] == 2 and ahead.json()["plan"]["matches"] == 2
    assert _get(c, tid)["engine"]["phase"] == "pool"
    body["size"], ids = 2, list(_get(c, tid)["entrants"])
    assert c.post(url, json={**body, "seeds": [ids[0], "ghost"]}).status_code == 409
    r = c.post(url, json={**body, "seeds": [ids[2], ids[0]]})
    assert r.status_code == 200 and r.json()["seeds"] == [ids[2], ids[0]], r.text
    s = _get(c, tid)
    assert s["engine"]["phase"] == "playoffs" and s["next_match"]["legs_to_win"] == 2
    assert c.post(url, json={"size": 2, "legs_to_win": 1}).status_code == 409
    assert c.post("/tournament/%s/entrant" % tid, json={"name": "dan"}).status_code == 409


def test_the_pace_of_this_board_is_not_a_tournament(tmp_path):
    c = _app(tmp_path)
    r = c.get("/tournament/pace")
    assert r.status_code == 200, r.text
    assert r.json() == {"source": "default", "sample_legs": 0, "leg_501_do_avg_min": 8.5,
                        "leg_501_do_slow_min": 11.0, "gap_avg_min": 1.5, "gap_max_min": 2.5}


def test_away_for_a_bit_over_http(tmp_path):
    cl = _app(tmp_path)
    tid = cl.post("/tournament/new", json={"name": "evening", "format": "open_pool", "legs_to_win": 1, "ranked": False,
                                           "entrants": [{"name": n} for n in ("ann", "bob", "cat")]}).json()["tournament_id"]
    ann = next(k for k, e in cl.get("/tournament/%s" % tid).json()["entrants"].items() if e["name"] == "ann")
    path = "/tournament/%s/away" % tid
    assert cl.post(path, json={"entrant_id": ann, "away": True}).status_code == 200
    assert cl.get("/tournament/%s" % tid).json()["engine"]["away"] == [ann]
    assert cl.post(path, json={"entrant_id": "ghost", "away": True}).status_code == 409
    assert cl.post("/tournament/nope/away", json={"entrant_id": ann, "away": True}).status_code == 404
    assert cl.post(path, json={"entrant_id": ann}).status_code == 422
    assert cl.post(path, json={"entrant_id": ann, "away": False}).status_code == 200
    assert cl.get("/tournament/%s" % tid).json()["engine"]["away"] == []
