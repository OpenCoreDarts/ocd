"""The plan: who plays whom, the same list for the overview before the start and for the running
tournament, whatever the format."""
import json
import random

import pytest

from trainer.tournament import plan as plans
from trainer.tournament.formats import OpenPool, Result, RoundRobin, make_format

P = ["p%02d" % i for i in range(1, 17)]


def plan(eng, **kw):
    p = plans.plan(eng, **kw)
    assert p is not None
    return p


def made(fmt, n, legs=1, final=None, **kw):
    return make_format(fmt, P[:n], legs, final, **kw)


def rows(p):
    return [m for sec in p["sections"] for r in sec["rounds"] for m in r["matches"]]


def by_id(p):
    return {m["id"]: m for m in rows(p) if "n" in m}


def next_one(f):
    if finals_due(f):
        f.start_finals(f.semis, f.legs_to_win, f.final_legs_to_win)
    return f.next_match()


def finals_due(f):
    return f.name == "groups_finals" and f.groups_done() and not f.finals_open


SIZES = ([("single_elim", n) for n in range(2, 17)] + [("double_elim", n) for n in range(2, 17)]
         + [("round_robin", n) for n in range(2, 11)] + [("groups_finals", n) for n in range(6, 11)])


@pytest.mark.parametrize("fmt, n", SIZES)
@pytest.mark.parametrize("seed", [1, 2])
def test_the_overview_is_what_gets_played(fmt, n, seed):
    """Every match of the overview is played and no other one, and "Winner of 3" is the winner of
    match 3."""
    rng, f = random.Random(seed), made(fmt, n)
    before = plan(f)
    seen, won, lost, games = set(), {}, {}, dict.fromkeys(P[:n], 0)
    first = by_id(before)
    assert sorted(m["n"] for m in first.values()) == list(range(1, before["matches"] + 1))
    while (s := next_one(f)) is not None:
        if s.slot_id.startswith("rr-tb"):
            break                                       # a deciding leg is not in the plan
        m = first[s.slot_id]
        for seat, who in (("a", s.a), ("b", s.b)):
            if m[seat] is not None:
                assert m[seat] == who
            elif m[seat + "_from"].startswith(("Winner", "Loser")):
                word, _of, k = m[seat + "_from"].split()
                assert {"Winner": won, "Loser": lost}[word][int(k)] == who
        winner = rng.choice([s.a, s.b])
        won[m["n"]], lost[m["n"]] = winner, s.b if winner == s.a else s.a
        for e in (s.a, s.b):
            games[e] += 1
        f.record_result(Result(s.slot_id, winner, (1, 0)))
        seen.add(s.slot_id)
    assert seen == set(first)
    lo, hi = before["games"]
    assert lo <= min(games.values()) and max(games.values()) <= hi


@pytest.mark.parametrize("fmt, n, matches, games", [
    ("single_elim", 8, 7, [1, 3]), ("single_elim", 5, 4, [1, 3]), ("double_elim", 8, 14, [2, 6]),
    ("round_robin", 5, 10, [4, 4]), ("groups_finals", 8, 20, [5, 5]), ("groups_finals", 7, 16, [4, 5])])
def test_how_many(fmt, n, matches, games):
    p = plan(made(fmt, n))
    assert (p["matches"], p["games"]) == (matches, games)


def test_a_knockout_by_rounds():
    p = plan(made("single_elim", 8, legs=2, final=3))
    assert [s["title"] for s in p["sections"]] == ["Knockout"]
    assert [(r["title"], len(r["matches"])) for r in p["sections"][0]["rounds"]] == [
        ("Quarter-finals", 4), ("Semi-finals", 2), ("Final", 1)]
    assert p["sections"][0]["rounds"][2]["matches"] == [
        {"id": "se-r3-m0", "n": 7, "a": None, "b": None, "a_from": "Winner of 5", "b_from": "Winner of 6",
         "legs": 3}]
    assert [r["title"] for r in plan(made("single_elim", 16))["sections"][0]["rounds"]][0] == "Round 1"


def test_who_skips_the_first_round():
    p = plan(made("single_elim", 6))
    first = p["sections"][0]["rounds"][0]["matches"]
    assert [(m["a"], m.get("note")) for m in first] == [("p01", "bye"), ("p04", None), ("p02", "bye"), ("p03", None)]
    assert all("b" not in m and "n" not in m for m in first if m.get("note"))


def test_a_result_fills_the_next_seat():
    f = made("single_elim", 4)
    s = f.next_match()
    f.record_result(Result(s.slot_id, s.b, (1, 0)))
    final = by_id(plan(f))["se-r2-m0"]
    assert (final["a"], final["b"], final["b_from"]) == (s.b, None, "Winner of 2")
    assert "a_from" not in final


def test_double_elimination_has_two_brackets_and_a_final():
    p = plan(made("double_elim", 6))
    assert [s["title"] for s in p["sections"]] == ["Winners", "Losers", "Final"]
    assert [s["kind"] for s in p["sections"]] == ["bracket", "rounds", "bracket"]
    assert not [m for m in rows(p) if m.get("a") is None and "a_from" not in m]


def test_a_round_robin_by_rounds():
    p = plan(made("round_robin", 5))
    sec, = p["sections"]
    assert sec["players"] == P[:5] and [r["title"] for r in sec["rounds"]] == ["Round %d" % i for i in range(1, 6)]
    for r in sec["rounds"]:
        who = [m[x] for m in r["matches"] for x in "ab"]
        assert len(who) == len(set(who)) == 4


def test_a_deciding_leg_shows_up_once_it_is_needed():
    f = RoundRobin(P[:3], 1)
    for sid, w in (("rr-m0", 0), ("rr-m1", 1), ("rr-m2", 0)):
        a, b = f.schedule[int(sid[-1])]
        f.record_result(Result(sid, (a, b)[w], (1, 0)))
    f.next_match()
    if f.tb_slots:
        assert [r["title"] for r in plan(f)["sections"][0]["rounds"]][-1] == "Deciding leg"


def test_groups_and_finals_with_eight():
    p = plan(made("groups_finals", 8, legs=1, final=2))
    a, b, top, low = p["sections"]
    assert (a["title"], a["players"]) == ("Group A", ["p01", "p04", "p05", "p08"])
    assert b["title"] == "Group B" and len(rows({"sections": [a]})) == 6
    assert (top["title"], low["title"]) == ("Places 1–4", "Places 5–8")
    semis, last = top["rounds"]
    assert semis["title"] == "Semi-finals"
    assert [(m["a_from"], m["b_from"]) for m in semis["matches"]] == [("1st A", "2nd B"), ("1st B", "2nd A")]
    x, y = [m["n"] for m in semis["matches"]]
    assert [(m["label"], m["a_from"], m["b_from"], m.get("legs")) for m in last["matches"]] == [
        ("Final", "Winner of %d" % x, "Winner of %d" % y, 2), ("Place 3", "Loser of %d" % x, "Loser of %d" % y, None)]
    assert [m["label"] for m in low["rounds"][1]["matches"]] == ["Place 5", "Place 7"]


@pytest.mark.parametrize("n, semis, titles", [
    (6, True, ["Places 1–4", "Place 5"]), (7, True, ["Places 1–4", "Places 5–7"]),
    (9, True, ["Places 1–4", "Places 5–8", "Place 9"]), (10, True, ["Places 1–4", "Places 5–8", "Place 9"]),
    (8, False, ["Places"]), (9, False, ["Places"]), (7, False, ["Places"])])
def test_every_place_has_its_match(n, semis, titles):
    p = plan(made("groups_finals", n, semis=semis))
    assert [s["title"] for s in p["sections"]][2:] == titles
    after = [m for s in p["sections"][2:] for r in s["rounds"] for m in r["matches"]]
    alone = [m for m in after if "n" not in m]
    if n % 2 and not (n == 7 and semis):
        assert [(m["a"], m["a_from"], m["note"]) for m in alone] == [(None, "%dth A" % ((n + 1) // 2), "no match")]
        assert alone[0]["label"] == "Place %d" % n
    else:
        assert alone == []


def test_the_places_fill_in_after_the_groups():
    f = made("groups_finals", 9)
    while (s := f.next_match()) and s.slot_id.startswith("g"):
        f.record_result(Result(s.slot_id, s.a, (1, 0)))
    p = plan(f)
    semi = by_id(p)["p1-s0"]
    t = f.group_tables()
    assert (semi["a"], semi["b"]) == (t[0][0]["entrant"], t[1][1]["entrant"])
    assert p["sections"][-1]["rounds"][0]["matches"][0]["a"] == t[0][4]["entrant"]


def test_finals_of_another_length_say_so():
    f = made("groups_finals", 8, legs=2)
    while (s := f.next_match()):
        f.record_result(Result(s.slot_id, s.a, (2, 0)))
    f.start_finals(True, 1, 3)
    legs = {m["id"]: m.get("legs") for m in rows(plan(f))}
    assert legs["g0-m0"] is None and legs["p1-s0"] == 1 and legs["p3-m"] == 1 and legs["p1-m"] == 3


def test_a_pool_shows_the_pairs_it_will_suggest():
    f = OpenPool(P[:8], 1)
    p = plan(f, target_games=3)
    assert p["matches"] == 12 and p["games"] == [3, 3]
    assert p["sections"][0]["title"] == "First matches"
    assert p["sections"][0]["players"] == P[:8]
    assert f.results == {}                              # looked ahead on a copy
    assert plan(OpenPool(P[:5], 1))["games"] == [3, 4]


def test_a_running_pool_has_no_plan_but_its_playoffs_do():
    f = OpenPool(P[:5], 1)
    for _ in range(10):
        s = f.next_match()
        f.record_result(Result(s.slot_id, s.a, (1, 0)))
    f.start_playoffs(4, 1, 2, bronze=True)
    p = plan(f)
    assert [m["id"] for m in rows(p)] == ["po-se-r1-m0", "po-se-r1-m1", "po-se-r2-m0", "po-bronze"]
    third = by_id(p)["po-bronze"]
    assert (third["label"], third["a_from"], third["b_from"]) == ("Place 3", "Loser of 1", "Loser of 2")
    assert by_id(p)["po-se-r2-m0"]["n"] == 4            # the final is played last
    for sid in ("po-se-r1-m0", "po-se-r1-m1"):
        s = next(x for x in f.playable_slots() if x.slot_id == sid)
        f.record_result(Result(sid, s.a, (1, 0)))
    third = by_id(plan(f))["po-bronze"]
    assert None not in (third["a"], third["b"])


def test_a_final_alone_and_a_crowned_leader():
    for size, matches in ((2, 1), (0, None)):
        f = OpenPool(P[:3], 1)
        f.record_result(Result("pool-0-1", P[0], (1, 0)))
        f.start_playoffs(size, 1)
        assert (plans.plan(f) or {}).get("matches") == matches


def test_it_is_plain_data():
    for fmt, n in SIZES:
        json.dumps(plan(made(fmt, n)))
