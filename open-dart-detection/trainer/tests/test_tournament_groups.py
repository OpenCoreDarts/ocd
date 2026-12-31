"""Groups and finals on the board, and the overview before any tournament starts."""
import json

import pytest

from trainer.tests.test_tournament_party import decide, people, play, refolds, runner, types
from trainer.tests.test_tournament_recovery import _app, _journal_events, _throw

NAMES = ["Ann", "Bob", "Cat", "Dan", "Eve", "Alex", "Sam", "Max", "Zoe", "Frieda"]


def cup(r, n=8, fmt="groups_finals", **kw):
    tid = r.create("evening", fmt, **{"legs_to_win": 1, "ranked": False, "draw": True, **kw,
                                      "entrants": people(*NAMES[:n])})["tournament_id"]
    return tid, list(r.tournament(tid).entrants)


def to_the_finals(r, tid, **kw):
    """Every group match, and the finals as they were planned or changed."""
    groups_only(r, tid)
    go(r, tid, **kw)


def groups_only(r, tid):
    while (m := r.state(tid)["next_match"]) and m["slot_id"].startswith("g"):
        play(r, tid)


def go(r, tid, **kw):
    f = r.tournament(tid).engine
    return r.start_finals(tid, **{"semis": f.semis, "legs_to_win": f.finals_legs_to_win,
                                  "final_legs_to_win": f.final_legs_to_win, **kw})


def asks_for_the_finals(r, tid):
    e = r.state(tid)["engine"]
    return e["groups_done"] and not e["finals"]["open"]


# -- made in one step ----------------------------------------------------------------------------

@pytest.mark.parametrize("fmt", ["groups_finals", "single_elim", "double_elim", "round_robin"])
def test_the_overview_starts_the_tournament_in_one_step(tmp_path, fmt):
    r = runner(tmp_path)
    tid, ids = cup(r, 6, fmt)
    s = r.state(tid)
    assert s["order"] == ids                            # the players came in the order of the draw
    assert types(r, tid)[:8] == ["created"] + ["entrant_added"] * 6 + ["draw"]
    assert s["next_match"] is not None
    r.start_next_match(tid)
    refolds(r, tid)


def test_byes_are_awarded_with_it(tmp_path):
    r = runner(tmp_path)
    tid, ids = cup(r, 6, "single_elim")
    assert [e["entrant_id"] for e in r._events(tid) if e["type"] == "bye_awarded"] == ids[:2]


def test_a_pool_has_no_draw_to_make(tmp_path):
    r = runner(tmp_path)
    tid, ids = cup(r, 4, "open_pool")
    assert "draw" not in types(r, tid) and r.state(tid)["order"] == ids


@pytest.mark.parametrize("fmt, n, says", [
    ("groups_finals", 5, "6 to 10 players"), ("groups_finals", 0, "6 to 10 players"),
    ("single_elim", 1, "at least 2")])
def test_a_wrong_number_of_players_leaves_nothing_behind(tmp_path, fmt, n, says):
    r = runner(tmp_path)
    with pytest.raises(ValueError, match=says):
        cup(r, n, fmt)
    assert r.list_tournaments() == []


def test_the_players_can_still_come_one_by_one(tmp_path):
    r = runner(tmp_path)
    tid = r.create("evening", "groups_finals", 1, semis=False)["tournament_id"]
    for n in NAMES[:5]:
        r.add_entrant(tid, n)
    with pytest.raises(ValueError, match="6 to 10 players"):
        r.draw(tid)
    r.add_entrant(tid, NAMES[5])
    r.draw(tid)
    assert r.state(tid)["engine"]["semis"] is False
    with pytest.raises(ValueError, match="closed"):
        r.add_entrant(tid, NAMES[6])


def test_the_semi_finals_are_a_choice(tmp_path):
    r = runner(tmp_path)
    for kw, semis in (({}, True), ({"semis": True}, True), ({"semis": False}, False)):
        tid, _ = cup(r, 8, **kw)
        assert r.tournament(tid).cfg["semis"] is semis
        assert ("p1-s0" in {m.slot_id for m in r.tournament(tid).engine.after}) is semis
        refolds(r, tid)
    assert "semis" not in r.tournament(cup(r, 8, "single_elim", semis=True)[0]).cfg


def test_one_leg_decides_so_a_bull_off_says_who_throws_first(tmp_path):
    r = runner(tmp_path)
    assert r.tournament(cup(r)[0]).cfg["starter_mode"] == "bulloff_nearest"
    assert r.tournament(cup(r, legs_to_win=2)[0]).cfg["starter_mode"] == "off"


# -- played ---------------------------------------------------------------------------------------

def test_an_evening_ends_with_a_place_for_everybody(tmp_path):
    r = runner(tmp_path)
    tid, ids = cup(r, 9)
    n = 0
    while r.state(tid)["next_match"]:
        play(r, tid)
        n += 1
        refolds(r, tid)
        if asks_for_the_finals(r, tid):
            assert n == 16
            go(r, tid)
    s = r.state(tid)
    assert n == 24 and s["completed"] and types(r, tid)[-1] == "match_won"
    assert [x["rank"] for x in s["standings"]] == list(range(1, 10))
    assert {x["entrant"] for x in s["standings"]} == set(ids)


def test_whoever_leaves_loses_the_rest(tmp_path):
    r = runner(tmp_path)
    tid, ids = cup(r, 8)
    play(r, tid)
    assert set(r.state(tid)["retirable"]) == set(ids)
    r.retire(tid, ids[0])
    while r.state(tid)["next_match"]:
        s = r.state(tid)
        assert all(ids[0] not in (x["a"], x["b"]) for x in s["playable_slots"])
        play(r, tid)
        r._sweep_walkovers(tid)                         # as after every match on the board
        if asks_for_the_finals(r, tid):
            go(r, tid)
        refolds(r, tid)
    s = r.state(tid)
    assert s["completed"] and ids[0] not in s["retirable"]


def test_nobody_retires_after_their_last_match(tmp_path):
    r = runner(tmp_path)
    tid, _ = cup(r, 8, semis=False)
    to_the_finals(r, tid)
    s = r.state(tid)
    assert len(s["retirable"]) == 8
    play(r, tid)
    assert len(r.state(tid)["retirable"]) == 6


def test_a_group_match_stays_once_the_places_are_being_played(tmp_path):
    r = runner(tmp_path)
    tid, _ = cup(r, 8)
    play(r, tid)
    first = next(iter(r.tournament(tid).engine.results))
    r.void_match(tid, "%s/%s" % (tid, first))
    to_the_finals(r, tid)
    play(r, tid)
    with pytest.raises(ValueError, match="already played"):
        r.void_match(tid, "%s/%s" % (tid, first))
    refolds(r, tid)


# -- the finals are set once the groups are done ---------------------------------------------------

def test_the_finals_card_comes_after_the_last_group_match(tmp_path):
    r = runner(tmp_path)
    tid, _ = cup(r, 8)
    with pytest.raises(ValueError, match="groups are not finished"):
        go(r, tid)
    groups_only(r, tid)
    s = r.state(tid)
    assert asks_for_the_finals(r, tid) and s["next_match"] is None and not s["completed"]
    with pytest.raises(ValueError, match="set up the finals first"):
        r.start_next_match(tid)
    go(r, tid, semis=False, legs_to_win=2, final_legs_to_win=3)
    s = r.state(tid)
    assert types(r, tid)[-1] == "finals_started" and s["next_match"]["legs_to_win"] == 2
    assert s["plan"]["matches"] == 16 and s["cfg"]["semis"] is True       # what was planned stays on record
    refolds(r, tid)
    go(r, tid, semis=True)                              # nobody has played yet: changed again
    assert r.state(tid)["plan"]["matches"] == 20
    refolds(r, tid)
    play(r, tid)
    with pytest.raises(ValueError, match="already been played"):
        go(r, tid, semis=False)
    refolds(r, tid)


def test_the_finals_wait_for_the_match_in_flight(tmp_path):
    r = runner(tmp_path)
    tid, _ = cup(r, 8)
    to_the_finals(r, tid)
    r.start_next_match(tid)
    before = types(r, tid)
    with pytest.raises(ValueError, match="in flight"):
        go(r, tid, semis=False)
    with pytest.raises(ValueError, match="in flight"):
        r.preview_finals(tid, False, 1)
    assert types(r, tid) == before
    r.void_match(tid, r._live["match_id"])
    go(r, tid, semis=False)                             # it was not played: still open
    refolds(r, tid)


@pytest.mark.parametrize("fmt", ["open_pool", "single_elim"])
def test_only_groups_and_finals_has_finals_to_set(tmp_path, fmt):
    r = runner(tmp_path)
    tid, _ = cup(r, 6, fmt)
    with pytest.raises(ValueError, match="only Groups and finals"):
        r.start_finals(tid, True, 1)


def test_whoever_left_loses_the_finals_once_they_are_set(tmp_path):
    r = runner(tmp_path)
    tid, _ = cup(r, 8)
    groups_only(r, tid)
    first = r.state(tid)["engine"]["tables"][0][0]["entrant"]
    r.retire(tid, first)
    assert types(r, tid)[-1] == "entrant_retired" and asks_for_the_finals(r, tid)
    go(r, tid)
    assert types(r, tid)[-3:] == ["finals_started", "match_started", "match_won"]
    refolds(r, tid)
    go(r, tid, semis=False)                             # the walkover goes with the answer it came from
    s = r.state(tid)
    assert set(x for x in s["engine"]["results"] if x[0] == "p") == {"p1-m"}
    refolds(r, tid)
    while r.state(tid)["next_match"]:
        play(r, tid)
        r._sweep_walkovers(tid)
    assert r.state(tid)["completed"]
    refolds(r, tid)


def test_a_look_at_the_finals_writes_nothing(tmp_path):
    r = runner(tmp_path)
    tid, _ = cup(r, 8)
    with pytest.raises(ValueError, match="groups are not finished"):
        r.preview_finals(tid, True, 1)
    groups_only(r, tid)
    before, state = types(r, tid), r.state(tid)
    p = r.preview_finals(tid, False, 2, 3)
    assert p["left"] == 4 and p["results"] == {} and p["plan"]["matches"] == 16
    places = p["plan"]["sections"][-1]["rounds"][0]["matches"]
    assert [m["legs"] for m in places] == [3, 2, 2, 2] and all(m["a"] and m["b"] for m in places)
    assert r.preview_finals(tid, True, 1)["left"] == 8
    assert types(r, tid) == before and r.state(tid) == state
    go(r, tid, semis=False, legs_to_win=2, final_legs_to_win=3)
    assert r.state(tid)["plan"] == p["plan"]            # what was shown is what is played


@pytest.mark.parametrize("semis, left", [(True, 6), (False, 3)])
def test_a_look_at_the_finals_leaves_out_who_left(tmp_path, semis, left):
    r = runner(tmp_path)
    tid, _ = cup(r, 8)
    groups_only(r, tid)
    first = r.state(tid)["engine"]["tables"][0][0]["entrant"]
    r.retire(tid, first)
    p = r.preview_finals(tid, semis, 1)
    assert p["left"] == left
    (gone,) = p["results"].items()
    assert gone[0] == ("p1-s0" if semis else "p1-m") and gone[1]["legs"] == [0, 0]
    go(r, tid, semis=semis)
    n = 0
    while r.state(tid)["next_match"]:
        play(r, tid)
        r._sweep_walkovers(tid)
        n += 1
    assert n == left


# -- the average, counted by the game ------------------------------------------------------------

def _new(c, **kw):
    r = c.post("/tournament/new", json={
        "name": "evening", "format": "groups_finals", "legs_to_win": 1, "ranked": False, "draw": True,
        "start": 170, "out": "straight", "starter_mode": "off",
        "entrants": [{"name": n} for n in NAMES[:8]], **kw})
    assert r.status_code == 200, r.text
    return r.json()["tournament_id"]


def _visit(c, *darts):
    for d in darts:
        _throw(c, d)
    c.post("/visit/new")


def test_the_whole_match_counts_for_the_average(tmp_path):
    c = _app(tmp_path)
    tid = _new(c, legs_to_win=2)
    assert c.post("/tournament/%s/match/start" % tid, json={}).status_code == 200
    _visit(c, "T20", "T20", "S20")                       # leg 1: 140, then 30 with two darts
    _visit(c, "S20", "S20", "MISS")
    _visit(c, "S20", "S10")
    _visit(c, "T20", "T20", "T20")                      # leg 2, the other one throws first: 180 is a bust
    _visit(c, "T20", "T20", "S20")
    _visit(c, "S20", "MISS", "MISS")
    for d in ("S20", "S10"):
        _throw(c, d)
    won, = [e for e in _journal_events(tmp_path, tid) if e["type"] == "match_won"]
    a, b = won["winner_entrant"], won["loser_entrant"]
    assert won["totals"][a] == [340, 10]
    pts, darts = won["totals"][b]
    assert darts == 9 and pts == 60
    s = c.get("/tournament/%s" % tid).json()
    rows = {r["entrant"]: r for t in s["engine"]["tables"] for r in t}
    assert rows[a]["avg"] == 102.0 and rows[b]["avg"] == 20.0


def test_the_other_formats_journal_what_they_always_did(tmp_path):
    from trainer.tests.test_tournament_retire import _win_match_for_first_thrower
    c = _app(tmp_path)
    tid = _new(c, format="single_elim", start=501, out="double", entrants=[{"name": "Ann"}, {"name": "Bob"}])
    c.post("/tournament/%s/match/start" % tid, json={})
    _win_match_for_first_thrower(c)
    won, = [e for e in _journal_events(tmp_path, tid) if e["type"] == "match_won"]
    assert won["legs"] == [1, 0] and c.get("/tournament/%s" % tid).json()["completed"] is True


def test_level_players_are_ordered_by_their_average(tmp_path):
    """Three with two wins each who beat each other in a ring: only the average is left."""
    r = runner(tmp_path)
    tid, _ = cup(r, 8)
    eng = r.tournament(tid).engine
    g = eng.groups[0]
    beats = {(g[0], g[1]), (g[1], g[2]), (g[2], g[0]), (g[0], g[3]), (g[1], g[3]), (g[2], g[3])}
    points = {g[0]: 100, g[1]: 170, g[2]: 130, g[3]: 60}
    for sid, _k, _r, a, b in eng.schedule:
        if a not in g:
            play(r, tid, sid)
            continue
        r.start_next_match(tid, slot_id=sid)
        live, w = r._live, a if (a, b) in beats else b
        assert live is not None
        r._safe_append(tid, [{"type": "match_won", "match_id": live["match_id"], "set": 1,
                              "winner_entrant": w, "legs": [1, 0],
                              "totals": {e: [points[e], 9] for e in (a, b)}}])
        r._live = r.ctx.st.game = None
    table = r.state(tid)["engine"]["tables"][0]
    assert [x["entrant"] for x in table] == [g[1], g[2], g[0], g[3]]
    refolds(r, tid)


RING = [(0, 1), (1, 2), (2, 0)]                       # three who beat each other


def ring(r, tid, points, darts):
    """The first group ends level: `points` and `darts` by seat, one match like the other."""
    eng = r.tournament(tid).engine
    g = eng.groups[0]
    for sid, _k, _r, a, b in eng.schedule:
        if a not in g:
            continue
        r.start_next_match(tid, slot_id=sid)
        assert r._live
        seats = (g.index(a), g.index(b))
        w = a if seats in RING else b
        r._safe_append(tid, [{"type": "match_won", "match_id": r._live["match_id"], "set": 1,
                              "winner_entrant": w, "legs": [1, 0],
                              "totals": {e: [points[g.index(e)], darts[g.index(e)]] for e in (a, b)}}])
        r._live = r.ctx.st.game = None
    refolds(r, tid)
    return [g.index(x["entrant"]) for x in r.state(tid)["engine"]["tables"][0]]


def test_with_a_handicap_the_average_counts_against_the_own_start(tmp_path):
    """60 a visit on 501 is a leg in 8.4 visits, 30 a visit on 170 one in 5.7: the beginner did better."""
    r = runner(tmp_path)
    tid = r.create("evening", "groups_finals", 1, ranked=False, draw=True, handicap=True, start=501, entrants=[
        {"name": "Ann"}, {"name": "Bob"}, {"name": "Cat"}, {"name": "Dan", "start": 170, "out": "straight"},
        {"name": "Eve", "start": 301}, {"name": "Alex"}])["tournament_id"]
    names = [r.tournament(tid).entrants[e]["name"] for e in r.tournament(tid).engine.groups[0]]
    assert names == ["Ann", "Dan", "Eve"]
    # per visit: 60 of 501, 30 of 170, 45 of 301
    assert ring(r, tid, points=[400, 170, 270], darts=[20, 17, 18]) == [1, 2, 0]


def test_a_tournament_made_before_that_rule_keeps_its_order_and_its_finals(tmp_path):
    """Its finals may be played already: another order would seat somebody else in them."""
    r = runner(tmp_path)
    tid = r.create("evening", "groups_finals", 1, ranked=False, draw=True, handicap=True, start=501, entrants=[
        {"name": "Ann"}, {"name": "Bob"}, {"name": "Cat"}, {"name": "Dan", "start": 170, "out": "straight"},
        {"name": "Eve", "start": 301}, {"name": "Alex"}])["tournament_id"]
    path = r.dir / ("%s.jsonl" % tid)
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert events[0]["cfg"].pop("average_by_start") is True
    path.write_text("".join(json.dumps(e) + "\n" for e in events))
    old = runner(tmp_path)
    assert ring(old, tid, points=[400, 170, 270], darts=[20, 17, 18]) == [0, 2, 1]    # the plain average
    for sid, *_rest in old.tournament(tid).engine.schedule:
        if sid not in old.tournament(tid).engine.results:
            play(old, tid, sid)
    old.start_finals(tid, True, 1)
    before = old.state(tid)["engine"]
    play(old, tid, "p1-s0")
    refolds(old, tid)
    assert old.state(tid)["engine"]["tables"] == before["tables"]


def test_the_same_start_for_all_is_the_plain_average(tmp_path):
    r = runner(tmp_path)
    tid, _ = cup(r, 6, start=301, handicap=True)
    assert ring(r, tid, points=[100, 170, 130], darts=[9, 9, 9]) == [1, 2, 0]


# -- the overview ------------------------------------------------------------------------------------

def test_the_running_tournament_carries_its_plan(tmp_path):
    r = runner(tmp_path)
    tid, ids = cup(r, 8)
    before = r.state(tid)["plan"]
    assert before["matches"] == 20 and [s["title"] for s in before["sections"]][0] == "Group A"
    to_the_finals(r, tid)
    semi = [m for s in r.state(tid)["plan"]["sections"] for x in s["rounds"] for m in x["matches"]
            if m["id"] == "p1-s0"][0]
    assert semi["a"] in ids and semi["b"] in ids


def test_no_plan_before_the_draw_or_in_a_running_pool(tmp_path):
    r = runner(tmp_path)
    assert r.state(cup(r, 4, "open_pool")[0])["plan"] is None
    assert r.state(r.create("x", "single_elim", 1)["tournament_id"])["plan"] is None


def _body(fmt, n, **kw):
    return {"name": "evening", "format": fmt, "legs_to_win": 1, "ranked": False,
            "entrants": [{"name": x} for x in NAMES[:n]], **kw}


@pytest.mark.parametrize("fmt, n, matches", [
    ("groups_finals", 8, 20), ("single_elim", 6, 5), ("double_elim", 4, 6), ("round_robin", 5, 10),
    ("open_pool", 6, 9)])
def test_a_look_ahead_writes_nothing(tmp_path, fmt, n, matches):
    c = _app(tmp_path)
    r = c.post("/tournament/preview", json=_body(fmt, n))
    assert r.status_code == 200, r.text
    p = r.json()["plan"]
    assert p["matches"] == matches
    seated = {m[x] for s in p["sections"] for rd in s["rounds"] for m in rd["matches"] for x in "ab"
              if m.get(x) is not None}
    assert seated == {str(i) for i in range(n)}         # a player is their place in the list sent
    assert c.get("/tournaments").json() == []


def test_the_look_ahead_is_what_starts(tmp_path):
    c = _app(tmp_path)
    body = _body("groups_finals", 9, semis=False, final_legs_to_win=2)
    ahead = c.post("/tournament/preview", json=body).json()["plan"]
    tid = c.post("/tournament/new", json={**body, "draw": True}).json()["tournament_id"]
    s = c.get("/tournament/%s" % tid).json()
    place = {e: str(i) for i, e in enumerate(s["entrants"])}
    ids = json.dumps(s["plan"])
    for e, i in place.items():
        ids = ids.replace('"%s"' % e, '"%s"' % i)
    assert json.loads(ids) == ahead


@pytest.mark.parametrize("body, code, says", [
    (_body("groups_finals", 5), 409, "6 to 10 players"), (_body("single_elim", 1), 409, "at least 2"),
    (_body("groups_finals", 8, target_games=9), 422, ""), (_body("group_knockout", 8), 409, "not offered"),
    ({**_body("single_elim", 0), "entrants": [{"name": "Ann"}, {"name": "ann "}]}, 422, "already entered")])
def test_a_look_ahead_refuses_what_a_start_would_refuse(tmp_path, body, code, says):
    c = _app(tmp_path)
    for url in ("/tournament/preview", "/tournament/new"):
        r = c.post(url, json={**body, "draw": True})
        assert r.status_code == code and says in r.text, r.text
    assert c.get("/tournaments").json() == []


@pytest.mark.parametrize("fmt, n", [("groups_finals", 10), ("double_elim", 16), ("single_elim", 16),
                                    ("round_robin", 10)])
def test_the_plan_fits_the_smallest_reply(tmp_path, fmt, n):
    """A page that reaches the board from outside gets at most 15 KB per answer."""
    r = runner(tmp_path)
    tid = r.create("evening", fmt, 2, ranked=True, draw=True,
                   entrants=people(*["Annika-Roberta%02d" % i for i in range(n)]))["tournament_id"]
    ids, top = list(r.tournament(tid).entrants), 0
    while True:
        s = r.state(tid)
        top = max(top, len(json.dumps(s, separators=(",", ":"))))
        if fmt == "groups_finals" and asks_for_the_finals(r, tid):
            top = max(top, len(json.dumps(r.preview_finals(tid, True, 2, 3), separators=(",", ":"))))
            go(r, tid)
            continue
        if not s["next_match"]:
            break
        r.start_next_match(tid)
        decide(r, tid, min(r._live["entrants"], key=ids.index))
    assert top < 15 * 1024 - 100, top


def test_more_players_than_the_groups_take_are_refused(tmp_path):
    """Before the start nobody can be taken out again, so an eleventh player would block the tournament."""
    r, names = runner(tmp_path), ["Player %s" % c for c in "abcdefghijk"]
    with pytest.raises(ValueError, match="up to 10 players"):
        r.create("Friday", "groups_finals", 1, entrants=people(*names))
    tid = r.create("Friday", "groups_finals", 1, entrants=people(*names[:10]))["tournament_id"]
    with pytest.raises(ValueError, match="up to 10 players"):
        r.add_entrant(tid, "Zoe")
    assert len(r.state(tid)["entrants"]) == 10


def test_the_final_standings_count_every_match(tmp_path):
    """Three group matches and two for the place: a winner of five is not shown with three wins."""
    r = runner(tmp_path)
    tid = r.create("Friday", "groups_finals", 1, draw=True, entrants=people(
        "Ann", "Bob", "Cat", "Dan", "Eve", "Alex", "Sam", "Max"))["tournament_id"]
    best = r.tournament(tid).order
    while r.state(tid)["next_match"]:
        r.start_next_match(tid)
        decide(r, tid, min(r._live["entrants"], key=best.index))
        if asks_for_the_finals(r, tid):
            go(r, tid)
    rows = r.state(tid)["standings"]
    assert [x["wins"] + x["losses"] for x in rows] == [5] * 8
    assert (rows[0]["entrant"], rows[0]["wins"], rows[0]["note"]) == (best[0], 5, "winner")
    assert sum(x["wins"] for x in rows) == 20


def test_the_finals_over_the_boards_pages(tmp_path):
    c = _app(tmp_path)
    tid = _new(c)
    body = {"semis": False, "legs_to_win": 1, "final_legs_to_win": 2}
    for step in ("finals", "finals/preview"):
        assert c.post("/tournament/%s/%s" % (tid, step), json=body).status_code == 409
        assert c.post("/tournament/nope/" + step, json=body).status_code == 404
        assert c.post("/tournament/%s/%s" % (tid, step), json={"semis": True}).status_code == 422
    r = c.app.state.ctx.tournaments
    while (m := r.state(tid)["next_match"]):
        assert c.post("/tournament/%s/match/start" % tid, json={}).status_code == 200
        decide(r, tid, m["a"])
    seen = c.post("/tournament/%s/finals/preview" % tid, json=body)
    assert seen.status_code == 200 and seen.json()["left"] == 4
    assert c.post("/tournament/%s/finals" % tid, json=body).json() == {"ok": True}
    s = c.get("/tournament/%s" % tid).json()
    assert s["plan"] == seen.json()["plan"] and s["engine"]["finals"]["open"] is True
