"""An online match start is a game start (online bull-off LED zoning).

`resume_board` is how an online match, its bull-off and a tournament resume enter play. It
announced nothing, so the LED strip stayed in whole-ring idle until the first dart and then
snapped to zones under the board's empty picture, and the caller said nothing. It now
publishes `game_start` like every other start, and re-photographs the empty board once the
lights have settled."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.central_client import NullCentral
from trainer.games.registry import make_game
from trainer.server import create_app


def _frames(v=0):
    return {c: np.full((720, 1280, 3), v, np.uint8) for c in (0, 1, 2)}


def _pipe(tmp_path, capture=None):
    app = create_app(str(tmp_path), capture_fn=capture or _frames, ts_fn=lambda: "1",
                     submitter=NullCentral(), batch_review=True)
    TestClient(app)
    return app.state.test_hooks["pipe"], app.state.test_hooks["st"], app


def _events(app):
    return app.state.ctx.events.snapshot()[1]


def test_resume_board_announces_the_game(tmp_path):
    pipe, st, app = _pipe(tmp_path)
    pipe.resume_board(make_game("match501", {"players": ["ann", "bob"], "legs": 1}), "online-m1",
                      player="ann")
    starts = [e for e in _events(app) if e["type"] == "game_start"]
    assert len(starts) == 1
    d = starts[0]["data"]
    assert d["run_id"] == "online-m1" and d["mode"] == "match501" and d["players"] == ["ann", "bob"]
    assert d["player_color"] and len(d["player_colors"]) == 2


def test_the_waiting_board_is_told_the_throw_is_elsewhere(tmp_path):
    pipe, st, app = _pipe(tmp_path)

    class _Port:
        def live(self): return True
        def allows_scoring(self): return False
        def public_status(self): return {"bound": True}
        def on_state_changed(self): pass

    app.state.ctx.match_port = _Port()
    pipe.resume_board(make_game("match501", {"players": ["ann", "bob"], "legs": 1}), "online-m1",
                      player="ann")
    start = [e for e in _events(app) if e["type"] == "game_start"][-1]
    assert start["data"]["remote"] is True


def test_the_empty_board_is_photographed_again_once_the_lights_settled(tmp_path):
    from trainer import params
    from trainer.pipeline import anchor
    shots = {"v": 10}
    pipe, st, app = _pipe(tmp_path, capture=lambda: _frames(shots["v"]))
    pipe.resume_board(make_game("match501", {"players": ["ann", "bob"], "legs": 1}), "online-m1",
                      player="ann")
    pending = st.seat_anchor_pending
    assert pending and pending["reason"] == "game_start_lighting" and pending["policy"] == "recapture_quiet"
    shots["v"] = 60                                     # the strip has gone from idle to zones
    later = pending["requested_at"] + float(params._GAME_START_ANCHOR_SETTLE_S) + 0.1
    ok = anchor.maybe_commit_seat_anchor(st, capture_fn=lambda: _frames(shots["v"]), monitor=None,
                                         elog=app.state.ctx.elog, now=later)
    assert ok is True and st.seat_anchor_pending is None
    assert int(st.empty_anchor[0][0, 0, 0]) == 60 and int(st.ref_frames[0][0, 0, 0]) == 60
