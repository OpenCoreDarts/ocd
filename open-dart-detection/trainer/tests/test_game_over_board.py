"""A finished game: no dart is held on it, and no PULL prompt can stand on it.

Shanghai, cora vs ann. An obstruction committed as cora's first visit (test_occlusion.py)
left her two darts short at the end: two darts into her real last visit the card ended the game by
count (the held preview's `preview_over`, the 🏆 line on the tablet). Her third dart then read as
DISPUTED — the visit was closed, so motion could only be a pull or a dispute — and the dispute
probe re-read the finished game every 60 s for twelve minutes under "PULL — board looks
changed — camera nudged?". Two ➕ Dart taps were refused with a 409 the prompt kept overwriting.

One rule, in one place (Pipeline.game_ended, read by decide._after_game_over), for every mode:
once the game is over — committed or ended by a dart still on the card — nothing the board sees
is a dart or a dispute. The pull still finishes it. Tested on one mode of each family: solo,
pass-the-board (MultiPlayer), party, team.
"""
import json

import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests._clock import FakeClock
from trainer.tests.test_multi_dart import _Mon, _board
from trainer.tests.test_batch_review import FixedModel, S20, T20
from trainer.tests.test_bounce import _frames


BULL = (0.0, 0.0)


def _mk(tmp_path, monkeypatch, mode, config):
    monkeypatch.setenv("DT_STEP3", "off")
    mon = _Mon()
    darts = (T20, T20, BULL) if mode == "x01" else (S20,)
    app = create_app(str(tmp_path), capture_fn=lambda: mon.board_now, ts_fn=lambda: "1",
                     throw_source=FixedModel(*darts), monitor=mon, batch_review=True)
    cl = TestClient(app)
    r = cl.post("/game/new", json={"mode": mode, "config": config})
    assert r.status_code == 200, r.text
    pipe = cl.app.state.test_hooks["pipe"]
    clock = FakeClock(monkeypatch)
    clock.advance(3.0)
    pipe.decide_once()
    return cl, pipe, mon, clock


def _log(tmp_path, kind):
    rows = []
    for p in sorted(tmp_path.glob("events-*.jsonl")):
        rows += [json.loads(line) for line in open(p)]
    return [r for r in rows if r["type"] == kind]


def _dart(pipe, mon, clock, n):
    """Dart n of the visit lands and is detected."""
    clock.advance(3.0)
    mon.land(_board(n))
    return pipe.decide_once()


def _pull(pipe, mon, clock):
    clock.advance(3.0)
    mon.land(_board(0))
    pipe.decide_once()
    clock.advance(3.0)
    pipe.decide_once()


# (mode, config, visits before the last, darts of the last visit that end the game)
FAMILIES = [
    pytest.param("count_up", {"rounds": 1}, 0, 3, id="solo"),
    pytest.param("shanghai", {"rounds": 1, "players": ["cora", "ann"]}, 1, 3, id="multiplayer"),
    pytest.param("gotcha", {"players": ["cora", "ann"], "target": 20}, 0, 1, id="party"),
    pytest.param("x01", {"players": ["Ann", "Bob", "Cat", "Dan"],
                         "teams": [["Ann", "Cat"], ["Bob", "Dan"]], "start": 170,
                         "double_out": False}, 0, 3, id="team"),
]


def _to_the_end(tmp_path, monkeypatch, mode, config, visits, last):
    cl, pipe, mon, clock = _mk(tmp_path, monkeypatch, mode, config)
    for _ in range(visits):
        for n in (1, 2, 3):
            _dart(pipe, mon, clock, n)
        _pull(pipe, mon, clock)
    for n in range(1, last + 1):
        out = _dart(pipe, mon, clock, n)
    assert out["event"] is True and out["preview_over"] is True, "the card ends the game"
    assert pipe.game_ended() and not pipe.st.game.is_over
    return cl, pipe, mon, clock


@pytest.mark.parametrize("mode,config,visits,last", FAMILIES)
def test_a_dart_after_the_card_ended_the_game_is_no_dart_and_no_dispute(
        tmp_path, monkeypatch, mode, config, visits, last):
    cl, pipe, mon, clock = _to_the_end(tmp_path, monkeypatch, mode, config, visits, last)
    n_held = len(pipe.st.held)
    _dart(pipe, mon, clock, last + 1)            # thrown after the game ended (the incident's 3rd)
    assert len(pipe.st.held) == n_held
    assert pipe.st.disputed is False and pipe.st.anchor_suspect is False
    assert _log(tmp_path, "after_game_over")
    assert not _log(tmp_path, "takeout_suppressed")
    s = cl.get("/status").json()
    assert s["disputed"] is False and s["dispute_unanswered"] is False
    # the pull still finishes the game
    _pull(pipe, mon, clock)
    assert pipe.st.game.is_over and pipe.st.finished


@pytest.mark.parametrize("mode,config,visits,last", FAMILIES)
def test_an_open_dispute_never_outlives_the_end_of_the_game(
        tmp_path, monkeypatch, mode, config, visits, last):
    """A dispute standing when the game is over is dropped at its next read — the probe's own."""
    cl, pipe, mon, clock = _to_the_end(tmp_path, monkeypatch, mode, config, visits, last)
    mon.board_now = _board(last + 1)
    pipe.st.disputed, pipe.st.disputed_at = True, 1.0       # long ago: the probe is due
    pipe.decide_once()
    assert pipe.st.disputed is False
    (row,) = _log(tmp_path, "after_game_over")
    assert row["dispute_dropped"] is True and row["source"] == "timeout"
    clock.advance(200.0)
    pipe.decide_once()
    assert len(_log(tmp_path, "dispute_timeout")) == 1, "no probe loop on a finished game"


@pytest.mark.parametrize("mode,config,visits,last", FAMILIES)
def test_no_dart_is_held_once_the_game_is_committed_over(
        tmp_path, monkeypatch, mode, config, visits, last):
    cl, pipe, mon, clock = _to_the_end(tmp_path, monkeypatch, mode, config, visits, last)
    _pull(pipe, mon, clock)
    assert pipe.st.game.is_over
    out = _dart(pipe, mon, clock, 1)
    assert out["event"] is False and pipe.st.held == []
    assert pipe.st.disputed is False
    r = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 50.0}})
    assert r.status_code == 409 and r.json()["detail"] == "the game is over — start a new game"


def test_the_incident_a_finished_shanghai_says_what_to_do(tmp_path):
    """The exact field shape, through the routes: a one-dart first visit, 13 more visits, two darts
    held — the card ends the game by count. ➕ Dart and 💥 now name the end of the GAME."""
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FixedModel(S20), batch_review=True)
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "shanghai",
                                      "config": {"players": ["cora", "ann"]}}).status_code == 200
    st = app.state.ctx.st
    cl.post("/detect")
    cl.post("/visit/new")                     # the obstruction's one-dart "visit"
    for _ in range(13):
        for _ in range(3):
            cl.post("/detect")
        cl.post("/visit/new")
    assert not st.game.is_over
    cl.post("/detect")
    d = cl.post("/detect").json()
    assert d["preview_over"] is True and d["preview_closed_idx"] == 1
    cl.post("/detect")
    assert len(st.held) == 2, "the dart after the end is not held"
    r = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 50.0}})
    assert r.status_code == 409
    assert r.json()["detail"] == "dart 2 ended the game — correct it first, or pull the darts to finish"
    r = cl.post("/review/bounce", json={})
    assert r.status_code == 409
    assert r.json()["detail"] == "the game is over — no dart is left in it, pull the darts to finish"
