"""A dispute that can never resolve (the anchor itself is stale — e.g. a camera nudged ~1°
during a pull) must ESCALATE, not loop silently forever.

The wedge signature: consecutive DISPUTED verdicts on one live dispute, board never reading
near-empty. After params._ANCHOR_STALE_READS of them, `st.anchor_suspect` flips and rides every
poll tick (the 0.7.50 stays-visible lesson) so the UI can escalate to "pull ALL darts, then tap
🖐 Pulled — re-sync" — the ONE action (`POST /visit/new` → _write_anchor, human authority) that
rewrites the anchor. Never an auto-takeout: a stale anchor cannot distinguish "camera moved,
board empty" from "darts still standing", so the human tap stays the resolution.

Harness recipe: test_poll_gate.py's (same _board pattern, same fakes)."""
from trainer.monitor_port import MonitorBase
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import params
from trainer.server import create_app
from trainer.throw_source import Proposal
from trainer.central_client import NullCentral


def _board(n):
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    spots = [(200, 300), (500, 300), (800, 300), (1100, 300)]
    for c in (0, 1, 2):
        for i in range(n):
            x, y = spots[i]
            cv2.rectangle(f[c], (x, y), (x + 40, y + 120), (20, 20, 20), -1)
    return f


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

    def suppress(self, seconds): pass
    def pop_flight(self): return None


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


def _fill_visit(client):
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    for b in (_board(1), _board(2), _board(3)):
        client.mon._ev = b
        r = client.get("/poll").json()
        assert r.get("event") is True and not r.get("takeout")


def _raise_disputes(client, n):
    """Inject n settle-borne DISPUTED verdicts (frames far from anchor AND baseline)."""
    for _ in range(n):
        client.mon._ev = _board(4)
        r = client.get("/poll").json()
        assert r.get("disputed") is True, "fixture must classify DISPUTED"
    return r


def test_repeated_disputed_reads_flag_anchor_suspect(client, app_state, elog_events):
    _fill_visit(client)
    r = _raise_disputes(client, params._ANCHOR_STALE_READS - 1)
    assert r.get("anchor_suspect") is False
    assert app_state.anchor_suspect is False
    r = _raise_disputes(client, 1)
    assert r.get("anchor_suspect") is True
    assert app_state.anchor_suspect is True
    stale = [e for e in elog_events if e["type"] == "dispute_anchor_stale"]
    assert len(stale) == 1 and stale[0]["reads"] == params._ANCHOR_STALE_READS


def test_flag_logged_once_not_per_read(client, app_state, elog_events):
    _fill_visit(client)
    _raise_disputes(client, params._ANCHOR_STALE_READS + 3)
    stale = [e for e in elog_events if e["type"] == "dispute_anchor_stale"]
    assert len(stale) == 1


def test_timeout_probe_reads_count_too(client, app_state):
    """The field wedge accrued via 60s timeout probes, not settles — those must count."""
    _fill_visit(client)
    _raise_disputes(client, 1)
    client.board["now"] = _board(4)               # what the timeout probe will re-read
    for _ in range(params._ANCHOR_STALE_READS - 1):
        app_state.disputed_at = time.monotonic() - 61.0   # arm the probe
        r = client.get("/poll").json()
        assert r.get("disputed") is True
    assert app_state.anchor_suspect is True
    assert r.get("anchor_suspect") is True


def test_quiet_ticks_carry_anchor_suspect(client, app_state):
    _fill_visit(client)
    _raise_disputes(client, params._ANCHOR_STALE_READS)
    for _ in range(3):
        r = client.get("/poll").json()            # quiet ticks — no event
        assert r.get("disputed") is True and r.get("anchor_suspect") is True


def test_manual_pull_clears_suspect_and_reanchors(client, app_state):
    _fill_visit(client)
    _raise_disputes(client, params._ANCHOR_STALE_READS)
    assert app_state.anchor_suspect is True
    r = client.post("/visit/new").json()          # the 🖐 Pulled — re-sync action
    assert r.get("disputed") is False
    assert app_state.anchor_suspect is False and app_state.dispute_reads == 0
    assert r.get("anchor_suspect") is False


def test_confirmed_empty_takeout_clears_suspect(client, app_state):
    _fill_visit(client)
    _raise_disputes(client, params._ANCHOR_STALE_READS)
    empty = {c: f.copy() for c, f in app_state.empty_anchor.items()}
    client.mon._ev = empty                        # a genuine cleared-board settle
    r = client.get("/poll").json()
    assert r.get("takeout") is True
    assert app_state.disputed is False
    assert app_state.anchor_suspect is False and app_state.dispute_reads == 0


def test_dart_landing_resets_read_counter(client, app_state):
    """A dispute resolved by a real dart (pipeline clears `disputed`) must not leave a stale
    count that lets the NEXT unrelated dispute flag on its first read."""
    _fill_visit(client)
    _raise_disputes(client, params._ANCHOR_STALE_READS - 1)
    client.post("/visit/new")                     # resolve by pull; counter must reset
    assert app_state.dispute_reads == 0
    _fill_visit_after_pull(client)
    r = _raise_disputes(client, 1)
    assert r.get("anchor_suspect") is False


def _fill_visit_after_pull(client):
    """Three more plain throws into the visit /visit/new just opened."""
    for b in (_board(1), _board(2), _board(3)):
        client.mon._ev = b
        r = client.get("/poll").json()
        assert r.get("event") is True and not r.get("takeout")
