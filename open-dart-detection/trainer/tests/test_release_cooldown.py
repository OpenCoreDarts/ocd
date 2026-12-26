"""IGNORE settle must not mint a throw cooldown.

Field fixture from an ignore-cooldown session:
an ignore (inc=0, peak 207) minted last_trigger; dart 3 (peak 683, +0.24 s)
died inside that window. Detect now found S20.
"""
from __future__ import annotations
from typing import Any

from trainer.monitor_port import MonitorBase

import json
import time

import cv2
import numpy as np
from fastapi.testclient import TestClient

from trainer.monitor import CameraMonitor
from trainer.motion_fsm import FsmState
from trainer.server import create_app
from trainer.throw_source import Proposal
from trainer.central_client import NullCentral


# ---------------------------------------------------------------------------
# Test 1 / 7 / 8 — CameraMonitor hook
# ---------------------------------------------------------------------------

def _mon():
    return CameraMonitor({0: "/dev/null", 1: "/dev/null", 2: "/dev/null"})


def test_release_cooldown_rewinds_last_trigger_for_named_emit():
    m = _mon()
    L = 100.0
    now = time.time()
    m._last_emit_landed_at = L
    m._fsm_state.last_trigger = now
    assert m.release_cooldown(L, keep_s=0.0) is True
    # Spec: keep=0 + strict `>` ⇒ the next FSM tick after classify may start.
    assert (time.time() + 0.001) - m._fsm_state.last_trigger > m.cooldown_s


def test_release_cooldown_none_or_missing_fsm_is_false():
    m = _mon()
    m._last_emit_landed_at = 1.0
    assert m.release_cooldown(None, keep_s=0.0) is False
    m._fsm_state = None
    assert m.release_cooldown(1.0, keep_s=0.0) == "no_fsm"


def test_writeback_race_does_not_undo_release():
    """_fsm_step copies state, ticks outside the lock, writes the copy back.

    A release that lands between copy and write-back used to vanish — same
    shape as the suppress race. _honor_live_release must re-apply.
    """
    m = _mon()
    L = 50.0
    copied = FsmState(phase="idle", last_trigger=1_000.0)
    m._fsm_state = copied.copy()
    m._last_emit_landed_at = L
    assert m.release_cooldown(L, keep_s=0.0) is True
    rewound = m._fsm_state.last_trigger
    # write-back of the pre-release copy (what _fsm_step does at :688)
    new_state = copied.copy()
    m._honor_live_release(new_state, actions=[])
    assert new_state.last_trigger == rewound
    m._fsm_state = new_state
    assert m._fsm_state.last_trigger == rewound


def test_stale_emit_release_is_noop():
    m = _mon()
    now = time.time()
    m._last_emit_landed_at = 2.0
    m._fsm_state.last_trigger = now
    assert m.release_cooldown(1.0, keep_s=0.0) is False
    assert m._fsm_state.last_trigger == now


def test_newer_emit_action_clears_release_floor():
    """A racing tick that itself emits owns last_trigger — do not re-apply."""
    m = _mon()
    L = 10.0
    m._last_emit_landed_at = L
    m._fsm_state.last_trigger = 99.0
    assert m.release_cooldown(L, keep_s=0.0) is True
    new_state = FsmState(phase="idle", last_trigger=200.0)
    m._last_emit_landed_at = 11.0          # emit action already updated this
    m._honor_live_release(new_state, actions=[{"type": "emit", "landed_at": 11.0}])
    assert new_state.last_trigger == 200.0


def test_default_ignore_cooldown_is_zero():
    from trainer import params
    assert params._IGNORE_COOLDOWN_S == 0.0


def test_emit_identity_is_visible_before_worker_wakes():
    """_emit kicks the decision worker. If _last_emit_landed_at is stamped
    AFTER that kick, a fast worker's release_cooldown sees None ≠ L and
    returns False (stale_emit) — tonight's dart is swallowed again.

    Identity must be published under the same lock as the queue append,
    before k.release().
    """
    m = _mon()
    seen = {}

    class _Kick:
        def release(self_kick):
            seen["landed_at"] = m._last_emit_landed_at
            seen["released"] = m.release_cooldown(1.25, keep_s=0.0)

    m._kick = _Kick()
    m._fsm_state.last_trigger = time.time()
    m._emit({0: None}, flight=None, peak=207, landed_at=1.25)
    assert seen.get("landed_at") == 1.25, (
        "identity unpublished at kick — fast worker would stale_emit: %r" % seen)
    assert seen.get("released") is True


# ---------------------------------------------------------------------------
# Tests 5 / 6 — pipeline call-site matrix
# ---------------------------------------------------------------------------

def _empty():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _dart():
    f = np.zeros((720, 1280, 3), np.uint8)
    cv2.rectangle(f, (200, 300), (240, 420), (200, 200, 200), -1)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _Sub(NullCentral):
    configured = True               # stands in for a real central
    def submit_throw(self, *a, **k): pass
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


class _Model:
    source = "model"
    _DEFAULT: Any = object()

    def __init__(self, contact=_DEFAULT):
        self.contact = {"x": 0.0, "y": 50.0} if contact is self._DEFAULT else contact

    def propose(self, frames, prev=None):
        return Proposal(contact_mm=self.contact, source="model")


class _SpyMon(MonitorBase):
    motion = 0
    last_peak = 0

    def __init__(self, release_ok=True):
        self._bundle = None
        self.releases = []
        self.release_ok = release_ok

    def arm(self, frames, landed_at=1.0, peak=0):
        self._bundle = {"frames": frames, "flight": None, "peak": peak,
                        "landed_at": landed_at}

    def poll_event_bundle(self):
        b, self._bundle = self._bundle, None
        return b

    def poll_event(self):
        b = self.poll_event_bundle()
        return None if b is None else b["frames"]

    def release_cooldown(self, emit_ref, *, keep_s=None):
        self.releases.append(emit_ref)
        return bool(self.release_ok and emit_ref is not None)

    def snapshot(self):
        return _empty()

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds): pass
    def reset_peak(self): pass
    def reset_states(self): pass
    def pop_flight(self): return None
    def pop_near_misses(self): return []
    def signals(self, emitted):
        return {"motion_a": 0, "motion_b": None, "peak_a": 0, "peak_b": None,
                "thresh_a": 40, "thresh_b": 139, "driver": "maxcam"}


def _lines(tmp_path):
    paths = list(tmp_path.glob("events-*.jsonl"))
    if not paths:
        return []
    return [json.loads(l) for l in paths[0].read_text().splitlines() if l.strip()]


def _rig(tmp_path, mon, *, model=None, capture=None):
    app = create_app(str(tmp_path),
                     capture_fn=capture or _empty,
                     ts_fn=lambda: "1",
                     submitter=_Sub(),
                     throw_source=model or _Model(),
                     monitor=mon,
                     batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                               "config": {"rounds": 3}})
    return cl, app.state.test_hooks["st"], app.state.test_hooks["pipe"]


def test_settle_ignore_fallthrough_releases(tmp_path):
    mon = _SpyMon()
    cl, st, pipe = _rig(tmp_path, mon)
    mon.arm(_empty(), landed_at=7.0, peak=207)
    out = pipe.decide_once()
    assert out.get("event") is not True
    assert mon.releases == [7.0]
    rows = [e for e in _lines(tmp_path) if e["type"] == "cooldown_released"]
    assert len(rows) == 1
    assert rows[0]["landed_at"] == 7.0
    assert "inc" in rows[0] and "peak" in rows[0]
    assert not [e for e in _lines(tmp_path) if e["type"] == "cooldown_release_skipped"]


def test_settle_ignore_false_release_logs_skip_not_released(tmp_path):
    mon = _SpyMon(release_ok=False)
    cl, st, pipe = _rig(tmp_path, mon)
    mon.arm(_empty(), landed_at=7.0, peak=207)
    pipe.decide_once()
    assert mon.releases == [7.0]
    types = [e["type"] for e in _lines(tmp_path)]
    assert "cooldown_released" not in types
    skips = [e for e in _lines(tmp_path) if e["type"] == "cooldown_release_skipped"]
    assert skips and skips[0]["reason"] == "stale_emit"


def test_missing_landed_at_skips_as_missing_ref(tmp_path):
    mon = _SpyMon()
    cl, st, pipe = _rig(tmp_path, mon)
    mon.arm(_empty(), landed_at=None, peak=207)
    pipe.decide_once()
    types = [e["type"] for e in _lines(tmp_path)]
    assert "cooldown_released" not in types
    skips = [e for e in _lines(tmp_path) if e["type"] == "cooldown_release_skipped"]
    assert skips and skips[0]["reason"] == "missing_ref"


def test_auto_bounce_does_not_release(tmp_path):
    mon = _SpyMon()
    cl, st, pipe = _rig(tmp_path, mon)
    mon.arm(_empty(), landed_at=7.0, peak=300)   # >= _BOUNCE_PEAK_AUTO, inc=0
    out = pipe.decide_once()
    assert out.get("auto_bounce") is True
    assert mon.releases == []


def test_throw_hold_does_not_release(tmp_path):
    mon = _SpyMon()
    cl, st, pipe = _rig(tmp_path, mon)
    mon.arm(_dart(), landed_at=7.0, peak=628)
    out = pipe.decide_once()
    assert out.get("event") is True
    assert mon.releases == []


def test_throw_no_contact_does_not_release(tmp_path):
    mon = _SpyMon()
    cl, st, pipe = _rig(tmp_path, mon, model=_Model(contact=None))
    mon.arm(_dart(), landed_at=7.0, peak=628)
    out = pipe.decide_once()
    assert out.get("event") is not True
    assert mon.releases == []


def test_residual_pull_clear_does_not_release(tmp_path, monkeypatch):
    from trainer import params as _params
    monkeypatch.setattr(_params, "_CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr(_params, "_CLEAN_BOARD_TRIES", 2)
    calls = {"n": 0}

    def cap():
        calls["n"] += 1
        return _empty() if calls["n"] == 1 else _dart()

    mon = _SpyMon()
    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     submitter=_Sub(), monitor=mon, throw_source=_Model(),
                     batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                               "config": {"rounds": 3}})
    cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                               "config": {"rounds": 3}})
    st = app.state.test_hooks["st"]
    pipe = app.state.test_hooks["pipe"]
    assert st.awaiting_pull is True
    st.ref_frames = _dart()
    mon.arm(_empty(), landed_at=7.0, peak=20)
    out = pipe.decide_once()
    assert out.get("residual_clear") is True
    assert mon.releases == []
    assert "residual_pull_clear" in [e["type"] for e in _lines(tmp_path)]


def test_online_not_my_turn_does_not_release(tmp_path):
    mon = _SpyMon()
    cl, st, pipe = _rig(tmp_path, mon)

    class _Om:
        def live(self): return True
        def allows_scoring(self): return False

    pipe.ctx.match_port = _Om()
    mon.arm(_empty(), landed_at=7.0, peak=300)
    out = pipe.decide_once()
    assert out.get("waiting_turn") is True
    assert mon.releases == []


def test_online_plain_ignore_does_not_release(tmp_path):
    """Opponent-turn IGNORE below _BOUNCE_PEAK_AUTO used to fall
    through and release. Extra looks cannot score; do not spend Pi cycles
    on the opponent's wobble. Intent: no release."""
    mon = _SpyMon()
    cl, st, pipe = _rig(tmp_path, mon)

    class _Om:
        def live(self): return True
        def allows_scoring(self): return False

    pipe.ctx.match_port = _Om()
    mon.arm(_empty(), landed_at=7.0, peak=207)   # tonight's ignore, not bounce_auto
    out = pipe.decide_once()
    assert out.get("event") is not True
    assert out.get("auto_bounce") is not True
    assert mon.releases == []
    types = [e["type"] for e in _lines(tmp_path)]
    assert "cooldown_released" not in types


def test_no_fsm_does_not_log_skip_as_stale_emit(tmp_path):
    """A monitor with no motion FSM must not emit
    cooldown_release_skipped reason=stale_emit — that row is lagged-worker
    evidence for the promote gate. (release_cooldown is part of MonitorPort now; the
    inert MonitorBase answers "no_fsm", which used to be the hook-absent case.)"""
    from trainer.monitor_port import MonitorBase

    class _NoFsm(_SpyMon):
        release_cooldown = MonitorBase.release_cooldown
    mon = _NoFsm()
    cl, st, pipe = _rig(tmp_path, mon)
    mon.arm(_empty(), landed_at=7.0, peak=207)
    pipe.decide_once()
    rows = _lines(tmp_path)
    assert "cooldown_released" not in [e["type"] for e in rows]
    skips = [e for e in rows if e["type"] == "cooldown_release_skipped"]
    assert skips and all(e["reason"] == "no_fsm" for e in skips)


def test_reconcile_ignore_does_not_release(tmp_path, monkeypatch):
    from trainer.pipeline import anchor as pipeline_anchor
    monkeypatch.setattr(pipeline_anchor, "reconcile",
                        lambda *a, **k: _empty())
    mon = _SpyMon()
    cl, st, pipe = _rig(tmp_path, mon)
    # no settle bundle → reconcile path
    out = pipe.decide_once()
    assert out.get("event") is not True
    assert mon.releases == []


def test_timeout_probe_ignore_does_not_release(tmp_path):
    mon = _SpyMon()
    cl, st, pipe = _rig(tmp_path, mon)
    st.disputed = True
    st.disputed_at = time.monotonic() - 120
    pipe.decide_once()
    assert mon.releases == []
    types = [e["type"] for e in _lines(tmp_path)]
    assert "dispute_probe_suppressed" in types or "dispute_timeout" in types


# ---------------------------------------------------------------------------
# DISPUTED settle — online bull-off
# ---------------------------------------------------------------------------
# A lit LED in one camera's corner changed 285 px two seconds after the bull-off dart. The
# visit was full (one dart), so the settle read DISPUTED and kept the 1 s throw cooldown;
# the player's pull fell inside it and raised no episode at all — the dart was lost.
# A full visit cannot score another dart, so the extra look can only be a pull.

def _with_blobs(n: int, extra: bool = False):
    f = np.zeros((720, 1280, 3), np.uint8)
    for i in range(n):
        x = 200 + 160 * i
        cv2.rectangle(f, (x, 300), (x + 40, 420), (200, 200, 200), -1)
    if extra:                                        # not a dart, not a pull: the darts stay
        cv2.rectangle(f, (40, 600), (140, 700), (200, 200, 200), -1)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _full_visit(tmp_path, mon):
    cl, st, pipe = _rig(tmp_path, mon)
    for n in (1, 2, 3):
        mon.arm(_with_blobs(n), landed_at=float(n), peak=600)
        assert pipe.decide_once().get("event") is True
    assert mon.releases == []
    return cl, st, pipe


def test_settle_disputed_releases(tmp_path):
    mon = _SpyMon()
    cl, st, pipe = _full_visit(tmp_path, mon)
    mon.arm(_with_blobs(3, extra=True), landed_at=7.0, peak=52)
    out = pipe.decide_once()
    assert out.get("disputed") is True
    assert mon.releases == [7.0]
    rows = [e for e in _lines(tmp_path) if e["type"] == "cooldown_released"]
    assert len(rows) == 1 and rows[0]["landed_at"] == 7.0
    assert len(st.held) == 3                         # the visit is kept, nothing scored


def test_pull_inside_a_disputed_settles_cooldown_is_seen():
    """The monitor half: a pull that starts and ends within 1 s of the disputed settle."""
    from trainer.motion_fsm import FsmConfig, tick as fsm_tick
    mon = _mon()
    cfg, dt = FsmConfig(), 1 / 30
    now, seq, seen = time.time(), 0, []        # release_cooldown rewinds against the wall clock

    def run(seconds, value, release_at_emit=False):
        nonlocal now, seq
        for _ in range(int(round(seconds / dt))):
            now += dt
            seq += 1
            with mon._lock:
                state = mon._fsm_state.copy()
            state, actions = fsm_tick({0: (value, now, seq)}, state, now, cfg)
            with mon._lock:
                mon._fsm_state = state
            for a in actions:
                if a["type"] == "emit":
                    mon._last_emit_landed_at = a["landed_at"]
                    if release_at_emit:
                        assert mon.release_cooldown(a["landed_at"], keep_s=0.0) is True
                if a["type"] in ("motion_start", "emit"):
                    seen.append(a["type"])

    run(0.2, 52, release_at_emit=True)               # the LED blip
    run(0.4, 0, release_at_emit=True)                # ...settles: DISPUTED, cooldown handed back
    assert seen == ["motion_start", "emit"]
    run(0.1, 0)
    run(0.7, 1500)                                   # the hand pulls the dart
    run(1.0, 0)
    assert seen == ["motion_start", "emit", "motion_start", "emit"]


# ---------------------------------------------------------------------------
# A dart landing DURING the
# ~150 ms window between a fake LED-revert emit and its release_cooldown().
# ---------------------------------------------------------------------------

def test_release_cooldown_rearms_dart_blocked_during_ignore_cooldown():
    """18:27 D4 (motion=89) & 20:09 SI19 (motion=216): dart impacts during the cancelled
    IGNORE cooldown and stops moving before release_cooldown runs. Re-arming must settle
    and emit the dart instead of losing it forever."""
    from trainer.motion_fsm import FsmConfig, tick as fsm_tick

    m = _mon()
    cfg = FsmConfig()
    now = time.time()
    L = now - 0.30
    m._last_emit_landed_at = L
    m._fsm_state = FsmState(phase="idle", last_trigger=now - 0.10, a_run=0)

    # Dart hits at +50 ms (blocked by 1.0 s cooldown -> stays idle, a_run records 216),
    # then stops moving at +100 ms (a_now=0, a_run still 216).
    s, acts = fsm_tick({0: (216, now, 1)}, m._fsm_state, now, cfg)
    assert s.phase == "idle" and s.a_run == 216 and not acts
    s, acts = fsm_tick({0: (0, now + 0.05, 2)}, s, now + 0.05, cfg)
    assert s.phase == "idle" and s.a_run == 216
    m._fsm_state = s

    # Worker finishes inc=0 IGNORE classify and releases cooldown -> must re-arm!
    assert m.release_cooldown(L, keep_s=0.0) is True
    assert m._fsm_state.phase == "moving"
    assert m._fsm_state.apeak == 216
    assert m._fsm_state.low_since > 0.0

    # Advancing settle_s (0.25 s) of quiet emits the dart cleanly.
    t_emit = m._fsm_state.low_since + cfg.settle_s + 0.02
    s2, acts2 = fsm_tick({0: (0, t_emit, 3)}, m._fsm_state, t_emit, cfg)
    assert any(a["type"] == "emit" and a["apeak"] == 216 for a in acts2)
    assert s2.phase == "idle"


def test_motion_latch_preserves_dart_spike_overwritten_during_emit_stall():
    """19:07 D8 (peak_a=0): camera reader publishes 520 during _on_emit's ~130 ms decode
    stall and overwrites back to 0 before _fsm_step runs. The latch must preserve 520."""
    m = _mon()
    now = time.time()
    m._fsm_state = FsmState(phase="idle", last_trigger=now - 5.0)
    with m._lock:
        # Reader frame 1: dart impacts (520); reader frame 2: dart already still (0)
        m._motion_per_cam[0] = (520, now - 0.05, 1)
        m._motion_latch[0] = max(m._motion_latch[0], 520)
        m._motion_per_cam[0] = (0, now, 2)
    m._fsm_step(now)
    assert m._fsm_state.phase == "moving"
    assert m._fsm_state.apeak == 520
    assert m._motion_latch[0] == 0


def test_release_cooldown_same_emit_writeback_race_keeps_rewind():
    """Fast worker calls release_cooldown(L) during _on_emit for THAT SAME emit L:
    _honor_live_release must apply the rewind instead of discarding it."""
    m = _mon()
    L = 10.0
    m._last_emit_landed_at = L
    m._fsm_state = FsmState(phase="moving", last_trigger=5.0)
    assert m.release_cooldown(L, keep_s=0.0) is True
    rewound = m._fsm_state.last_trigger
    new_state = FsmState(phase="idle", last_trigger=200.0, a_run=0)
    m._honor_live_release(new_state, actions=[{"type": "emit", "landed_at": L}], now=200.0)
    assert new_state.last_trigger == rewound
    assert new_state.phase == "idle"


def test_release_cooldown_racing_tick_rearms_in_honor_live_release():
    """_fsm_step sees a=216 during cooldown while release_cooldown(L) runs mid-tick before
    write-back: _honor_live_release must re-arm new_state using new_state.a_run."""
    m = _mon()
    L = 50.0
    now = time.time()
    m._last_emit_landed_at = L
    m._fsm_state = FsmState(phase="idle", last_trigger=now, a_run=0)
    assert m.release_cooldown(L, keep_s=0.0) is True
    assert m._fsm_state.phase == "idle"              # didn't see 216 yet
    new_state = FsmState(phase="idle", last_trigger=now, a_run=216, a_now=0)
    m._honor_live_release(new_state, actions=[], now=now + 0.02)
    assert new_state.phase == "moving"
    assert new_state.apeak == 216


def test_release_cooldown_does_not_rearm_when_quiet_or_suppressed():
    m = _mon()
    L = 70.0
    now = time.time()
    m._last_emit_landed_at = L
    m._fsm_state = FsmState(phase="idle", last_trigger=now, a_run=0)
    assert m.release_cooldown(L, keep_s=0.0) is True
    assert m._fsm_state.phase == "idle"

    # Suppress clears latched motion and blocks re-arming during suppress_until
    m._motion_latch[0] = 300
    m.suppress(2.0)
    assert m._motion_latch[0] == 0
    m._fsm_state.a_run = 300
    assert m.release_cooldown(L, keep_s=0.0) is True
    assert m._fsm_state.phase == "idle"
