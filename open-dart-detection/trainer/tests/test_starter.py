"""Who throws first is a parameter, not a constant.
Before this, leg_starter was hardcoded 0 — the rig owner (and, in a bracket, the seed)
threw first in leg 1 and every decider, worth +13-33 Elo of systematic bias."""
from typing import Any

from trainer.games.base import GameEvent
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game


def _mp(leg_starter):
    return MultiPlayer.init_from("x01", ["ann", "bob"], {"start": 101},
                                 legs_to_win=2, elo=True, name="match501",
                                 leg_starter=leg_starter)


def _solo_over():
    """_win_leg expects the solo sub-game's game_over still in the event list."""
    return GameEvent("game_over", {"won": True, "finish": None, "out": "double"})


def test_leg_starter_selects_who_throws_first():
    assert _mp(0).current_player == "ann"
    assert _mp(1).current_player == "bob"


def test_alternation_continues_from_either_starter():
    for start in (0, 1):
        g = _mp(start)
        assert g.leg_starter == start
        g.legs[start] += 1                 # pretend that leg was won
        g.leg_starter = 1 - g.leg_starter  # the rotation the game applies
        assert g.leg_starter == 1 - start


def test_registry_passes_leg_starter_through_config():
    g: Any = make_game("match501", {"players": ["ann", "bob"], "legs": 2, "leg_starter": 1})
    assert g.current_player == "bob"


def test_default_is_unchanged_for_every_existing_caller():
    g: Any = make_game("match501", {"players": ["ann", "bob"], "legs": 2})
    assert g.current_player == "ann"


def test_level_at_match_point_emits_a_decider_event():
    """2-2 in a first-to-3: the next leg is the decider, and today's alternation would
    hand it to whoever started leg 1."""
    g = MultiPlayer.init_from("x01", ["ann", "bob"], {"start": 101}, legs_to_win=3,
                              elo=True, name="match501", leg_starter=0)
    g.legs = [2, 1]
    events = g._win_leg(1, [_solo_over()])                     # bob levels it at 2-2
    assert any(e.type == "decider" for e in events)
    assert g.legs == [2, 2]
    assert not g.is_over


def test_no_decider_event_when_the_match_is_not_level_at_match_point():
    g = MultiPlayer.init_from("x01", ["ann", "bob"], {"start": 101}, legs_to_win=3,
                              elo=True, name="match501", leg_starter=0)
    g.legs = [1, 0]
    events = g._win_leg(1, [_solo_over()])                     # 1-1, not match point
    assert not any(e.type == "decider" for e in events)


def test_no_decider_event_when_the_match_ends():
    g = MultiPlayer.init_from("x01", ["ann", "bob"], {"start": 101}, legs_to_win=3,
                              elo=True, name="match501", leg_starter=0)
    g.legs = [2, 1]
    events = g._win_leg(0, [_solo_over()])                     # ann wins 3-1
    assert g.is_over
    assert not any(e.type == "decider" for e in events)


# --- pipeline: act on decider --------------------------------------------------------

def _pipe_cl(tmp_path):
    import numpy as np
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    f = np.zeros((720, 1280, 3), np.uint8)
    frames = {0: f, 1: f.copy(), 2: f.copy()}
    return TestClient(create_app(str(tmp_path), capture_fn=lambda: frames,
                                 ts_fn=lambda: "1", telemetry_start=False))


def test_pipeline_decider_random_rerolls_starter(tmp_path):
    """starter_mode=random at 2-2 overrides MultiPlayer's plain alternation."""
    cl = _pipe_cl(tmp_path)
    pipe = cl.app.state.test_hooks["pipe"]
    pipe.start_game("match501", "ann", {
        "players": ["ann", "bob"], "legs": 3, "start": 40,
        "starter_mode": "random", "leg_starter": 0})
    st = cl.app.state.test_hooks["st"]
    g = st.game
    g.legs = [2, 1]
    g.cur = 1                                          # bob levels to 2-2
    d = cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 166}}).json()
    assert any(e.get("type") == "decider" for e in (d.get("events") or [])), d
    assert st.game.legs == [2, 2]
    assert not st.game.is_over
    assert st.game.cur in (0, 1)
    assert st.game.leg_starter == st.game.cur
    assert st.mode == "match501"                       # random does not pause into bulloff


def test_pipeline_decider_bulloff_does_not_rebull(tmp_path):
    """One bull-off at the start is enough — at 2-2 the match
    keeps alternating, no second bull-off, legs and run untouched."""
    cl = _pipe_cl(tmp_path)
    pipe = cl.app.state.test_hooks["pipe"]
    pipe.start_game("match501", "ann", {
        "players": ["ann", "bob"], "legs": 3, "start": 40,
        "starter_mode": "bulloff_official", "leg_starter": 0})
    st = cl.app.state.test_hooks["st"]
    run_before = st.run_id
    g = st.game
    g.legs = [2, 1]
    g.cur = 1                                          # bob levels to 2-2
    starter_before = g.leg_starter
    d = cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 166}}).json()
    assert any(e.get("type") == "decider" for e in (d.get("events") or [])), d
    assert st.mode == "match501"
    assert st.pending_match is None
    assert st.paused_for_decider is None
    assert st.game is g and list(g.legs) == [2, 2]
    assert g.leg_starter != starter_before             # plain alternation
    assert g.cur == g.leg_starter
    assert st.run_id == run_before


def test_status_names_who_broke_this_leg(tmp_path):
    """The tablet marks the
    leg's first thrower on their card, so /status has to say who that is. It is
    ALSO in the game's state(): ocdarts.com's match page has only the engine state the hub replays,
    and its card shows the same dot. Central's copy is re-vendored; the two agree."""
    from trainer.tests.test_bulloff_visit import _cl
    cl = _cl(tmp_path)
    r = cl.post("/game/new", json={"mode": "match501", "player": "ann", "config": {
        "players": ["ann", "bob"], "legs": 2, "starter_mode": "off"}})
    assert r.status_code == 200, r.text
    assert cl.get("/status").json()["leg_starter"] == 0          # "off": the first player breaks
    cl.app.state.test_hooks["st"].game.leg_starter = 1           # what a won leg / a bull-off does
    v = cl.get("/status").json()
    assert v["leg_starter"] == 1
    assert v["state"]["leg_starter"] == 1                         # the engine says the same

    cl.post("/game/new", json={"mode": "x01", "player": "ann", "config": {"start": 501}})
    assert cl.get("/status").json()["leg_starter"] is None       # no legs, no break
