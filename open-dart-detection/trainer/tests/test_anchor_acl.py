"""empty_anchor write ACL: the ONLY judge for cleared/pull, written ONLY by
_write_anchor, from game_new (when clean / bootstrap) / manual Pull (unconditional, human
authority) / confirmed-empty refresh. Dirty rematch must NOT overwrite a prior empty judge
with standing darts. _rebaseline/_begin_visit (drift) must never touch it.
"""
from trainer.monitor_port import MonitorBase
import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer.monitor import board_change
from trainer.server import create_app
from trainer.params import _EMPTY_THRESH
from trainer.central_client import NullCentral


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _Sub(NullCentral):
    """Central-submitter stand-in — no real network, every call a no-op."""
    configured = True               # stands in for a real central
    def submit_throw(self, *a, **k): pass
    def post_highscore(self, *a, **k): pass
    def post_elo(self, *a, **k): pass
    def post_events(self, *a, **k): pass
    def post_health(self, *a, **k): pass
    def post_feedback(self, *a, **k): pass
    def post_calibration(self, *a, **k): pass
    def post_identity_claim(self, *a, **k): pass
    def pending(self): return 0
    def get_leaderboard(self, *a, **k): return None
    def get_insights(self, *a, **k): return None
    def get_profile(self, *a, **k): return None


class _Monitor(MonitorBase):
    """Minimal fake — only what game_new/visit_new/_rebaseline/_game_view touch when a monitor
    is wired. _rebaseline's monitor.snapshot() is unconditional (no `monitor is None` guard in
    server.py), so the drift-path test needs a monitor present."""
    def snapshot(self):
        return _frames()

    def suppress(self, seconds):
        pass

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}


@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     submitter=_Sub(), monitor=_Monitor())
    return TestClient(app)


@pytest.fixture
def app_state(client):
    """The live SessionState (`st`) — reach-through via app.state.test_hooks (see create_app)."""
    return client.app.state.test_hooks["st"]


@pytest.fixture
def elog_events(client, tmp_path):
    """Live view over the decision log: re-reads events-*.jsonl on each iteration, so events
    logged by client.post(...) calls made AFTER this fixture resolves are still visible
    (existing pattern — test_event_log.py's _lines(), test_telemetry.py's glob+parse)."""
    class _Live:
        def __iter__(self):
            paths = list(tmp_path.glob("events-*.jsonl"))
            if not paths:
                return iter([])
            lines = paths[0].read_text().splitlines()
            return iter(json.loads(l) for l in lines if l.strip())
    return _Live()


def test_game_new_writes_anchor_and_baseline_from_same_snapshot(client, app_state):
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    assert app_state.empty_anchor is not None
    assert app_state.empty_anchor is app_state.ref_frames      # same snapshot


def test_game_new_bootstrap_has_no_warning(client):
    r = client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    assert "board not empty" not in (r.json().get("warning") or "")


def test_game_new_no_warning_when_second_capture_matches_anchor(client):
    """Companion to the fires-case below (non-bootstrap branch): once an anchor exists, a capture
    that still reads as the SAME empty board must not warn."""
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    r = client.post("/game/new", json={"mode": "count_up", "player": "ann"})   # same capture_fn -> matches
    assert not r.json().get("warning")


def _busy_frames():
    """A dark dart-shaped rectangle in every camera — same recipe as test_poll_gate.py's _board(),
    used to build a capture that reads far from the all-zero anchor (`_frames()` above)."""
    f = np.zeros((720, 1280, 3), np.uint8)
    cv2.rectangle(f, (200, 300), (240, 420), (200, 200, 200), -1)
    return {0: f, 1: f.copy(), 2: f.copy()}


def test_game_new_warns_when_board_reads_not_empty(tmp_path, monkeypatch):
    """A soft warning, and the prior empty_anchor is kept on a dirty rematch.

    The SECOND /game/new's capture differs from the FIRST game's empty_anchor by enough
    changed pixels to cross _EMPTY_THRESH. clean-board retries must not rewrite game 1's
    empty judge from a dart-laden capture — that was the rematch phantom-dart-1 path.
    """
    from trainer import params as _params
    monkeypatch.setattr(_params, "_CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr(_params, "_CLEAN_BOARD_TRIES", 3)
    calls = {"n": 0}

    def _capture():
        calls["n"] += 1
        # game 1 bootstrap: single quiet sample (call 1) becomes the anchor.
        # game 2+: always busy so residual stays dirty after retries.
        return _frames() if calls["n"] == 1 else _busy_frames()

    assert board_change(_busy_frames(), _frames()) >= _EMPTY_THRESH, \
        "fixture bug: must NOT read as cleared vs the all-zero anchor"
    app = create_app(str(tmp_path), capture_fn=_capture, ts_fn=lambda: "1",
                     submitter=_Sub(), monitor=_Monitor())
    c = TestClient(app)
    r1 = c.post("/game/new", json={"mode": "count_up", "player": "ann"})
    assert r1.status_code == 200
    # Bootstrap has no prior judge — no false "empty" claim, no empty warning.
    assert r1.json().get("warning") in (None, "")
    st = app.state.test_hooks["st"]
    anchor1 = st.empty_anchor
    assert board_change(anchor1, _frames()) < _EMPTY_THRESH, \
        "game 1 anchor must be the empty zeros, not a later busy retry"
    r = c.post("/game/new", json={"mode": "count_up", "player": "ann"})      # busy vs empty
    assert r.json().get("warning") == "board not empty?"
    # Keep the prior empty judge — never redefine emptiness from darts.
    assert st.empty_anchor is anchor1, \
        "dirty rematch must not overwrite empty_anchor with standing-dart frames"
    assert board_change(st.empty_anchor, _busy_frames()) >= _EMPTY_THRESH
    assert st.awaiting_pull is True, "UI must ask for a pull before THROW DART 1"
    # No second anchor_write for the dirty rematch (only game 1's game_new).
    whos = [e["who"] for e in elog_events_from(tmp_path) if e.get("type") == "anchor_write"]
    assert whos == ["game_new"]


def elog_events_from(tmp_path):
    paths = list(tmp_path.glob("events-*.jsonl"))
    if not paths:
        return []
    return [json.loads(l) for l in paths[0].read_text().splitlines() if l.strip()]


def test_manual_pull_writes_anchor_unconditionally(client, app_state):
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    before = app_state.empty_anchor
    client.post("/visit/new")                                  # the Pull button (human authority)
    assert app_state.empty_anchor is not None
    assert app_state.empty_anchor is not before                # rewritten, no content gate


def test_rebaseline_never_touches_anchor(client, app_state, monkeypatch):
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    anchor = app_state.empty_anchor
    # drive the drift re-baseline path directly (it may write ref_frames/visit state only)
    app_state_rebaseline = client.app.state.test_hooks["_rebaseline"]
    app_state_rebaseline()
    assert app_state.empty_anchor is anchor                    # ACL: drift never writes anchor


def test_anchor_writes_are_logged_with_author(client, elog_events):
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    client.post("/visit/new")
    whos = [e["who"] for e in elog_events if e["type"] == "anchor_write"]
    assert whos == ["game_new", "manual_pull"]


def test_write_anchor_rejects_an_unknown_who(client, app_state):
    """H-1: the ACL is a comment until membership is asserted."""
    pipe = client.app.state.test_hooks["pipe"]
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    with pytest.raises(ValueError, match="unknown anchor writer"):
        pipe.write_anchor(app_state.empty_anchor, "not_a_writer")


@pytest.mark.parametrize("running", [False, True])
def test_a_new_calibration_ends_the_picture_a_moved_camera_took(tmp_path, monkeypatch, running):
    """A camera was moved and the board calibrated again, which needs it empty. Judged by the picture from
    before, the next game would ask "board not empty?" and wait for a pull that has nothing to pull.
    A game that is running keeps its picture."""
    from trainer import params as _params
    from trainer.tests.test_calibrate import _fake_calibrate
    monkeypatch.setattr(_params, "_CLEAN_BOARD_WAIT_S", 0.0)
    cal_root = tmp_path / "calib"
    _fake_calibrate(monkeypatch, cal_root, [])
    sees = {"now": _frames()}
    app = create_app(str(tmp_path), capture_fn=lambda: sees["now"], ts_fn=lambda: "1", submitter=_Sub(),
                     monitor=_Monitor(), calibrate_fn=lambda: sees["now"], calibrate_out_root=cal_root)
    c, st = TestClient(app), app.state.test_hooks["st"]
    c.post("/game/new", json={"mode": "count_up", "player": "ann"})
    before = st.empty_anchor
    if not running:
        assert c.post("/game/abandon").status_code == 200
    sees["now"] = _busy_frames()                       # the same empty board from another place
    assert c.post("/calibrate").status_code == 200
    if running:
        assert st.empty_anchor is before
        return
    r = c.post("/game/new", json={"mode": "count_up", "player": "ann"})
    assert r.status_code == 200 and r.json().get("warning") in (None, "")
    assert st.awaiting_pull is False
    assert board_change(st.empty_anchor, _busy_frames()) < _EMPTY_THRESH
