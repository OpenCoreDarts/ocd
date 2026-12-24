"""The board's own LED flash going OFF is not a dart.

Every dart's hold publishes dart_landed; the LED sidecar lights a full-bright flash for
DT_LED_FLASH_S (1.5 s) and then reverts. After a visit's last dart that revert shows as a small
settle at landed + 2.06-2.07 s, on cam0 only, peak 40-64: 7 such `ignore`s in the post-calibration
window, 5 in the fast session before it. Once it read inc 58 (inc_cams 58/0/0), content did not
fall, so phantom_one_cam did not apply, the gate said THROW and Step 3 served a no-position MISS
into the visit's free slot, and two later corrections had to absorb it.

The guard keys on the board's own flash clock (st.verdict_flash_at + DT_LED_FLASH_S) and on the
change's SHAPE, never on time alone: real darts land in that window all the time (dart-to-dart
gaps of 1.27-2.1 s), so a settle is light only when it is under the rig's light floor
(multi_dart.drift_floor), seen by one camera (every other under _PHANTOM_OTHER_MAX) and moved
little (peak under _PHANTOM_PEAK_MAX).

"""
from __future__ import annotations

import cv2

from trainer import params
from trainer.tests.test_pull_judge_empty import A, B, D, _Rig, _scene


def _flash_off(frames, cams=(0,), size=32):
    out = {c: f.copy() for c, f in frames.items()}
    for c in cams:
        cv2.rectangle(out[c], (900, 100), (900 + size, 100 + size), (255, 255, 255), -1)
    return out


def _two_darts(tmp_path, monkeypatch):
    rig = _Rig(tmp_path, monkeypatch, level=0)
    rig.settle(_scene(A))
    rig.settle(_scene(A, B))
    assert len(rig.st.held) == 2
    assert rig.st.verdict_flash_at > 0
    return rig


def _at_flash(rig, frames, after_s, peak=64):
    rig.mon.arm(frames, rig.st.verdict_flash_at + after_s, peak)
    return rig.pipe.decide_once()


def test_the_flash_going_off_is_not_a_dart(tmp_path, monkeypatch):
    rig = _two_darts(tmp_path, monkeypatch)
    _at_flash(rig, _flash_off(_scene(A, B)), params._LED_FLASH_S + 0.2)
    throws = rig.rows("poll_throw")
    assert throws[-1]["verdict"] == "throw", "the gate itself says THROW"
    assert params._THROW_THRESH < throws[-1]["inc"] < 150
    assert len(rig.st.held) == 2, "the flash going off was held as dart 3"
    row = rig.rows("flash_off_change")
    assert len(row) == 1 and row[0]["inc"] == throws[-1]["inc"]
    assert row[0]["since_flash_s"] == round(params._LED_FLASH_S + 0.2, 3)


def test_a_real_dart_at_the_flash_off_still_scores(tmp_path, monkeypatch):
    rig = _two_darts(tmp_path, monkeypatch)
    _at_flash(rig, _scene(A, B, D), params._LED_FLASH_S + 0.2, peak=600)
    assert len(rig.st.held) == 3
    assert not rig.rows("flash_off_change")


def test_a_small_dart_seen_by_two_cameras_still_scores(tmp_path, monkeypatch):
    rig = _two_darts(tmp_path, monkeypatch)
    _at_flash(rig, _flash_off(_scene(A, B), cams=(0, 1)), params._LED_FLASH_S + 0.2)
    assert len(rig.st.held) == 3
    assert not rig.rows("flash_off_change")


def test_a_small_change_with_a_flight_peak_still_scores(tmp_path, monkeypatch):
    rig = _two_darts(tmp_path, monkeypatch)
    _at_flash(rig, _flash_off(_scene(A, B)), params._LED_FLASH_S + 0.2, peak=params._PHANTOM_PEAK_MAX + 100)
    assert len(rig.st.held) == 3
    assert not rig.rows("flash_off_change")


def test_outside_the_flash_off_window_nothing_changes(tmp_path, monkeypatch):
    rig = _two_darts(tmp_path, monkeypatch)
    _at_flash(rig, _flash_off(_scene(A, B)), params._LED_FLASH_S + params._FLASH_OFF_GUARD_S + 0.3)
    assert len(rig.st.held) == 3
    assert not rig.rows("flash_off_change")


def test_the_guard_is_a_per_rig_setting(tmp_path, monkeypatch):
    monkeypatch.setattr(params, "_FLASH_OFF_GUARD_S", 0.0)
    rig = _two_darts(tmp_path, monkeypatch)
    _at_flash(rig, _flash_off(_scene(A, B)), params._LED_FLASH_S + 0.2)
    assert len(rig.st.held) == 3


def test_the_flash_length_is_the_led_sidecars():
    assert params._ANCHOR_FLASH_GUARD_S == params._LED_FLASH_S + 0.3
