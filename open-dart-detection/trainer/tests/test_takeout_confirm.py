"""Pull-confirmation wait.

The cascade: a pull verdict fired at vs-anchor 710 — the player's arm
still in frame — and re-baselined on it; every later comparison was against an arm that
was no longer there (fake bounce -> fake pull swallowed a standing dart). The wait:
a takeout verdict whose residual is NOT confirmed-empty (>= _EMPTY_THRESH)
must WAIT for one confirming look before re-anchoring — either the next real settle
(the arm leaving IS motion) supersedes it, or a motion-quiet re-photograph provides a
fresh, settled reference. Clean takeouts keep the fast path untouched.

This is a FAILURE NET, not a tuning change: the same wait also
covers rigs whose status LEDs shine onto the board (against community standard, but it
happens — it happened on the reference rig) by never letting a transient frame become
the baseline.
"""
from trainer.monitor_port import MonitorBase
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import params
from trainer.monitor import board_change, board_content
from trainer.server import create_app
from trainer.params import _EMPTY_THRESH, _PULL_RATIO
from trainer.throw_source import Proposal
from trainer.central_client import NullCentral


def _board(n):
    """Light board (200) with n dark dart-blobs (20) — the test_poll_gate.py recipe."""
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    spots = [(200, 300), (500, 300), (800, 300), (1100, 300)]
    for c in (0, 1, 2):
        for i in range(n):
            x, y = spots[i]
            cv2.rectangle(f[c], (x, y), (x + 40, y + 120), (20, 20, 20), -1)
    return f


EMPTY = _board(0)


class _Sub(NullCentral):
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


class _Model:
    source = "model"
    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")


class _Monitor(MonitorBase):
    motion = 0
    last_peak = 0

    def __init__(self):
        self._ev = None

    def poll_event(self):
        ev, self._ev = self._ev, None
        return ev

    def snapshot(self):
        return _board(0)

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds):
        pass

    def pop_flight(self):
        return None


@pytest.fixture
def client(tmp_path):
    mon = _Monitor()
    board = {"now": None}
    app = create_app(str(tmp_path),
                     capture_fn=lambda: (board["now"] if board["now"] is not None else _board(0)),
                     ts_fn=lambda: "1",
                     submitter=_Sub(), throw_source=_Model(), monitor=mon)
    tc = TestClient(app)
    tc.mon = mon
    tc.board = board
    return tc


@pytest.fixture
def app_state(client):
    return client.app.state.test_hooks["st"]


@pytest.fixture
def elog_events(tmp_path):
    import json

    class _Live:
        def __iter__(self):
            lines = []
            for p in sorted(tmp_path.glob("events-*.jsonl")):
                lines += p.read_text().splitlines()
            return iter(json.loads(l) for l in lines if l.strip())
    return _Live()


def _commit_three_darts(client):
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    for b in (_board(1), _board(2), _board(3)):
        client.mon._ev = b
        r = client.get("/poll").json()
        assert r.get("event") is True and not r.get("takeout")


def _partial_pull(anchor):
    """3 darts -> 1: content toward anchor by ratio (TAKEOUT) but NOT confirmed empty —
    the dirty-at-verdict shape (an arm in frame reads exactly like this)."""
    ev = _board(1)
    assert board_change(ev, anchor) >= _EMPTY_THRESH
    assert board_content(ev, anchor) < board_content(_board(3), anchor) * _PULL_RATIO
    return ev


def _clean(anchor):
    ev = {c: f.copy() for c, f in anchor.items()}
    assert board_change(ev, anchor) < _EMPTY_THRESH
    return ev


def test_clean_takeout_keeps_the_fast_path(client, app_state):
    _commit_three_darts(client)
    client.mon._ev = _clean(app_state.empty_anchor)
    r = client.get("/poll").json()
    assert r.get("takeout") is True                 # same tick, no wait
    assert app_state.takeout_confirm is None


def _min_quiet_ready(st):
    """Satisfy _TAKEOUT_CONFIRM_MIN_QUIET_S + rephoto throttle without real wall sleep."""
    tc = st.takeout_confirm
    assert tc is not None
    now = time.time()
    tc["quiet_since"] = now - 1.0
    tc["last_try"] = now - 1.0


def test_dirty_pull_waits_then_executes_clean_on_quiet_reread(client, app_state, elog_events):
    _commit_three_darts(client)
    anchor = app_state.empty_anchor
    client.mon._ev = _partial_pull(anchor)
    r = client.get("/poll").json()
    assert r.get("event") is False and r.get("confirming") is True
    assert app_state.takeout_confirm is not None    # verdict stashed, board untouched
    assert app_state.held or app_state.throw_in_visit  # nothing flushed yet

    client.board["now"] = _clean(anchor)            # the arm left; board truly cleared
    _min_quiet_ready(app_state)
    r2 = client.get("/poll").json()
    assert r2.get("takeout") is True
    assert app_state.takeout_confirm is None
    tk = [e for e in elog_events if e.get("type") == "takeout"][-1]
    assert tk["residual_at_verdict"] >= _EMPTY_THRESH   # what the verdict saw
    assert tk["empty_change"] < _EMPTY_THRESH           # what the confirmed read saw
    assert tk["confirmed"] is True
    assert tk["reason"] == "takeout"                    # confirmed-empty, not the weak pull rule


def test_dirty_pull_times_out_and_rebaselines_on_fresh_frames(client, app_state):
    """A TRUE partial pull (one dart really stands): executes at the timeout, and the
    new reference is the FRESH capture — never the verdict-time frames (the poison)."""
    _commit_three_darts(client)
    anchor = app_state.empty_anchor
    client.mon._ev = _partial_pull(anchor)
    client.get("/poll")
    client.board["now"] = _board(1)                 # dart still standing at the re-read
    r = client.get("/poll").json()
    assert r.get("event") is False                  # still content, not timed out -> wait
    app_state.takeout_confirm["t"] -= 60.0          # age past the confirm ceiling
    r2 = client.get("/poll").json()
    assert r2.get("takeout") is True
    assert np.array_equal(app_state.ref_frames[0], _board(1)[0])   # fresh reference
    assert np.array_equal(app_state.empty_anchor[0], EMPTY[0])     # emptiness unproven: anchor kept


def test_new_settle_supersedes_pending_confirm(client, app_state):
    _commit_three_darts(client)
    anchor = app_state.empty_anchor
    client.mon._ev = _partial_pull(anchor)
    client.get("/poll")
    assert app_state.takeout_confirm is not None
    client.mon._ev = _clean(anchor)                 # the arm-leaving settle arrives
    r = client.get("/poll").json()
    assert r.get("takeout") is True                 # fresh evidence decides directly
    assert app_state.takeout_confirm is None


def test_confirm_waits_while_motion(client, app_state):
    _commit_three_darts(client)
    anchor = app_state.empty_anchor
    client.mon._ev = _partial_pull(anchor)
    client.get("/poll")
    client.mon.motion = 999                         # arm still moving
    client.board["now"] = _clean(anchor)
    assert client.get("/poll").json().get("event") is False
    client.mon.motion = 0
    # one quiet tick alone is not enough — need continuous min quiet
    assert client.get("/poll").json().get("takeout") is not True
    _min_quiet_ready(app_state)
    assert client.get("/poll").json().get("takeout") is True


def test_min_quiet_accumulates_after_motion_and_beats_the_ceiling(client, app_state,
                                                                  elog_events):
    """⛔ The production accumulation path, which no test drove until 0.9.22 — `_min_quiet_ready`
    writes `quiet_since` by hand, so every other test here jumps over the code under test.

    The gate used `tc.setdefault("quiet_since", now)`. The not-quiet branch INSERTS the key
    with value None, and setdefault only fills a MISSING key — so after the first noisy tick
    `quiet_since` was pinned at None for the life of that takeout, `quiet_long_enough` could
    never become true, and the only exit left was the 3.0s ceiling. The latch fired in exactly
    the case the gate exists for (arm still in frame ⇒ not quiet). A "waits while motion"
    assertion is green either way: it is equally green if the gate never opens again. So drive
    the real path — noisy tick, then quiet ticks — and prove the takeout leaves on the
    MIN-QUIET timer, not on the ceiling."""
    _commit_three_darts(client)
    anchor = app_state.empty_anchor
    client.mon._ev = _partial_pull(anchor)
    client.get("/poll")
    assert app_state.takeout_confirm is not None

    client.board["now"] = _clean(anchor)            # board is already clear...
    client.mon.motion = 999                         # ...but the arm is still in frame
    assert client.get("/poll").json().get("event") is False
    assert app_state.takeout_confirm["quiet_since"] is None      # reset by the noisy tick

    client.mon.motion = 0                           # the arm leaves
    t0 = time.time()
    assert client.get("/poll").json().get("takeout") is not True  # quiet only just started
    started = app_state.takeout_confirm["quiet_since"]
    # THE regression: production, not the helper, must have stamped this after a noisy tick.
    assert started is not None and started >= t0 - 1.0

    time.sleep(params._TAKEOUT_CONFIRM_MIN_QUIET_S + 0.05)
    assert client.get("/poll").json().get("takeout") is True
    assert app_state.takeout_confirm is None
    tk = [e for e in elog_events if e.get("type") == "takeout"][-1]
    assert tk["confirmed"] is True
    assert tk["quiet_ms"] >= params._TAKEOUT_CONFIRM_MIN_QUIET_S * 1000.0
    # Left on the min-quiet timer, nowhere near the ceiling — the latch's only exit.
    assert tk["confirm_ms"] < params._TAKEOUT_CONFIRM_MAX_S * 1000.0 * 0.5
