"""Open doubles on the board: four people at one 2v2 match, through the real game and its journal."""
from __future__ import annotations

import pytest

from trainer.tests.test_tournament_recovery import (
    _app, _copy_out_truncated, _journal_events, _snapshot_state, _throw)

SIX = ("Ann", "Bob", "Cat", "Dan", "Eve", "Sam")


def new(c, *names, legs=1, status=200, **kw):
    r = c.post("/tournament/new", json={
        "name": "evening", "format": "open_doubles", "legs_to_win": legs, "ranked": False,
        "starter_mode": "off", **({"entrants": [{"name": n} for n in names]} | kw)})
    assert r.status_code == status, r.text
    return r.json().get("tournament_id") if status == 200 else r.json()["detail"]


def get(c, tid):
    r = c.get("/tournament/%s" % tid)
    assert r.status_code == 200, r.text
    return r.json()


def start(c, tid, *names, slot_id=None):
    """The match of these four: the first two are a pair."""
    if names:
        at = list(SIX)
        n = 1 + len(get(c, tid)["engine"]["results"])
        slot_id = "dbl-%d-%d.%d-%d.%d" % (n, *(at.index(x) for x in names))
    r = c.post("/tournament/%s/match/start" % tid, json={"slot_id": slot_id} if slot_id else {})
    assert r.status_code == 200, r.text
    return r.json()


def visit(c, *darts):
    for d in darts:
        _throw(c, d)
    c.post("/visit/new")


def win_leg(c, first=True):
    """Whoever is at the oche wins with their pair in five visits; or the other pair does."""
    if not first:
        visit(c, "MISS", "MISS", "MISS")
    for _ in range(2):
        visit(c, "T20", "T20", "T20")
        visit(c, "MISS", "MISS", "MISS")
    for d in ("T20", "T19", "D12"):
        _throw(c, d)


def row(c, tid, name):
    st = get(c, tid)
    return next(r for r in st["standings"] if st["entrants"][r["entrant"]]["name"] == name)


def test_four_people_play_and_each_gets_a_win_or_a_loss(tmp_path):
    c = _app(tmp_path)
    tid = new(c, *SIX)
    st = get(c, tid)
    assert st["cfg"]["ranked"] is False and st["next_match"]["a2"] and st["next_match"]["b2"]
    view = start(c, tid, "Ann", "Dan", "Bob", "Cat")
    assert view["state"]["players"] == ["Ann", "Bob", "Dan", "Cat"]          # the order they throw in
    assert view["state"]["teams"] == [["Ann", "Dan"], ["Bob", "Cat"]]
    lm = get(c, tid)["live_match"]
    assert lm["players"] == ["Ann", "Bob", "Dan", "Cat"] and len(set(lm["entrants"])) == 4
    win_leg(c)
    assert c.app.state.ctx.tournaments.live() is None
    assert [(row(c, tid, n)["wins"], row(c, tid, n)["losses"]) for n in SIX] == [
        (1, 0), (0, 1), (0, 1), (1, 0), (0, 0), (0, 0)]
    assert {"Eve", "Sam"} <= {get(c, tid)["entrants"][get(c, tid)["next_match"][k]]["name"]
                              for k in ("a", "b", "a2", "b2")}


def test_the_other_pair_can_win_too(tmp_path):
    c = _app(tmp_path)
    tid = new(c, *SIX)
    start(c, tid, "Ann", "Dan", "Bob", "Cat")
    win_leg(c, first=False)
    assert [row(c, tid, n)["wins"] for n in SIX] == [0, 1, 1, 0, 0, 0]
    won = [e for e in _journal_events(tmp_path, tid) if e["type"] == "match_won"]
    assert won[0]["legs"] == [1, 0] and "totals" not in won[0]


def test_every_dart_is_the_throwers_own_in_the_journal(tmp_path):
    c = _app(tmp_path)
    tid = new(c, *SIX)
    start(c, tid, "Ann", "Dan", "Bob", "Cat")
    for _ in range(5):
        visit(c, "S20", "S20", "S20")
    ids = {v: k for k, v in ((k, e["name"]) for k, e in get(c, tid)["entrants"].items())}
    thrown = [e["entrant"] for e in _journal_events(tmp_path, tid) if e["type"] == "throw_committed"]
    assert thrown == [ids[n] for n in ("Ann", "Bob", "Dan", "Cat", "Ann") for _ in range(3)]


def test_a_crash_after_every_dart_comes_back_to_it(tmp_path):
    live = tmp_path / "live"
    live.mkdir()
    c = _app(live)
    tid = new(c, *SIX, legs=2)
    start(c, tid, "Ann", "Dan", "Bob", "Cat")
    marks = []

    def mark():
        if c.app.state.ctx.tournaments.live() is not None:
            marks.append((len(_journal_events(live, tid)), _snapshot_state(c.get("/status").json())))
    mark()
    for darts in (("T20",) * 3, ("MISS",) * 3, ("T20",) * 3, ("MISS",) * 3, ("T20", "T19", "D12"),
                  ("T20",) * 3, ("S5",) * 3, ("T20",)):
        for d in darts:
            _throw(c, d)
            mark()
        if len(darts) == 3:
            c.post("/visit/new")
            mark()
    assert marks[-1][1]["legs"] == [1, 0] and len({m[1]["cur"] for m in marks}) == 4
    for k, want in dict(marks).items():
        crash = tmp_path / ("crash-%d" % k)
        _copy_out_truncated(live, crash, tid, k)
        c2 = _app(crash)
        r = c2.post("/tournament/%s/match/resume" % tid)
        assert r.status_code == 200, "k=%d: %s" % (k, r.text)
        assert _snapshot_state(r.json()) == want, k
        assert r.json()["state"]["teams"] == [["Ann", "Dan"], ["Bob", "Cat"]]


def test_a_resumed_match_is_played_to_its_end(tmp_path):
    live, crash = tmp_path / "live", tmp_path / "crash"
    live.mkdir()
    c = _app(live)
    tid = new(c, *SIX)
    start(c, tid, "Ann", "Dan", "Bob", "Cat")
    for _ in range(2):
        visit(c, "T20", "T20", "T20")
        visit(c, "MISS", "MISS", "MISS")
    _copy_out_truncated(live, crash, tid, len(_journal_events(live, tid)))
    c2 = _app(crash)
    assert c2.post("/tournament/%s/match/resume" % tid).status_code == 200
    for d in ("T20", "T19", "D12"):
        _throw(c2, d)
    assert [row(c2, tid, n)["wins"] for n in SIX] == [1, 0, 0, 1, 0, 0]


def test_a_corrected_dart_and_a_takeout_taken_back_still_resume(tmp_path):
    live, crash = tmp_path / "live", tmp_path / "crash"
    live.mkdir()
    c = _app(live)
    tid = new(c, *SIX)
    start(c, tid, "Ann", "Dan", "Bob", "Cat")
    visit(c, "S20", "S20", "S20")
    for d in ("S20", "S20", "S5"):
        _throw(c, d)
    want = _snapshot_state(c.get("/status").json())
    _copy_out_truncated(live, crash, tid, len(_journal_events(live, tid)))
    c2 = _app(crash)
    r = c2.post("/tournament/%s/match/resume" % tid)
    assert r.status_code == 200 and _snapshot_state(r.json()) == want


@pytest.mark.parametrize("first", [0, 1])
def test_whoever_is_nearest_the_bull_throws_first_for_their_pair(tmp_path, first):
    c = _app(tmp_path)
    tid = new(c, *SIX, starter_mode="bulloff_nearest")
    start(c, tid, "Ann", "Dan", "Bob", "Cat")
    st = c.get("/status").json()
    assert st["state"]["game"] == "bulloff"
    for i in range(len(st["state"]["players"])):              # who opens the bull-off is drawn
        seat = c.get("/status").json()["state"]["current"]
        x = 0.0 if seat == first else 40.0 + 5 * i
        assert c.post("/throw", json={"confirmed_mm": {"x": x, "y": 0.0}}).status_code == 200
    st = c.get("/status").json()["state"]
    assert st["game"] == "match501" and st["teams"] == [["Ann", "Dan"], ["Bob", "Cat"]]
    assert st["current"] == first                             # nearest throws, not just their pair
    want = _snapshot_state(c.get("/status").json())
    crash = tmp_path.parent / (tmp_path.name + "-crash")
    _copy_out_truncated(tmp_path, crash, tid, len(_journal_events(tmp_path, tid)))
    r = _app(crash).post("/tournament/%s/match/resume" % tid)
    assert r.status_code == 200 and _snapshot_state(r.json()) == want


def test_the_final_and_who_won(tmp_path):
    c = _app(tmp_path)
    tid = new(c, *SIX)
    start(c, tid, "Ann", "Dan", "Bob", "Cat")
    win_leg(c)
    start(c, tid, "Ann", "Eve", "Bob", "Sam")
    win_leg(c)
    prev = c.post("/tournament/%s/playoffs/preview" % tid, json={"size": 4, "legs_to_win": 1})
    assert prev.status_code == 200 and prev.json()["left"] == 1, prev.text
    [m] = [m for s in prev.json()["plan"]["sections"] for r in s["rounds"] for m in r["matches"]]
    assert m["a2"] and m["b2"]
    r = c.post("/tournament/%s/playoffs" % tid, json={"size": 4, "legs_to_win": 1})
    assert r.status_code == 200, r.text
    top = r.json()["seeds"]
    nm = get(c, tid)["next_match"]
    assert [nm["a"], nm["a2"], nm["b"], nm["b2"]] == [top[0], top[3], top[1], top[2]]
    start(c, tid)
    win_leg(c)
    st = get(c, tid)
    assert st["completed"] and [r["entrant"] for r in st["standings"][:2]] == [top[0], top[3]]
    assert [r["rank"] for r in st["standings"][:4]] == [1, 1, 3, 3]


def test_leaving_before_the_final_gives_it_to_the_other_pair(tmp_path):
    c = _app(tmp_path)
    tid = new(c, *SIX)
    start(c, tid, "Ann", "Dan", "Bob", "Cat")
    win_leg(c)
    top = c.post("/tournament/%s/playoffs" % tid, json={"size": 4, "legs_to_win": 1}).json()["seeds"]
    assert set(get(c, tid)["retirable"]) == set(top)
    r = c.post("/tournament/%s/retire" % tid, json={"entrant_id": top[2]})
    assert r.status_code == 200 and r.json()["walkovers"] == 1, r.text
    st = get(c, tid)
    assert st["completed"] and {x["entrant"] for x in st["standings"][:2]} == {top[0], top[3]}


def test_people_come_and_go_and_a_voided_match_is_played_again(tmp_path):
    c = _app(tmp_path)
    tid = new(c, "Ann", "Bob", "Cat")
    assert get(c, tid)["engine"] is None
    r = c.post("/tournament/%s/match/start" % tid, json={})
    assert r.status_code == 409 and "four players" in r.json()["detail"]
    dan = c.post("/tournament/%s/entrant" % tid, json={"name": "Dan"}).json()["entrant_id"]
    first = get(c, tid)["next_match"]["slot_id"]
    start(c, tid)
    r = c.post("/tournament/%s/retire" % tid, json={"entrant_id": dan})
    assert r.status_code != 200 and "live match" in r.json()["detail"]
    assert c.post("/tournament/%s/match/void" % tid, json={"match_id": "%s/%s" % (tid, first)}).status_code == 200
    assert get(c, tid)["next_match"]["slot_id"] == first
    assert c.post("/tournament/%s/retire" % tid, json={"entrant_id": dan}).status_code == 200
    assert get(c, tid)["next_match"] is None
    assert c.post("/tournament/%s/entrant" % tid, json={"name": "dan"}).json()["entrant_id"] == dan
    assert get(c, tid)["next_match"]["slot_id"] == first


def test_the_board_answers_who_these_people_can_play(tmp_path):
    c = _app(tmp_path)
    tid = new(c, *SIX)
    ids = {e["name"]: k for k, e in get(c, tid)["entrants"].items()}

    def ask(*names):
        r = c.get("/tournament/%s/matches" % tid, params={"who": ",".join(ids[n] for n in names)})
        assert r.status_code == 200, r.text
        return r.json()["matches"]
    got = ask("Eve", "Sam")
    assert got and all({ids["Eve"], ids["Sam"]} <= {m["a"], m["b"], m["a2"], m["b2"]} for m in got)
    assert len(ask("Ann", "Bob", "Eve", "Sam")) == 3
    start(c, tid, slot_id=ask("Ann", "Bob", "Eve", "Sam")[2]["slot_id"])
    assert sorted(c.get("/status").json()["state"]["players"]) == ["Ann", "Bob", "Eve", "Sam"]


@pytest.mark.parametrize("bad, says", [
    ({"handicap": True}, "handicap"),
    ({"entrants": [{"name": "Pat%d" % i} for i in range(17)]}, "up to 16"),
])
def test_what_doubles_do_not_have_is_refused(tmp_path, bad, says):
    assert says in new(_app(tmp_path), *(() if "entrants" in bad else SIX), status=409, **bad)


def test_the_preview_says_who_would_start(tmp_path):
    c = _app(tmp_path)
    body = {"name": "x", "format": "open_doubles", "legs_to_win": 1, "target_games": 3}
    r = c.post("/tournament/preview", json={**body, "entrants": [{"name": n} for n in SIX]})
    assert r.status_code == 200, r.text
    rows = r.json()["plan"]["sections"][0]["rounds"][0]["matches"]
    assert all(len({m["a"], m["b"], m["a2"], m["b2"]}) == 4 for m in rows)
    r = c.post("/tournament/preview", json={**body, "entrants": [{"name": n} for n in SIX[:3]]})
    assert r.status_code == 409 and "4" in r.json()["detail"]
