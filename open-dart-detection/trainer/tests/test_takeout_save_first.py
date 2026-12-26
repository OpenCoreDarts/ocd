"""Takeout-commit gate 1 (spec): a takeout must never flush/upload the visit a pending crosshair
edit belongs to before that edit has had its shot at /correct. /poll defers an about-to-execute
takeout behind `dirty=1` (routes/detect.py's pending_takeout) instead of racing the UI's own
commit-before-cancel ordering — see poll.ts's save_first branch for the client half.

Reuses the takeout-driving fixtures from test_poll_gate.py (real /poll, real gate.classify(), a
scripted single-slot monitor + `app_state` reach-through) with a RECORDING submitter swapped in so
the flushed meta reaching central is inspectable — test_poll_gate.py's own `_Sub` is a pure no-op.
"""
import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.params import _MAX_SAVE_FIRST_DEFERS
from trainer.central_client import NullCentral
from trainer.tests.test_poll_gate import (
    _Model, _Monitor, _board,
    _frames_matching, _inject_settled_event, _start_game_and_commit_three_darts,
)


class _RecordingSub(NullCentral):
    """Same shape as test_poll_gate.py's _Sub, but submit_throw actually records — needed here to
    see whether the takeout's flush carried the corrected position."""
    configured = True               # stands in for a real central
    def __init__(self):
        self.throws = []            # (meta, throw_dir)

    def submit_throw(self, meta, throw_dir):
        self.throws.append((dict(meta), str(throw_dir)))

    def post_highscore(self, *a, **k): pass
    def post_elo(self, *a, **k): pass
    def post_events(self, *a, **k): pass
    def post_feedback(self, *a, **k): pass
    def post_calibration(self, *a, **k): pass
    def post_identity_claim(self, *a, **k): pass
    def pending(self): return 0
    def get_leaderboard(self, *a, **k): return None
    def get_insights(self, *a, **k): return None
    def get_profile(self, *a, **k): return None


@pytest.fixture
def client(tmp_path):
    mon = _Monitor()
    sub = _RecordingSub()
    app = create_app(str(tmp_path), capture_fn=lambda: _board(0), ts_fn=lambda: "1",
                     submitter=sub, throw_source=_Model(), monitor=mon)
    tc = TestClient(app)
    tc.mon = mon                 # reach-through for _inject_settled_event
    tc.sub = sub
    return tc


@pytest.fixture
def app_state(client):
    return client.app.state.test_hooks["st"]


def _darts_only(sub):
    """Committed-dart rows (skip the reference: dart_index 0)."""
    return [m for m, _ in sub.throws if m.get("dart_index", 0) > 0]


def test_takeout_deferred_when_dirty(client, app_state):
    """(a) A takeout-verdict tick that arrives dirty=1 must NOT execute: visit_buf/history stay
    exactly as they were, and the response tells the UI to save first."""
    _start_game_and_commit_three_darts(client)
    history_before = list(app_state.history)
    visit_buf_before = list(app_state.visit_buf)
    old_anchor = app_state.empty_anchor

    _inject_settled_event(client, frames=_frames_matching(old_anchor))   # a genuine, confirmed pull
    r = client.get("/poll?dirty=1").json()

    assert r.get("takeout") is None
    assert r.get("deferred") is True and r.get("save_first") is True
    assert app_state.history == history_before
    assert app_state.visit_buf == visit_buf_before
    assert app_state.pending_takeout is not None
    assert app_state.round_idx == 1                # no new visit/round started


def test_takeout_executes_after_dirty_clears_with_correction_applied(client, app_state):
    """(b) The very next poll without dirty executes the deferred takeout — and if a /correct
    landed in between (the UI's save_first commit), the flushed meta carries the CORRECTED
    position, not the model's original guess. End-to-end: this is the whole point of the defer."""
    _start_game_and_commit_three_darts(client)
    old_anchor = app_state.empty_anchor
    _inject_settled_event(client, frames=_frames_matching(old_anchor))
    r1 = client.get("/poll?dirty=1").json()
    assert r1.get("save_first") is True

    # the UI's /correct lands HERE — history is still intact, exactly gate 1's whole point
    r_correct = client.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}})   # T20
    assert r_correct.status_code == 200
    assert r_correct.json()["corrected"] is True

    r2 = client.get("/poll").json()                # dirty clears -> takeout executes now
    assert r2.get("takeout") is True
    assert app_state.pending_takeout is None
    assert app_state.round_idx == 2                 # the new visit actually started

    dart_throws = _darts_only(client.sub)
    assert dart_throws, "the flush must have pushed the visit's darts to central"
    assert dart_throws[-1]["confirmed_mm"] == {"x": 0.0, "y": 105.0}
    assert dart_throws[-1]["score"] == "T20"


def test_takeout_executes_after_max_defers_even_if_still_dirty(client, app_state):
    """(c) A client that never clears dirty must not be able to wedge detection forever: after
    _MAX_SAVE_FIRST_DEFERS consecutive dirty polls the takeout executes anyway."""
    _start_game_and_commit_three_darts(client)
    old_anchor = app_state.empty_anchor
    _inject_settled_event(client, frames=_frames_matching(old_anchor))

    for i in range(_MAX_SAVE_FIRST_DEFERS):
        r = client.get("/poll?dirty=1").json()
        assert r.get("save_first") is True, "deferral #%d should still be within the cap" % (i + 1)
        assert r.get("takeout") is None

    r = client.get("/poll?dirty=1").json()          # cap breached -> executes despite still dirty
    assert r.get("takeout") is True
    assert app_state.pending_takeout is None
    assert app_state.save_first_defers == 0


@pytest.mark.parametrize("other", ["/poll", "/poll?dirty=0&page=laptop", "/status"])
def test_a_second_open_page_does_not_let_the_pull_through(client, app_state, other):
    """The decision loop runs in the worker, as on a board. The tablet has a dart half corrected
    when the darts are pulled; another open board page must not drop the tablet's hold, or the
    pull ends the visit and the correction has nothing left to land on."""
    _start_game_and_commit_three_darts(client)
    client.app.state.ctx.decision_worker = object()          # /poll only reads now
    decide = client.app.state.test_hooks["pipe"].decide_once
    client.get("/poll?dirty=1&page=tablet")
    client.get(other)
    _inject_settled_event(client, frames=_frames_matching(app_state.empty_anchor))
    decide()
    assert app_state.pending_takeout is not None, "the other page let the pull through"
    assert app_state.round_idx == 1

    assert client.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}}).status_code == 200
    client.get("/poll?dirty=0&page=tablet")                  # the tablet is done
    decide()
    assert app_state.round_idx == 2
    assert _darts_only(client.sub)[-1]["score"] == "T20"
