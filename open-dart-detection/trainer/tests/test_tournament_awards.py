"""The awards at the end of a tournament: highest checkout, biggest visit, biggest surprise."""
import json

from trainer.tests.test_tournament_doubles_match import get, new, start, visit
from trainer.tests.test_tournament_recovery import _app, _mm, _throw

NAMES = ("Ann", "Bob", "Cat", "Dan")
MISSES = ("MISS", "MISS", "MISS")


def cup(c, *names, fmt="round_robin", **kw):
    r = c.post("/tournament/new", json={
        "name": "Friday", "format": fmt, "legs_to_win": 1, "ranked": False, "starter_mode": "off", "start": 170,
        "draw": fmt != "open_pool", "entrants": [{"name": n} for n in names], **kw})
    assert r.status_code == 200, r.text
    return r.json()["tournament_id"]


def play(c, tid, winner, loser, *darts, before=(), other=MISSES):
    """One match: the winner throws the visits `before`, then `darts`, which end it."""
    t = get(c, tid)
    name = {i: e["name"] for i, e in t["entrants"].items()}
    slot = next(s for s in t["playable_slots"] if {name[s["a"]], name[s["b"]]} == {winner, loser})
    assert c.post("/tournament/%s/match/start" % tid, json={"slot_id": slot["slot_id"]}).status_code == 200
    if name[slot["a"]] == loser:
        visit(c, *other)
    for v in before:
        visit(c, *v)
        visit(c, *other)
    for d in darts:
        _throw(c, d)
    c.post("/visit/new")


def said(c, tid):
    """The awards with names: {kind: (value, names, beaten)}."""
    t = get(c, tid)
    name = {i: e["name"] for i, e in t["entrants"].items()}
    return {a["kind"]: (a["value"], sorted(name[e] for e in a["entrants"]), name.get(a.get("beaten")))
            for a in t["awards"]}


# from 170: each of these visits of a winner follows the one that leaves it
BIG, TO_BIG = ("T20", "T20", "D20"), ("S10", "MISS", "MISS")             # 160
SMALL, TO_SMALL = ("S10", "D10", "D20"), ("T20", "S20", "S20")          # 70


def evening(c):
    """Ann, Bob, Cat and Dan end in this order, but Dan beat Ann."""
    tid = cup(c, *NAMES)
    play(c, tid, "Ann", "Bob", *SMALL, before=[TO_SMALL])
    play(c, tid, "Ann", "Cat", *SMALL, before=[TO_SMALL], other=("T20", "T19", "MISS"))
    play(c, tid, "Dan", "Ann", *BIG, before=[TO_BIG])
    play(c, tid, "Bob", "Cat", *SMALL, before=[TO_SMALL])
    play(c, tid, "Bob", "Dan", *SMALL, before=[TO_SMALL])
    play(c, tid, "Cat", "Dan", *SMALL, before=[TO_SMALL])
    return tid


def test_the_three_awards(tmp_path):
    c = _app(tmp_path)
    tid = evening(c)
    t = get(c, tid)
    places = [t["entrants"][r["entrant"]]["name"] for r in t["standings"]]
    out = said(c, tid)
    assert out["checkout"] == (160, ["Dan"], None)
    assert out["visit"] == (160, ["Dan"], None)
    gap = places.index("Dan") - places.index("Ann")
    assert gap >= 2 and out["surprise"] == (gap, ["Dan"], "Ann")
    assert [a["kind"] for a in t["awards"]] == ["checkout", "visit", "surprise"]


def test_nothing_before_the_end_and_nothing_for_a_deleted_one(tmp_path):
    c = _app(tmp_path)
    tid = cup(c, *NAMES)
    play(c, tid, "Ann", "Bob", *BIG, before=[TO_BIG])
    assert "awards" not in get(c, tid)
    assert c.post("/tournament/%s/cancel" % tid).status_code == 200
    assert get(c, tid)["awards"] == []


def test_a_bust_is_no_visit_and_the_same_number_is_shared(tmp_path):
    c = _app(tmp_path)
    tid = cup(c, "Ann", "Bob", "Cat")
    play(c, tid, "Ann", "Bob", *SMALL, before=[TO_SMALL])
    play(c, tid, "Ann", "Cat", *SMALL, before=[TO_SMALL], other=("T20", "T20", "T20"))     # 180 from 170
    play(c, tid, "Bob", "Cat", *SMALL, before=[TO_SMALL])
    out = said(c, tid)
    assert out["checkout"] == (70, ["Ann", "Bob"], None)
    assert out["visit"] == (100, ["Ann", "Bob"], None)


def test_a_match_voided_and_played_again_counts_once(tmp_path):
    c = _app(tmp_path)
    tid = cup(c, "Ann", "Bob", "Cat", fmt="open_pool")
    play(c, tid, "Ann", "Bob", *BIG, before=[TO_BIG])
    slot = next(iter(get(c, tid)["engine"]["results"]))
    r = c.post("/tournament/%s/match/void" % tid, json={"match_id": "%s/%s" % (tid, slot)})
    assert r.status_code == 200, r.text
    for w, l in (("Bob", "Ann"), ("Bob", "Cat"), ("Cat", "Ann")):
        play(c, tid, w, l, *SMALL, before=[TO_SMALL])
    assert c.post("/tournament/%s/playoffs" % tid, json={"size": 0, "legs_to_win": 1}).status_code == 200
    out = said(c, tid)
    assert out["checkout"] == (70, ["Bob", "Cat"], None) and out["visit"][0] == 100


def test_a_corrected_dart_counts_as_corrected(tmp_path):
    c = _app(tmp_path)
    tid = cup(c, "Ann", "Bob", fmt="single_elim")
    start(c, tid, slot_id=get(c, tid)["playable_slots"][0]["slot_id"])
    for d in ("T20", "T20", "S5"):
        _throw(c, d)
    assert c.post("/correct", json={"contact_mm": _mm("S1")}).status_code == 200
    c.post("/visit/new")
    visit(c, *MISSES)
    for d in ("S9", "D20"):
        _throw(c, d)
    out = said(c, tid)
    assert out == {"checkout": (49, ["Ann"], None), "visit": (121, ["Ann"], None)}    # a bracket has no surprise


def test_in_doubles_the_thrower_is_named_and_nobody_is_a_surprise(tmp_path):
    c = _app(tmp_path)
    tid = new(c, "Ann", "Bob", "Cat", "Dan", start=170)
    start(c, tid)
    visit(c, *TO_BIG)
    visit(c, *MISSES)
    visit(c, *BIG)
    assert c.post("/tournament/%s/playoffs" % tid, json={"size": 0, "legs_to_win": 1}).status_code == 200
    out = said(c, tid)
    assert set(out) == {"checkout", "visit"} and out["checkout"][0] == 160 and len(out["checkout"][1]) == 1


def test_a_record_that_does_not_replay_names_nobody(tmp_path):
    c = _app(tmp_path)
    tid = evening(c)
    path = next((tmp_path).rglob("%s.jsonl" % tid))
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    first = next(r for r in rows if r["type"] == "throw_committed")
    first["after"]["remaining"] = [1, 1]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    out = said(_app(tmp_path), tid)
    assert set(out) == {"surprise"}, "the results stand; who threw the most is unknown"


def test_it_is_worked_out_once(tmp_path, monkeypatch):
    import trainer.tournament.runner as runner
    c = _app(tmp_path)
    tid = evening(c)
    n = []
    real = runner.find_awards
    monkeypatch.setattr(runner, "find_awards", lambda *a: n.append(1) or real(*a))
    first = get(c, tid)["awards"]
    assert get(c, tid)["awards"] == first and len(n) == 1
