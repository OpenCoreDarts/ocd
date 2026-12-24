"""The throw cooldown re-arm: a dart that moved inside the cooldown is read at its edge.

On a live board, 9 of 41 darts landed inside the 1.25 s after the previous dart. 3 were lost,
and 6 were read only because the previous dart's LED flash going OFF (landed + ~2.07 s)
re-triggered the FSM over a board that already held them (the "flash-off rescue").

The rule (DT_COOLDOWN_REARM, default on): while idle inside a cooldown, a tick at or over the trigger
is remembered (it is a separate burst: the emit already waited settle_s of quiet). At the cooldown's
edge, if the board is quiet by then, the FSM re-arms into `moving` and settles as usual; the emit is
marked `rearm`, so the decide path reads it through the normal gate with two extra guards: a change
under the rig's light floor is light (release_light_change via=cooldown_rearm), and an IGNORE never
auto-records a bounce-out. The cooldown itself still blocks every episode for its full second.

The decision logs hold no per-tick motion, so the field shapes are rebuilt from the
session's numbers (episode peaks 188-617, own peaks 55-90, flash-off at +2.01-2.18 s).
"""
from __future__ import annotations

import time

import cv2
import pytest

from trainer import params
from trainer.motion_fsm import FsmConfig, FsmState, tick
from trainer.tests.test_release_cooldown import _SpyMon, _dart, _empty, _lines, _mon, _rig

DT = 0.05
ON = FsmConfig(cooldown_rearm=True)
OFF = FsmConfig(cooldown_rearm=False)


def run(truth, t_end, cfg, *, on_emit=None):
    """Tick the pure FSM on a 20 Hz fake clock; three cameras publish truth(t) on every tick.
    Returns the emit / motion_start / cooldown_rearm actions, each stamped with its tick time."""
    state = FsmState()
    out: list[dict] = []
    k = 0
    while True:
        t = round(k * DT, 6)
        if t > t_end + 1e-9:
            break
        v = int(truth(t))
        pub = {c: (v, t, k + 1) for c in (0, 1, 2)}
        state, actions = tick(pub, state, t, cfg, post_land_ok=True)
        for a in actions:
            if a["type"] in ("emit", "motion_start", "cooldown_rearm"):
                out.append({"t": t, **a})
            if a["type"] == "emit" and on_emit is not None:
                on_emit(state, t)
        k += 1
    return out


def bursts(*spans):
    """truth(t) from (start, end, value) spans; overlapping spans take the max."""
    def f(t):
        return max([v for (a, b, v) in spans if a <= t < b] or [0])
    return f


def emits(acts):
    return [a for a in acts if a["type"] == "emit"]


# dart 1: moving 1.00-1.10, quiet from 1.10 (landed), emitted at 1.35 -> cooldown edge after 2.35
L1 = 1.10
DART1 = (1.00, 1.10, 300)


# ---- the pure FSM -------------------------------------------------------------------------------


def test_a_dart_landing_1_05_s_after_the_previous_is_read_at_the_cooldown_edge():
    truth = bursts(DART1, (L1 + 1.05, L1 + 1.17, 400))
    off = emits(run(truth, 5.0, OFF))
    assert len(off) == 1, "today: wholly inside the cooldown, never read"
    acts = run(truth, 5.0, ON)
    e = emits(acts)
    assert len(e) == 2
    assert e[1]["rearm"] is not None and e[1]["apeak"] == 400
    assert e[1]["rearm"]["blocked_at"] == pytest.approx(L1 + 1.05, abs=DT)
    assert e[1]["t"] < L1 + 1.9, "read before the flash-off (landed + ~2.07), not by it"
    rearm = [a for a in acts if a["type"] == "cooldown_rearm"]
    assert len(rearm) == 1 and rearm[0]["ts"] == e[1]["rearm"]["blocked_at"]
    assert e[0].get("rearm") is None


def test_the_previous_darts_wobble_inside_the_cooldown_does_not_rearm():
    """Wobble and the flash coming on peak at 15-38 on a board: under the 40 trigger."""
    for at in (0.3, 0.5, 0.8):
        truth = bursts(DART1, (1.35 + at, 1.35 + at + 0.2, 38))
        assert len(emits(run(truth, 5.0, ON))) == 1


def test_a_burst_still_moving_at_the_edge_is_one_ordinary_episode_not_two():
    truth = bursts(DART1, (1.35 + 0.6, 1.35 + 1.25, 300))
    e = emits(run(truth, 5.0, ON))
    assert len(e) == 2
    assert e[1].get("rearm") is None, "the ordinary trigger caught it at the edge"
    assert len(emits(run(truth, 5.0, OFF))) == 2


def test_motion_inside_a_suppress_never_rearms():
    """The pull's blind window governs alone: nothing seen under it is remembered."""
    def suppress(state, t):
        state.suppress_until = t + 0.8
    truth = bursts(DART1, (1.35 + 0.3, 1.35 + 0.5, 900))
    assert len(emits(run(truth, 5.0, ON, on_emit=suppress))) == 1


def test_the_rearm_is_off_by_config():
    truth = bursts(DART1, (L1 + 1.05, L1 + 1.17, 400))
    assert len(emits(run(truth, 5.0, FsmConfig()))) == 1, "the pure FSM default stays today's"
    assert params.COOLDOWN_REARM is True, "the trainer default is on (DT_COOLDOWN_REARM=0 restores)"


# ---- the six flash-off rescues of the 0.11.104 session, end to end -------------------------

# (episode peak = the silent dart's flight, own peak = the flash-off step, gap = flash-off - landed)
RESCUES = [(188, 90, 2.18), (617, 77, 2.08), (442, 78, 2.07),
           (237, 77, 2.08), (362, 67, 2.07), (203, 55, 2.01)]


def _second_dart(frames):
    out = {c: f.copy() for c, f in frames.items()}
    for c in out:
        cv2.rectangle(out[c], (700, 300), (740, 420), (200, 200, 200), -1)
    return out


def _light(frames, size=40):
    """A small change on cam0 only: the footprint of the LED strip's light step."""
    out = {c: f.copy() for c, f in frames.items()}
    cv2.rectangle(out[0], (600, 300), (600 + size, 300 + size), (255, 255, 255), -1)
    return out


def _rescue_truth(peak_a, own, gap):
    # dart 2 lands at landed + 1.0 s (the session's real cadence), then the flash goes off
    return bursts(DART1, (L1 + 1.0, L1 + 1.12, peak_a), (L1 + gap, L1 + gap + 0.15, own))


@pytest.mark.parametrize("peak_a,own,gap", RESCUES)
def test_flash_off_rescue_shapes_are_now_read_by_the_rearm(peak_a, own, gap):
    truth = _rescue_truth(peak_a, own, gap)
    today = emits(run(truth, 6.0, OFF))
    assert len(today) == 2 and today[1]["apeak"] == own, "today: only the flash-off reads dart 2"
    e = emits(run(truth, 6.0, ON))
    assert e[1]["rearm"] is not None and e[1]["apeak"] == peak_a
    assert e[1]["t"] < L1 + gap, "dart 2 is read before the flash goes off"


def _arm(mon, frames, *, landed_at, peak, rearm=None):
    """_SpyMon.arm plus the emit bundle's `rearm` record (what monitor._emit adds)."""
    mon.arm(frames, landed_at=landed_at, peak=peak)
    b = mon._bundle
    assert b is not None
    if rearm:
        b["rearm"] = rearm


def _feed(tmp_path, acts, boards):
    """The FSM's emits, in order, through the real decide path (one bundle per emit)."""
    mon = _SpyMon()
    _cl, st, pipe = _rig(tmp_path, mon)
    for a, board in zip(emits(acts), boards):
        _arm(mon, board, landed_at=a["landed_at"], peak=a["apeak"], rearm=a.get("rearm"))
        pipe.decide_once()
    return st, mon


@pytest.mark.parametrize("peak_a,own,gap", RESCUES)
def test_flash_off_rescue_shapes_hold_exactly_two_darts(tmp_path, peak_a, own, gap):
    """Through the following light step: dart 1, dart 2 at the edge, then the flash-off (now inside
    dart 2's cooldown, so a re-armed read of a light change) is not a third dart."""
    d1 = _dart()
    d2 = _second_dart(d1)
    acts = run(_rescue_truth(peak_a, own, gap), 6.0, ON)
    assert len(emits(acts)) == 3, [(a["t"], a["apeak"]) for a in emits(acts)]
    st, mon = _feed(tmp_path, acts, [d1, d2, _light(d2)])
    assert len(st.held) == 2
    rows = [r for r in _lines(tmp_path) if r["type"] == "release_light_change"]
    assert len(rows) == 1 and rows[0]["via"] == "cooldown_rearm"
    assert len([r for r in _lines(tmp_path) if r["type"] == "cooldown_rearm"]) == 2


def test_with_the_rearm_off_the_flash_off_still_rescues_as_today(tmp_path):
    peak_a, own, gap = RESCUES[0]
    acts = run(_rescue_truth(peak_a, own, gap), 6.0, OFF)
    d1 = _dart()
    st, _mon = _feed(tmp_path, acts, [d1, _light(_second_dart(d1))])
    assert len(st.held) == 2
    assert not [r for r in _lines(tmp_path) if r["type"] == "cooldown_rearm"]


# ---- the decide path for a re-armed settle -------------------------------------------------------

REARM = {"blocked_at": 5.2, "blocked_peak": 442, "edge_at": 6.1}


def _one_dart(tmp_path):
    mon = _SpyMon()
    _cl, st, pipe = _rig(tmp_path, mon)
    mon.arm(_dart(), landed_at=4.0, peak=300)
    pipe.decide_once()
    assert len(st.held) == 1
    return st, pipe, mon


def _rearmed(mon, frames, landed_at=6.1, peak=442):
    _arm(mon, frames, landed_at=landed_at, peak=peak, rearm=dict(REARM))


def test_a_rearmed_read_of_a_real_dart_holds_it(tmp_path):
    st, pipe, mon = _one_dart(tmp_path)
    _rearmed(mon, _second_dart(_dart()))
    pipe.decide_once()
    assert len(st.held) == 2
    row = [r for r in _lines(tmp_path) if r["type"] == "cooldown_rearm"]
    assert len(row) == 1 and row[0]["blocked_peak"] == 442 and row[0]["landed_at"] == 6.1


def test_a_rearmed_read_of_the_previous_dart_again_is_not_a_second_dart(tmp_path):
    """Wobble over the trigger: the board still shows dart 1 only (no double read)."""
    st, pipe, mon = _one_dart(tmp_path)
    _rearmed(mon, _dart(), peak=60)
    pipe.decide_once()
    assert len(st.held) == 1
    assert mon.releases[-1] == 6.1, "an IGNORE hands its cooldown back as always"


def test_a_rearmed_read_of_a_light_change_is_not_a_dart(tmp_path):
    """The dart's own flash coming on over the trigger inside the cooldown."""
    st, pipe, mon = _one_dart(tmp_path)
    _rearmed(mon, _light(_dart()), peak=60)
    pipe.decide_once()
    assert len(st.held) == 1
    row = [r for r in _lines(tmp_path) if r["type"] == "release_light_change"]
    assert len(row) == 1 and row[0]["via"] == "cooldown_rearm"
    assert mon.releases[-1] == 6.1


def test_a_rearmed_read_with_no_change_never_records_a_bounce_out(tmp_path):
    """An arm between throws peaks 442 inside the cooldown; read at the edge it finds nothing.
    Unmarked, a peak over _BOUNCE_PEAK_AUTO with no change is an auto bounce-out."""
    st, pipe, mon = _one_dart(tmp_path)
    _rearmed(mon, _dart(), peak=442)
    assert 442 >= params._BOUNCE_PEAK_AUTO
    pipe.decide_once()
    assert len(st.held) == 1
    assert not [r for r in _lines(tmp_path) if r["type"] == "auto_bounce"]
    lock = [r for r in _lines(tmp_path) if r["type"] == "bounce_lockout"]
    assert lock and lock[-1]["via"] == "cooldown_rearm"


def test_an_unmarked_read_keeps_todays_bounce_out(tmp_path):
    st, pipe, mon = _one_dart(tmp_path)
    mon.arm(_dart(), landed_at=6.1, peak=442)
    pipe.decide_once()
    assert len(st.held) == 2, "control: the same read without the mark is today's auto bounce-out"


# ---- the monitor host ----------------------------------------------------------------------------


def test_the_monitor_takes_the_switch_from_params(monkeypatch):
    assert _mon()._fsm_config().cooldown_rearm is True
    monkeypatch.setattr(params, "COOLDOWN_REARM", False)
    assert _mon()._fsm_config().cooldown_rearm is False


def test_the_rearm_dates_the_throw_by_the_blocked_burst_and_marks_the_bundle():
    m = _mon()
    m._on_cooldown_rearm({"type": "cooldown_rearm", "ts": 5.2, "peak": 442, "at": 6.1}, {})
    assert m._motion_started_at == 5.2
    m._emit(_empty(), flight=None, peak=442, landed_at=6.1, motion_at=5.2, rearm=dict(REARM))
    b = m.poll_event_bundle()
    assert b["rearm"] == REARM and b["motion_at"] == 5.2


def test_suppress_and_release_forget_a_blocked_burst():
    m = _mon()
    now = time.time()
    m._fsm_state = FsmState(phase="idle", last_trigger=now, blocked_at=now, blocked_peak=500,
                            blocked_npeak=12.5)
    m.suppress(0.6)
    assert m._fsm_state.blocked_at == 0.0 and m._fsm_state.blocked_peak == 0
    m._fsm_state.blocked_at, m._fsm_state.blocked_peak = now, 500
    m._last_emit_landed_at = 3.0
    assert m.release_cooldown(3.0, keep_s=0.0) is True
    assert m._fsm_state.blocked_at == 0.0


def test_a_racing_tick_cannot_bring_a_suppressed_blocked_burst_back():
    m = _mon()
    now = time.time()
    m.suppress(0.6)
    new = FsmState(phase="idle", last_trigger=now, blocked_at=now, blocked_peak=500,
                   blocked_npeak=12.5)
    m._honor_live_suppress(new, [], now)
    assert new.blocked_at == 0.0 and new.blocked_peak == 0
