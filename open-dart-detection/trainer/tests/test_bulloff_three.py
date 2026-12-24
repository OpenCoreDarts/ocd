"""Three players on one board: the bull-off decides leg 1's starter for all three, and a random
deciding leg can fall to any of them."""
import random
from types import SimpleNamespace

from trainer.tests.test_bulloff_handover import _cl

BULL, OUTER, WIDE = {"x": 2.0, "y": 1.0}, {"x": 0.0, "y": 10.0}, {"x": 60.0, "y": 20.0}


def test_the_bulloff_winner_starts_leg_one(tmp_path):
    cl = _cl(tmp_path)
    r = cl.post("/game/new", json={"mode": "match501", "player": "ann", "config": {
        "players": ["ann", "bob", "cat"], "legs": 2, "ranked": False, "starter_mode": "bulloff_official"}})
    assert r.status_code == 200 and r.json()["state"]["game"] == "bulloff"
    for _ in range(3):
        who = cl.get("/status").json()["state"]["current_player"]
        cl.post("/throw", json={"confirmed_mm": BULL if who == "cat" else (OUTER if who == "bob" else WIDE)})
    v = cl.get("/status").json()
    assert v["state"]["game"] == "match501" and v["state"]["current_player"] == "cat"
    assert cl.app.state.test_hooks["st"].game.leg_starter == 2


def test_a_random_deciding_leg_can_fall_to_the_third_player():
    from trainer.pipeline.bulloff import handle_decider

    class G:
        leg_starter = 0
        cur = 0
        players = ["a", "b", "c"]
        legs = [1, 1, 1]

    seen = set()
    random.seed(7)
    for _ in range(40):
        st = SimpleNamespace(config={"starter_mode": "random"}, game=G(), mode="match501")
        handle_decider(SimpleNamespace(st=st, ctx=SimpleNamespace(
            events=None, roster=None, tournaments=None, elog=lambda *a, **k: None)))
        seen.add(st.game.leg_starter)
    assert seen == {0, 1, 2}


def test_unranked_match501_for_three_players_starts(tmp_path):
    cl = _cl(tmp_path)
    r = cl.post("/game/new", json={"mode": "match501", "player": "ann", "config": {
        "players": ["ann", "bob", "cat"], "legs": 2, "ranked": False, "starter_mode": "off"}})
    assert r.status_code == 200, r.text
    g = cl.app.state.test_hooks["st"].game
    assert g.legged and list(g.players) == ["ann", "bob", "cat"] and g.leg_starter == 0


def test_ranked_for_three_is_still_refused(tmp_path):
    cl = _cl(tmp_path)
    r = cl.post("/game/new", json={"mode": "match501", "player": "ann", "config": {
        "players": ["ann", "bob", "cat"], "legs": 2, "ranked": True, "starter_mode": "random"}})
    assert r.status_code == 400 and r.json()["detail"] == "ranked is exactly 2 players"
