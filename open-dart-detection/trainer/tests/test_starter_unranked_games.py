"""Who throws first in an unranked game of one leg ("Random unranked match does
not have bull-off option? It should have it.").

Before this only match501 resolved `starter_mode`: a plain x01 (one game, or handicap), cricket and
every other multi-player game always opened on seat 0. The setup screen now offers Player 1 /
Random / both bull-offs for every mode `games.registry.honours_start_seat` names, so each must
honour every value it offers. `test_the_setup_screen_and_the_board_agree_on_which_modes`
pins the UI's list of exclusions to the server's.

Seat 0 winning proves nothing (it is the old default), so every winner/pick here is seat 1 or 2.
"""
import re
from pathlib import Path

import pytest

from trainer.games.registry import SHARED_STATE_PARTY_MODES, honours_start_seat, modes
from trainer.tests.test_bulloff_handover import _cl

BULL, OUTER, WIDE = {"x": 2.0, "y": 1.0}, {"x": 0.0, "y": 10.0}, {"x": 60.0, "y": 20.0}
PLAYERS = ["ann", "bob", "cat"]

# mode, the config a setup screen sends (minus players and starter_mode)
COVERED = [
    pytest.param("x01", {"start": 501, "catch_up": False}, id="x01-one-game"),
    pytest.param("x01", {"start": [501, 301, 170], "double_out": [True, False, True], "catch_up": False},
                 id="x01-handicap"),
    pytest.param("cricket", {"variant": "score"}, id="cricket"),
] + [pytest.param(m, {}, id=m) for m in modes()
     if honours_start_seat(m) and m not in ("x01", "cricket")]


def _new(cl, mode, cfg, starter=None, players=PLAYERS):
    body = {**cfg, "players": list(players)}
    if starter is not None:
        body["starter_mode"] = starter
    r = cl.post("/game/new", json={"mode": mode, "player": players[0], "config": body})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("mode,cfg", COVERED)
@pytest.mark.parametrize("starter", ["bulloff_official", "bulloff_nearest"])
def test_a_bulloff_opens_first_and_its_winner_throws_first(tmp_path, mode, cfg, starter):
    cl = _cl(tmp_path)
    assert _new(cl, mode, cfg, starter)["state"]["game"] == "bulloff"
    for _ in range(3):
        who = cl.get("/status").json()["state"]["current_player"]
        cl.post("/throw", json={"confirmed_mm": BULL if who == "cat" else (OUTER if who == "bob" else WIDE)})
    v = cl.get("/status").json()["state"]
    st = cl.app.state.test_hooks["st"]
    assert st.mode == mode and st.pending_match is None
    assert v["current_player"] == "cat"
    assert list(st.game.players) == PLAYERS          # seats are not reordered, only the start moves
    assert st.config["leg_starter"] == 2
    if mode == "x01" and isinstance(cfg["start"], list):
        assert [g.score for g in st.game.games] == [501, 301, 170]   # each seat keeps its handicap


@pytest.mark.parametrize("mode,cfg", COVERED)
def test_random_can_hand_the_first_visit_to_any_seat(tmp_path, mode, cfg):
    cl = _cl(tmp_path)
    seen = set()
    for _ in range(40):
        s = _new(cl, mode, cfg, "random")["state"]
        assert s["game"] == mode                      # a coin flip opens no bull-off
        seen.add(s["current_player"])
        if seen == set(PLAYERS):
            break
    assert seen == set(PLAYERS)


@pytest.mark.parametrize("mode,cfg", COVERED)
@pytest.mark.parametrize("starter", [None, "off"])
def test_player_one_or_no_choice_starts_as_today(tmp_path, mode, cfg, starter):
    cl = _cl(tmp_path)
    s = _new(cl, mode, cfg, starter)["state"]
    assert s["game"] == mode and s["current_player"] == "ann"
    assert "leg_starter" not in cl.app.state.test_hooks["st"].config


def test_a_rematch_decides_again_instead_of_keeping_the_last_starter(tmp_path):
    """The stored config carries the resolved seat; sending it back must not pin it."""
    cl = _cl(tmp_path)
    _new(cl, "x01", {"start": 501, "catch_up": False}, "bulloff_official")
    for _ in range(3):
        who = cl.get("/status").json()["state"]["current_player"]
        cl.post("/throw", json={"confirmed_mm": BULL if who == "cat" else (OUTER if who == "bob" else WIDE)})
    again = dict(cl.app.state.test_hooks["st"].config)
    assert again["leg_starter"] == 2
    r = cl.post("/game/new", json={"mode": "x01", "player": "ann", "config": again})
    assert r.status_code == 200 and r.json()["state"]["game"] == "bulloff"


def test_resuming_keeps_the_seat_that_started(tmp_path):
    """A resumed game is rebuilt from its stored config: the start seat lives there."""
    cl = _cl(tmp_path)
    pipe = cl.app.state.test_hooks["pipe"]
    g = pipe.build_game("cricket", {"players": PLAYERS, "variant": "score", "leg_starter": 1})
    assert g.current_player == "bob"
    g = pipe.build_game("x01", {"players": PLAYERS, "start": 501, "leg_starter": 2})
    assert g.current_player == "cat"


def test_a_resumed_game_rebuilds_with_the_seat_that_started():
    """game_resume rebuilds outside the pipeline (a 's own wrapping): same seat there."""
    from trainer.game_resume import _rebuild_game
    assert _rebuild_game("x01", {"players": PLAYERS, "start": 501, "leg_starter": 2}).current_player == "cat"
    assert _rebuild_game("cricket", {"players": PLAYERS, "variant": "score", "leg_starter": 1}).current_player == "bob"
    assert _rebuild_game("x01", {"players": PLAYERS, "start": 501}).current_player == "ann"


def test_the_setup_screen_and_the_board_agree_on_which_modes():
    """Every tile mode honours a start seat except the ones with their own turn code and the
    ranked/legged match (which has its own row); the UI excludes exactly those."""
    assert {m for m in modes() if not honours_start_seat(m)} == SHARED_STATE_PARTY_MODES | {"match501"}
    ts = (Path(__file__).resolve().parents[1] / "ui/src/lib/setup_schema.ts").read_text()
    own = re.search(r"OWN_TURN_ORDER\s*=\s*\[([^\]]*)\]", ts)
    assert own, "setup_schema.ts names the modes with their own turn order"
    assert set(re.findall(r"'([a-z_0-9]+)'", own.group(1))) == set(SHARED_STATE_PARTY_MODES)


def test_a_bulloff_started_cricket_keeps_its_dealt_numbers_for_a_resume(tmp_path):
    """The handover builds the game, not _open_match: the random board must still be pinned on
    the config a resume reads."""
    from trainer.game_resume import _rebuild_game
    cl = _cl(tmp_path)
    _new(cl, "cricket", {"variant": "score", "targets_mode": "random"}, "bulloff_official")
    for _ in range(3):
        who = cl.get("/status").json()["state"]["current_player"]
        cl.post("/throw", json={"confirmed_mm": BULL if who == "cat" else (OUTER if who == "bob" else WIDE)})
    st = cl.app.state.test_hooks["st"]
    assert st.mode == "cricket" and st.game.current_player == "cat"
    assert st.config["targets"] == list(st.game.targets)
    again = _rebuild_game("cricket", st.config)
    assert list(again.targets) == list(st.game.targets) and again.current_player == "cat"


def test_a_bulloff_started_501_plays_to_its_checkout(tmp_path):
    """bob wins the bull, throws first, checks out from 170 (T20 T20 Bull) and wins."""
    cl = _cl(tmp_path)
    _new(cl, "x01", {"start": 170, "catch_up": False}, "bulloff_official", players=["ann", "bob"])
    for _ in range(2):
        who = cl.get("/status").json()["state"]["current_player"]
        cl.post("/throw", json={"confirmed_mm": BULL if who == "bob" else WIDE})
    st = cl.app.state.test_hooks["st"]
    assert st.mode == "x01" and st.game.current_player == "bob"
    for mm in ({"x": 0, "y": 103}, {"x": 0, "y": 103}, BULL):     # T20 T20 Bull
        cl.post("/throw", json={"confirmed_mm": mm})
    v = cl.get("/status").json()["state"]
    assert v["is_over"] and v["winner"] == "bob"
