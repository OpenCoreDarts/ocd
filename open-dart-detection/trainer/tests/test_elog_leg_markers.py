"""Leg boundaries must be locatable in the decision log.

`leg_complete` existed only as a UI GameEvent, so 3 of 5 leg boundaries in a
field session were invisible to the elog and the "worst
misses right after new leg" hypothesis could not be sliced. The commit path now
writes `leg_complete` + `leg_start` records at the point committed game events
pass through (pipeline.score.commit) — the games layer's event contract is
untouched.
"""
import json
import math

import numpy as np
from fastapi.testclient import TestClient

from calibration.board_geometry import score_parts


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _mm(score):
    for r in (10, 60, 103, 130, 166):
        for deg in range(0, 360, 3):
            x, y = r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg))
            if score_parts(x, y)[0] == score:
                return {"x": x, "y": y}
    raise AssertionError("no point scores %s" % score)


def _recs(tmp_path):
    p = list(tmp_path.glob("events-*.jsonl"))
    assert p, "no event log written"
    return [json.loads(l) for l in p[0].read_text().splitlines()]


def _win_leg(cl):
    """One 170-checkout visit (T20 T20 BULL) by whoever is at the oche, then pull."""
    cl.post("/throw", json={"confirmed_mm": _mm("T20")})
    cl.post("/throw", json={"confirmed_mm": _mm("T20")})
    cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})    # BULL: the big fish
    cl.post("/visit/new")


def test_leg_markers_are_logged_with_winner_legs_and_starter(tmp_path, mk_app):
    cl = TestClient(mk_app(_frames))
    cl.post("/game/new", json={"mode": "match501", "player": "Ann",
                               "config": {"players": ["Ann", "Bob"],
                                          "legs_to_win": 2, "start": 170}})
    _win_leg(cl)          # Ann takes leg 1
    _win_leg(cl)          # Bob starts leg 2 (alternation) and takes it -> 1-1 decider
    _win_leg(cl)          # Ann starts leg 3 (starter_mode off: alternation) and wins 2-1

    recs = _recs(tmp_path)
    lc = [r for r in recs if r["type"] == "leg_complete"]
    ls = [r for r in recs if r["type"] == "leg_start"]

    # two completed legs before the match-winning one (game_over, no leg_complete)
    assert [r["winner"] for r in lc] == ["Ann", "Bob"]
    assert [r["legs"] for r in lc] == [[1, 0], [1, 1]]
    assert [r["leg"] for r in lc] == [1, 2]
    # each boundary also stamps the NEXT leg's start with its starter
    assert [r["leg"] for r in ls] == [2, 3]
    assert [r["starter"] for r in ls] == ["Bob", "Ann"]
    assert all("ts" in r for r in lc + ls)
    # the match-winning leg ends in game_over, never a third marker pair
    assert len(lc) == 2 and len(ls) == 2


def test_leg_markers_interleave_with_commits_in_log_order(tmp_path, mk_app):
    """The boundary must sit between the leg-winning commit and the next leg's
    first commit — that ordering is exactly what locating a boundary means."""
    cl = TestClient(mk_app(_frames))
    cl.post("/game/new", json={"mode": "match501", "player": "Ann",
                               "config": {"players": ["Ann", "Bob"],
                                          "legs_to_win": 2, "start": 170}})
    _win_leg(cl)
    cl.post("/throw", json={"confirmed_mm": _mm("S1")})           # first dart of leg 2

    types = [r["type"] for r in _recs(tmp_path)
             if r["type"] in ("commit", "leg_complete", "leg_start")]
    assert types == ["commit", "commit", "commit",
                     "leg_complete", "leg_start", "commit"]
