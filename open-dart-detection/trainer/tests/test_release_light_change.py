"""A light change after an out-of-turn release must not score as a dart.

An online 3-player match at 14:30:55 UTC:

    +0.00 hold n_held=1 conf 0.979 (the parked dart) out_of_turn_flushed n=1
    +0.14 motion starts (the hold's own dart_landed LED flash)
    +0.59 poll_throw inc 107, inc_cams 107/0/0, peak 108, size_ratio 0.17, verdict throw
    +0.77 step3 MISS, strong_cams 0 -> hold n_held=2 conf 0.0 <- the phantom

A motion hold is protected from its own flash by the FSM cooldown its emit started; a hold
the flush made has no emit behind it. On one board 6 of 24 flushes drew a
settle like this 0.53-0.59 s later (other boards 0 of 30 and 0 of 6); 5 were scored (3 as
auto bounce-outs, 2 as MISS holds), the sixth found a full card. Real darts also land within a second of a
flush (motion 0.01-0.26 s after it), so the guard is the change's SIZE against the
rig's own light floor, not a timer. """
from __future__ import annotations

import cv2

from trainer import params
from trainer.tests.test_pipeline_match_port import _oot_rig
from trainer.tests.test_release_cooldown import _SpyMon, _dart, _lines


def _light(frames, size=40):
    """The parked dart's board plus a small change on cam0 only: the LED flash's footprint."""
    out = {c: f.copy() for c, f in frames.items()}
    cv2.rectangle(out[0], (600, 300), (600 + size, 300 + size), (255, 255, 255), -1)
    return out


def _second_dart(frames):
    """The parked dart's board plus a real dart, seen on all three cameras."""
    out = {c: f.copy() for c, f in frames.items()}
    for c in out:
        cv2.rectangle(out[c], (700, 300), (740, 420), (200, 200, 200), -1)
    return out


def _released(tmp_path):
    """One dart parked out of turn, then played in by the flush at the turn boundary."""
    mon = _SpyMon()
    allows = [False]
    st, pipe, _p = _oot_rig(tmp_path, mon, allows)
    mon.arm(_dart(), landed_at=7.0, peak=300)
    pipe.decide_once()
    assert len(st.pending_out_of_turn) == 1
    allows[0] = True
    pipe.decide_once()
    assert len(st.held) == 1 and st.pending_out_of_turn == []
    return st, pipe, mon


def _rows(tmp_path, kind):
    return [e for e in _lines(tmp_path) if e["type"] == kind]


def test_a_small_light_change_after_the_release_is_not_a_dart(tmp_path):
    st, pipe, mon = _released(tmp_path)
    mon.arm(_light(_dart()), landed_at=9.0, peak=108)
    out = pipe.decide_once()
    throws = _rows(tmp_path, "poll_throw")
    assert throws and throws[-1]["verdict"] == "throw", "the gate itself says THROW"
    assert 35 < throws[-1]["inc"] < 150, throws[-1]["inc"]
    assert throws[-1]["inc_cams"]["1"] == 0 and throws[-1]["inc_cams"]["2"] == 0
    assert len(st.held) == 1, "the LED flash after the release was held as a dart"
    assert out.get("event") is not True
    row = _rows(tmp_path, "release_light_change")
    assert len(row) == 1 and row[0]["via"] == "out_of_turn"
    assert row[0]["inc"] == throws[-1]["inc"] and row[0]["floor"] >= row[0]["inc"]
    assert mon.releases[-1] == 9.0, "the cooldown this settle minted is handed back"


def test_a_light_change_with_a_bounce_peak_is_not_a_bounce_out_either(tmp_path):
    """Three of the five field cases went through the THROW door's auto bounce-out (peaks
    129-288 over _BOUNCE_PEAK), not through the model."""
    st, pipe, mon = _released(tmp_path)
    mon.arm(_light(_dart()), landed_at=9.0, peak=params._BOUNCE_PEAK + 44)
    pipe.decide_once()
    assert len(st.held) == 1
    assert not _rows(tmp_path, "auto_bounce")
    assert len(_rows(tmp_path, "release_light_change")) == 1


def test_a_real_dart_right_after_the_release_still_scores(tmp_path):
    st, pipe, mon = _released(tmp_path)
    mon.arm(_second_dart(_dart()), landed_at=9.0, peak=700)
    pipe.decide_once()
    assert len(st.held) == 2
    assert not _rows(tmp_path, "release_light_change")


def test_a_real_dart_settled_in_the_same_tick_as_the_flush_scores(tmp_path):
    """The flush and dart 2's settle (inc 599) were read in one tick."""
    mon = _SpyMon()
    allows = [False]
    st, pipe, _p = _oot_rig(tmp_path, mon, allows)
    mon.arm(_dart(), landed_at=7.0, peak=300)
    pipe.decide_once()
    allows[0] = True
    mon.arm(_second_dart(_dart()), landed_at=8.0, peak=760)
    pipe.decide_once()
    assert len(st.held) == 2


def test_after_the_window_a_small_change_is_judged_as_before(tmp_path):
    st, pipe, mon = _released(tmp_path)
    st.nonmotion_hold_at -= params._RELEASE_LIGHT_GUARD_S + 0.1
    mon.arm(_light(_dart()), landed_at=9.0, peak=108)
    pipe.decide_once()
    assert len(st.held) == 2, "outside the window nothing changed"
    assert not _rows(tmp_path, "release_light_change")


def test_a_motion_hold_does_not_arm_the_guard(tmp_path):
    """In turn, the FSM cooldown already covers the flash; the guard is for holds made
    outside the motion path only, so a small dart 2 after a motion dart 1 is untouched."""
    mon = _SpyMon()
    allows = [True]
    st, pipe, _p = _oot_rig(tmp_path, mon, allows)
    mon.arm(_dart(), landed_at=7.0, peak=300)
    pipe.decide_once()
    assert len(st.held) == 1
    assert not st.nonmotion_hold_at
    mon.arm(_light(_dart()), landed_at=9.0, peak=108)
    pipe.decide_once()
    assert len(st.held) == 2
    assert not _rows(tmp_path, "release_light_change")


def test_the_guard_is_config():
    assert params._RELEASE_LIGHT_GUARD_S == params._ANCHOR_FLASH_GUARD_S
