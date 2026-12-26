"""Accepted-dirty empty-anchor streak + quiet offset_heal.

When every ACCEPTED takeout leaves residual ≥ floor and residuals are flat (or climbing),
the empty_anchor is offset but still playable — confirm waits burn the full 3s every pull.
Detect the streak, raise anchor_suspect, then rewrite empty_anchor from a motion-quiet
POST-takeout capture (never the verdict frames).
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


def _board(n, bg=200):
    f = {c: np.full((720, 1280, 3), bg, np.uint8) for c in (0, 1, 2)}
    spots = [(200, 300), (500, 300), (800, 300), (1100, 300)]
    for c in (0, 1, 2):
        for i in range(n):
            x, y = spots[i]
            cv2.rectangle(f[c], (x, y), (x + 40, y + 120), (20, 20, 20), -1)
    return f


def _poison(anchor):
    """Permanent blob only in the anchor — true empty board always residual-high vs it."""
    p = {c: f.copy() for c, f in anchor.items()}
    for c in p:
        cv2.rectangle(p[c], (50, 50), (200, 200), (0, 0, 0), -1)
    return p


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
        self.board_now = None

    def poll_event(self):
        ev, self._ev = self._ev, None
        return ev

    def recent_board(self):
        return self.board_now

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

    def capture():
        if board["now"] is not None:
            return board["now"]
        return mon.board_now if mon.board_now is not None else _board(0)

    app = create_app(str(tmp_path),
                     capture_fn=capture,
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


def _commit_three(client):
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    for n in (1, 2, 3):
        client.mon._ev = _board(n)
        r = client.get("/poll").json()
        assert r.get("event") is True and not r.get("takeout")


def _dirty_full_pull(client, app_state):
    """Full pull that stays residual-high vs poisoned empty_anchor."""
    anchor = app_state.empty_anchor
    ev = _board(0)
    assert board_change(ev, anchor) >= _EMPTY_THRESH
    assert board_content(ev, anchor) < board_content(_board(3), anchor) * _PULL_RATIO
    client.mon._ev = ev
    r = client.get("/poll").json()
    if app_state.takeout_confirm is not None:
        client.board["now"] = ev
        client.mon.board_now = ev
        app_state.takeout_confirm["t"] -= 60.0
        # ceiling path: still need last_try aged (rephoto throttle)
        app_state.takeout_confirm["last_try"] = 0.0
        r = client.get("/poll").json()
    assert r.get("takeout") is True
    return r


def test_slow_board_notice_comes_a_pull_before_the_heal(client, app_state, elog_events):
    """the heads-up came seconds before the re-learned line, though the board
    had lagged for rounds. Both hung off the same third dirty pull; the notice now comes on the
    second, when the heal is not yet armed."""
    _commit_three(client)
    app_state.empty_anchor = _poison(app_state.empty_anchor)

    def visit_and_dirty_pull():
        for n in (1, 2, 3):
            client.mon._ev = _board(n)
            client.get("/poll")
        _dirty_full_pull(client, app_state)

    visit_and_dirty_pull()
    # one dirty pull is ordinary (38 of 49 dirty runs in the archived logs are a single pull)
    assert client.get("/status").json().get("notice") is None

    visit_and_dirty_pull()
    n = client.get("/status").json().get("notice")
    assert n and n["kind"] == "anchor_suspect" and "Detect now" in n["text"], n
    assert app_state.offset_heal_pending is False        # the heal's own rule is untouched
    assert any(e.get("type") == "offset_anchor_warn" for e in elog_events)

    visit_and_dirty_pull()
    assert app_state.offset_heal_pending is True
    # still the same notice: the tablet shows a notice once per id, so no second toast
    assert client.get("/status").json()["notice"]["id"] == n["id"]


def test_dirty_streak_raises_suspect_and_heals_on_quiet_recheck(
        client, app_state, elog_events):
    _commit_three(client)
    # Offset the empty judge without changing the true scene (blob only in anchor).
    app_state.empty_anchor = _poison(app_state.empty_anchor)
    assert board_change(_board(0), app_state.empty_anchor) >= max(_EMPTY_THRESH * 10, 200)

    for _ in range(3):
        for n in (1, 2, 3):
            client.mon._ev = _board(n)
            client.get("/poll")
        _dirty_full_pull(client, app_state)

    assert app_state.offset_heal_pending is True
    assert app_state.anchor_suspect is True
    assert len(app_state.dirty_takeout_residuals) >= 3
    assert any(e.get("type") == "offset_anchor_suspect" for e in elog_events)
    # say so BEFORE the heal — the first dart after a pull is slower now
    n = client.get("/status").json().get("notice")
    assert n and n["kind"] == "anchor_suspect" and "Detect now" in n["text"], n
    suspect_notice_id = n["id"]

    # Quiet recheck: board stable at true empty after the last takeout
    true_empty = _board(0)
    client.mon.motion = 0
    client.mon.board_now = true_empty
    client.board["now"] = true_empty
    app_state.takeout_recheck["t"] -= 2.0
    # Age the LED clock by the SAME 2s this test warps the recheck clock by. The takeout's
    # own flush published the visit's `throw` verdicts, so a real rig is mid white flash for
    # ~1.5s afterwards and the recheck waits it out (test_flash_defers_offset_heal covers
    # that); warping one clock without the other would just measure the gate, not the heal.
    app_state.verdict_flash_at -= 2.0
    old = app_state.empty_anchor
    client.get("/poll")
    assert app_state.empty_anchor is not old
    assert app_state.offset_heal_pending is False
    assert app_state.anchor_suspect is False
    assert any(e.get("type") == "anchor_write" and e.get("who") == "offset_heal"
               for e in elog_events)
    assert board_change(true_empty, app_state.empty_anchor) < _EMPTY_THRESH
    # the heal is announced, once per heal
    n = client.get("/status").json().get("notice")
    assert n and n["kind"] == "board_relearned" and n["text"] and isinstance(n["id"], int)
    assert n["id"] >= suspect_notice_id                   # the heal's notice replaces the warning


def test_no_notice_without_a_heal(client, app_state):
    assert client.get("/status").json().get("notice") is None


def test_clean_takeout_resets_dirty_streak(client, app_state):
    _commit_three(client)
    app_state.empty_anchor = _poison(app_state.empty_anchor)
    for n in (1, 2, 3):
        client.mon._ev = _board(n)
        client.get("/poll")
    _dirty_full_pull(client, app_state)
    assert app_state.dirty_takeout_residuals

    # Restore a correct empty_anchor and clean-pull
    app_state.empty_anchor = _board(0)
    app_state.dirty_takeout_residuals = [900, 910]  # leftover streak memory
    app_state.offset_heal_pending = False
    for n in (1, 2, 3):
        client.mon._ev = _board(n)
        client.get("/poll")
    clean = {c: f.copy() for c, f in app_state.empty_anchor.items()}
    client.mon._ev = clean
    r = client.get("/poll").json()
    assert r.get("takeout") is True
    assert app_state.dirty_takeout_residuals == []
    assert app_state.offset_heal_pending is False


def test_dirty_streak_helper_flat_and_climbing():
    def suspect(residuals, k=3, cv=0.15, floor=200):
        if len(residuals) < k:
            return False
        window = [int(r) for r in residuals[-k:]]
        if any(r < floor for r in window):
            return False
        mean = sum(window) / float(len(window))
        if mean <= 0:
            return False
        if (max(window) - min(window)) / mean < cv:
            return True
        climbing = all(window[i] >= window[i - 1] * 0.95 for i in range(1, len(window)))
        return bool(climbing and window[-1] > window[0] * 1.05)

    assert suspect([940, 950, 960]) is True
    assert suspect([980, 1200, 1800]) is True
    assert suspect([100, 500, 900]) is False          # below floor
    assert suspect([10, 10, 10]) is False
    assert suspect([900, 400, 850]) is False           # high variance dip — not flat, not climb


def test_flash_defers_offset_heal_then_lets_it_through(client, app_state, elog_events):
    """⛔ The LED verdict flash is FULL-BRIGHT WHITE since 0.9.22 (it was dim green, which is
    why this never bit: dim green was photometrically the steady state). A frame
    captured while it burns is lit, and writing one back as the empty_anchor is the
    phase-colour poisoning again — the board reading ~575px "dirty" against its
    own judge forever. In BATCH review the takeout's own flush publishes the visit's `throw`
    verdicts, so the strip lights up exactly when the 0.7s recheck would recapture.

    The heal must be REFUSED while the flash could be lit, and must still happen once it is
    out — it is opportunistic, so deferring costs nothing."""
    _commit_three(client)
    app_state.empty_anchor = _poison(app_state.empty_anchor)
    for _ in range(3):
        for n in (1, 2, 3):
            client.mon._ev = _board(n)
            client.get("/poll")
        _dirty_full_pull(client, app_state)
    assert app_state.offset_heal_pending is True

    true_empty = _board(0)
    client.mon.motion = 0
    client.mon.board_now = true_empty
    client.board["now"] = true_empty
    poisoned = app_state.empty_anchor
    app_state.takeout_recheck["t"] -= 2.0
    app_state.verdict_flash_at = time.time()          # a verdict flash is burning right now
    client.get("/poll")
    assert app_state.empty_anchor is poisoned         # refused: no anchor written under light
    assert app_state.offset_heal_pending is True      # ...and the heal is not lost, just late

    app_state.verdict_flash_at -= params._ANCHOR_FLASH_GUARD_S + 0.5   # the flash is out
    client.get("/poll")
    assert app_state.empty_anchor is not poisoned
    assert app_state.offset_heal_pending is False
    assert any(e.get("type") == "anchor_write" and e.get("who") == "offset_heal"
               for e in elog_events)


def test_write_anchor_refuses_a_lit_frame_and_says_so(client, app_state, elog_events):
    """The gate itself, at the one ACL site. Automatic writers (confirmed_refresh,
    offset_heal) pass the capture instant and get refused inside the flash window; human
    authority (game_new / manual_pull / review_clear) is never gated — a person asked
    for a new anchor and must always get one, whatever the strip is doing.
    tournament_resume / service_resume are seat-policy gated in request_seat_anchor,
    not here (DT_ANCHOR_SEAT_POLICY; write_anchor itself still accepts them)."""
    pipe = client.app.state.test_hooks["pipe"]
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    anchor = app_state.empty_anchor
    lit = _board(0, bg=255)
    app_state.verdict_flash_at = time.time()

    for who in ("confirmed_refresh", "offset_heal"):
        assert pipe.write_anchor(lit, who, captured_at=time.time()) is False
        assert app_state.empty_anchor is anchor
    rows = [e for e in elog_events if e.get("type") == "anchor_write_skipped"]
    assert len(rows) == 2 and {r["who"] for r in rows} == {"confirmed_refresh", "offset_heal"}
    assert all(r["reason"] == "verdict_flash" for r in rows)

    # A capture from BEFORE the flash started is not retroactively lit (the batch-takeout
    # case: _commit_held publishes the verdicts AFTER the settle frames were photographed).
    assert pipe.write_anchor(_board(0), "confirmed_refresh",
                             captured_at=app_state.verdict_flash_at - 0.1) is True
    # Human authority is never refused.
    app_state.verdict_flash_at = time.time()
    assert pipe.write_anchor(_board(0), "manual_pull", captured_at=time.time()) is True


def _nudge(anchor, side=40):
    """A SMALL permanent change only in the anchor (a knocked number ring, a moved light):
    the true empty board then reads a residual far under a dart's."""
    p = {c: f.copy() for c, f in anchor.items()}
    for c in p:
        cv2.rectangle(p[c], (60, 60), (60 + side, 60 + side), (0, 0, 0), -1)
    return p


def test_a_small_offset_is_relearned_after_one_pull_without_a_warning(client, app_state, elog_events):
    """the board is already slow before the warning comes, and the heal
    only after one or two more visits (one board: 100, 90, 66, 66, healed at the fourth pull)."""
    _commit_three(client)
    app_state.empty_anchor = _nudge(app_state.empty_anchor)
    r0 = board_change(_board(0), app_state.empty_anchor)
    assert _EMPTY_THRESH <= r0 < params._OFFSET_FAST_MAX, r0
    _dirty_full_pull(client, app_state)
    assert app_state.offset_heal_pending is True             # armed after ONE pull
    assert client.get("/status").json().get("notice") is None   # no warning toast
    true_empty = _board(0)
    client.mon.motion = 0
    client.mon.board_now = true_empty
    client.board["now"] = true_empty
    app_state.takeout_recheck["t"] -= 2.0
    app_state.verdict_flash_at -= 2.0
    client.get("/poll")
    assert board_change(true_empty, app_state.empty_anchor) < _EMPTY_THRESH
    assert app_state.offset_heal_pending is False and app_state.dirty_takeout_residuals == []
    assert any(e.get("type") == "offset_heal" and e.get("fast") for e in elog_events)
    assert client.get("/status").json().get("notice") is None   # and no "re-learned" toast either


def test_the_fast_heal_can_be_switched_off(client, app_state, monkeypatch):
    monkeypatch.setattr(params, "_OFFSET_FAST_MAX", 0)
    _commit_three(client)
    app_state.empty_anchor = _nudge(app_state.empty_anchor)
    _dirty_full_pull(client, app_state)
    assert app_state.offset_heal_pending is False
