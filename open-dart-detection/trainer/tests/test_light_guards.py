"""Two light guards: the verdict flash while it is lit, and a lamp change on an empty board.

While the flash is lit the cooldown's edge can re-read the board. A strip that lights a spot
beside the board on one camera reads over the light floor and was held as a miss with no
position. Real darts in that window are seen by more than one camera, or move with a flight
peak, and must still score. A bounce-out with a high peak must stay a bounce-out.

A room lamp switched off on an empty board changes every camera. The settle is an obstruction
and is dropped, but the bright empty reference stays, so the next dart and the pull are
misread. When the board judge still reads the playing area empty, the dark picture becomes
the new empty reference once the board is still.
"""
from __future__ import annotations

import time

import cv2
import numpy as np
import pytest

from trainer import frames_io
from trainer import params
from trainer.monitor import board_change, board_change_per_cam
from trainer.monitor_port import MonitorBase
from trainer.pipeline import decide as pipeline_decide
from trainer.server import create_app
from trainer.tests._clock import FakeClock
from trainer.tests.test_pull_judge_empty import A, B, C, D, H, _Rig, _scene
from trainer.throw_source import Proposal


# Rectangle sizes that land on these 320x180 counts against a two-dart board (see the
# assertions on the measured cams in each test). The measured counts are in the table test.
_FLASH_A = (25, 121)     # ~213 px on one camera
_FLASH_B = (33, 105)     # 239 px
_FLASH_C = (53, 65)      # 234 px
_DART_HI = (17, 113)     # ~141 px
_DART_HI2 = (21, 117)    # ~176 px
_CAM_26 = (9, 37)
_CAM_11 = (9, 17)
_CAM_12 = (13, 13)
_BOUNCE = (13, 37)       # 36 px
_MEDIAN = (29, 125)      # ~252 px


def _paint(frames, sizes, origin=(880, 80)):
    """Paint a white rectangle per camera: sizes is {cam: (w, h)}."""
    out = {c: f.copy() for c, f in frames.items()}
    x0, y0 = origin
    for c, (w, h) in sizes.items():
        cv2.rectangle(out[c], (x0, y0), (x0 + w, y0 + h), (255, 255, 255), -1)
    return out


def _cams(after, before):
    return {int(k): int(v) for k, v in board_change_per_cam(after, before).items()}


def _two_darts(tmp_path, monkeypatch):
    rig = _Rig(tmp_path, monkeypatch, level=0)
    rig.settle(_scene(A))
    rig.settle(_scene(A, B))
    assert len(rig.st.held) == 2
    assert rig.st.verdict_flash_at > 0
    return rig


def _at_flash(rig, frames, after_s, peak):
    rig.mon.arm(frames, rig.st.verdict_flash_at + after_s, peak)
    return rig.pipe.decide_once()


# ---- flash_shape, on the measured numbers -------------------------------------------------------

@pytest.mark.parametrize("inc,cams,peak,median,want", [
    (210, {0: 210, 1: 0, 2: 0}, 223, None, True),
    (239, {0: 239, 1: 0, 2: 0}, 107, None, True),
    (234, {0: 234, 1: 0, 2: 0}, 153, None, True),
    (144, {0: 144, 1: 26, 2: 10}, 151, None, False),
    (179, {0: 179, 1: 26, 2: 13}, 289, None, False),
    (36, {0: 36, 1: 0, 2: 0}, 1070, None, False),
    (210, {0: 210, 1: 0}, 223, None, False),
    (None, {0: 210, 1: 0, 2: 0}, 223, None, False),
    (210, None, 223, None, False),
    (210, {0: 210, 1: 0, 2: 0}, None, None, False),
    (400, {0: 400, 1: 0, 2: 0}, 100, None, False),
    (399, {0: 399, 1: 0, 2: 0}, 100, None, True),
    (250, {0: 250, 1: 0, 2: 0}, 100, 250.0, False),
    (249, {0: 249, 1: 0, 2: 0}, 100, 250.0, True),
])
def test_flash_shape_on_the_measured_numbers(inc, cams, peak, median, want):
    assert pipeline_decide.flash_shape(inc, cams, peak, median) is want


def test_flash_shape_is_off_when_the_other_camera_cap_is_zero(monkeypatch):
    monkeypatch.setattr(params, "_FLASH_OTHER_MAX", 0.0)
    assert pipeline_decide.flash_shape(210, {0: 210, 1: 0, 2: 0}, 223, None) is False


# ---- A: the flash while it is lit ---------------------------------------------------------------

@pytest.mark.parametrize("size,peak", [
    (_FLASH_A, 223),
    (_FLASH_B, 107),
    (_FLASH_C, 153),
])
def test_a_one_camera_flash_in_the_window_is_not_held(tmp_path, monkeypatch, size, peak):
    rig = _two_darts(tmp_path, monkeypatch)
    before = _scene(A, B)
    flash = _paint(before, {0: size})
    cams = _cams(flash, before)
    assert cams[1] == 0 and cams[2] == 0
    assert params._REF_ADOPT_MAX < cams[0] < params._FLASH_ONE_CAM_MAX
    assert peak <= params._FLASH_PEAK_RATIO * cams[0]
    _at_flash(rig, flash, 0.88, peak)
    throws = rig.rows("poll_throw")
    assert throws[-1]["verdict"] == "throw"
    assert len(rig.st.held) == 2, "the flash was held as dart 3"
    row = rig.rows("flash_on_change")
    assert len(row) == 1 and row[0]["inc"] == throws[-1]["inc"]
    rig.settle(_scene(A, B, D))
    assert len(rig.st.held) == 3, "the next real dart must still score"


@pytest.mark.parametrize("hi,c2,peak", [
    (_DART_HI, _CAM_11, 151),
    (_DART_HI2, _CAM_12, 289),
])
def test_a_real_dart_seen_by_three_cameras_in_the_flash_window_is_held(
        tmp_path, monkeypatch, hi, c2, peak):
    rig = _two_darts(tmp_path, monkeypatch)
    before = _scene(A, B)
    dart = _paint(before, {0: hi, 1: _CAM_26, 2: c2})
    cams = _cams(dart, before)
    assert cams[1] >= params._FLASH_OTHER_MAX
    _at_flash(rig, dart, 0.88, peak)
    assert len(rig.st.held) == 3
    assert not rig.rows("flash_on_change")


def test_a_bounce_out_in_the_flash_window_stays_a_bounce_out(tmp_path, monkeypatch):
    rig = _two_darts(tmp_path, monkeypatch)
    before = _scene(A, B)
    bounce = _paint(before, {0: _BOUNCE})
    cams = _cams(bounce, before)
    assert cams[0] == 36 and cams[1] == 0 and cams[2] == 0
    _at_flash(rig, bounce, 1.48, 1070)
    assert len(rig.st.held) == 3
    assert rig.st.held[-1].get("bounce") is True
    assert rig.rows("auto_bounce")
    assert not rig.rows("flash_on_change")


def test_a_one_camera_change_as_big_as_the_median_dart_is_held(tmp_path, monkeypatch):
    from trainer.multi_dart import SizeTrack
    rig = _two_darts(tmp_path, monkeypatch)
    track = SizeTrack()
    for _ in range(SizeTrack.MIN_N):
        track.add(250)
    rig.st.dart_sizes = track
    before = _scene(A, B)
    flash = _paint(before, {0: _MEDIAN})
    cams = _cams(flash, before)
    assert cams[0] >= 250
    _at_flash(rig, flash, 0.88, 107)
    assert len(rig.st.held) == 3
    assert not rig.rows("flash_on_change")


def test_the_same_shape_outside_the_flash_window_is_held(tmp_path, monkeypatch):
    rig = _two_darts(tmp_path, monkeypatch)
    before = _scene(A, B)
    flash = _paint(before, {0: _FLASH_B})
    # 1.6 s is past the lit flash; peak 223 is over the flash-off peak limit
    _at_flash(rig, flash, 1.6, 223)
    assert len(rig.st.held) == 3
    assert not rig.rows("flash_on_change")
    assert not rig.rows("flash_off_change")


def test_the_same_shape_with_no_earlier_verdict_is_held(tmp_path, monkeypatch):
    rig = _Rig(tmp_path, monkeypatch, level=0)
    assert not rig.st.verdict_flash_at
    empty = _scene()
    flash = _paint(empty, {0: _FLASH_B})
    rig.mon.arm(flash, 10.0, 107)
    rig.pipe.decide_once()
    assert len(rig.st.held) == 1
    assert not rig.rows("flash_on_change")


def test_a_change_on_two_cameras_only_is_held(tmp_path, monkeypatch):
    rig = _two_darts(tmp_path, monkeypatch)
    before = _scene(A, B)
    flash = _paint(before, {0: _FLASH_B})
    two = {0: flash[0], 1: flash[1]}
    _at_flash(rig, two, 0.88, 107)
    assert len(rig.st.held) == 3
    assert not rig.rows("flash_on_change")


def test_the_flash_on_rule_is_off_when_the_other_camera_cap_is_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(params, "_FLASH_OTHER_MAX", 0.0)
    rig = _two_darts(tmp_path, monkeypatch)
    before = _scene(A, B)
    flash = _paint(before, {0: _FLASH_B})
    _at_flash(rig, flash, 0.88, 107)
    assert len(rig.st.held) == 3
    assert not rig.rows("flash_on_change")


def test_the_flash_going_off_at_239_px_on_one_camera_is_not_held(tmp_path, monkeypatch):
    rig = _two_darts(tmp_path, monkeypatch)
    before = _scene(A, B)
    flash = _paint(before, {0: _FLASH_B})
    cams = _cams(flash, before)
    assert cams[0] == 239
    _at_flash(rig, flash, params._LED_FLASH_S + 0.2, 64)
    assert len(rig.st.held) == 2
    assert rig.rows("flash_off_change")
    assert not rig.rows("flash_on_change")


# ---- B: the lamp on an empty board --------------------------------------------------------------

def _geom():
    return {0: H, 1: H, 2: H}, None, 0.0


def _dark(frames, fill=80):
    """Darken the surround; the playing disc stays as it was."""
    out = {c: f.copy() for c, f in frames.items()}
    mask = np.ones((720, 1280), np.uint8)
    cv2.circle(mask, (640, 360), 360, 0, -1)
    for c in out:
        out[c][mask == 1] = fill
    return out


def _arm(frames):
    out = {c: f.copy() for c, f in frames.items()}
    for c in out:
        cv2.rectangle(out[c], (500, 100), (1100, 700), (90, 60, 40), -1)
    return out


def _darts_on(base, *darts):
    out = {c: f.copy() for c, f in base.items()}
    for c in out:
        for x0, y0, x1, y1 in darts:
            cv2.rectangle(out[c], (x0, y0), (x1, y1), (20, 20, 20), -1)
    return out


class _LampMon(MonitorBase):
    motion = 0
    last_peak = 0
    peak_since_ref = 0

    def __init__(self, initial):
        self.board_now = initial
        self.pending = None
        self.spec = None

    def recent_board(self):
        return self.board_now

    def snapshot(self):
        return self.board_now

    def spec_frames(self):
        return self.spec

    def land(self, frames, peak=900, landed_at=None):
        self.board_now = frames
        self.peak_since_ref = max(int(self.peak_since_ref or 0), peak)
        self.pending = {"frames": frames, "flight": None, "peak": peak,
                        "landed_at": landed_at}

    def poll_event_bundle(self):
        b, self.pending = self.pending, None
        return b

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def reset_peak(self):
        self.peak_since_ref = 0


class _LampModel:
    source = "model"

    def __init__(self, geometry=True):
        self.no_position = False
        self._geometry = geometry

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 80.0}, source="model",
                        confidence=0.19 if self.no_position else 0.9,
                        no_position=self.no_position)

    def geometry_for_shadow(self):
        return _geom() if self._geometry else None


class _LampRig:
    def __init__(self, tmp_path, monkeypatch, geometry=True):
        monkeypatch.setenv("DT_STEP3", "off")
        monkeypatch.setattr(params, "BOARD_JUDGE", 1, raising=False)
        monkeypatch.setattr(params, "GEOM_SHADOW", 0, raising=False)
        monkeypatch.setattr(params, "_TAKEOUT_MIN_AFTER_HOLD_S", 0.0)
        monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 0.0, raising=False)
        self.tmp_path = tmp_path
        self.clock = FakeClock(monkeypatch)
        bright = _scene()
        self.mon = _LampMon(bright)
        self.model = _LampModel(geometry=geometry)
        app = create_app(str(tmp_path), capture_fn=lambda: self.mon.board_now, ts_fn=lambda: "1",
                         throw_source=self.model, monitor=self.mon, batch_review=True)
        from fastapi.testclient import TestClient
        self.cl = TestClient(app)
        r = self.cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 5},
                                            "player": "Ann"})
        assert r.status_code == 200, r.text
        hooks = self.cl.app.state.test_hooks
        self.pipe, self.st = hooks["pipe"], hooks["st"]
        self.clock.advance(2.0)
        self.pipe.decide_once()
        assert self.st.seat_anchor_pending is None
        self.bright = self.st.ref_frames

    def settle(self, frames, peak=900):
        self.mon.land(frames, peak=peak)
        return self.pipe.decide_once()

    def tick(self):
        return self.pipe.decide_once()

    def rows(self, kind):
        import json
        rows = []
        for p in sorted(self.tmp_path.glob("events-*.jsonl")):
            rows += [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
        return [r for r in rows if r["type"] == kind]


def _lamp_off(rig):
    dark = _dark(_scene())
    assert board_change(dark, _scene()) >= params._OCCLUSION_INC
    rig.model.no_position = True
    out = rig.settle(dark, peak=200)
    assert out.get("occlusion") is True
    rig.model.no_position = False
    return dark


def _wait_adopt(rig, frames):
    rig.mon.board_now = frames
    rig.mon.motion = 0
    rig.tick()
    rig.clock.advance(params.LIGHT_REF_QUIET_S)
    rig.tick()
    rig.clock.advance(params.LIGHT_REF_LOOK_S)
    rig.tick()


def _stored_cam0(round_dir, name="reference"):
    cam, _ = frames_io.read_cam_verified(str(round_dir / name), 0)
    return cam


def test_a_lamp_switched_off_on_an_empty_board_is_adopted_and_the_visit_plays(
        tmp_path, monkeypatch):
    rig = _LampRig(tmp_path, monkeypatch)
    dark = _lamp_off(rig)
    _wait_adopt(rig, dark)
    assert rig.rows("light_ref_adopt"), "the dark empty picture was not adopted"
    assert rig.st.ref_frames is dark or board_change(rig.st.ref_frames, dark) < params._EMPTY_THRESH
    assert board_change(rig.st.empty_anchor, dark) < params._EMPTY_THRESH
    stored = _stored_cam0(rig.st.round_dir)
    first = _stored_cam0(rig.st.round_dir, "reference.first")
    assert int(stored[10, 10, 0]) == 80
    assert int(first[10, 10, 0]) == 200
    for board in (_darts_on(dark, A), _darts_on(dark, A, B), _darts_on(dark, A, B, C)):
        out = rig.settle(board, peak=700)
        assert out.get("event") is True, out
        assert not out.get("auto_bounce")
    assert len(rig.st.held) == 3
    assert not any(h.get("bounce") for h in rig.st.held)
    rig.clock.advance(params._TAKEOUT_MIN_AFTER_HOLD_S + 0.1)
    out = rig.settle(dark, peak=700)
    assert out.get("takeout") is True, out
    assert not rig.st.disputed
    assert rig.rows("takeout")


def test_an_arm_over_the_playing_area_is_never_adopted(tmp_path, monkeypatch):
    rig = _LampRig(tmp_path, monkeypatch)
    rig.model.no_position = True
    out = rig.settle(_arm(_scene()), peak=200)
    assert out.get("occlusion") is True
    ref = rig.st.ref_frames
    _wait_adopt(rig, _arm(_scene()))
    assert rig.st.ref_frames is ref
    assert not rig.rows("light_ref_adopt")


def test_a_judge_that_cannot_answer_never_adopts(tmp_path, monkeypatch):
    rig = _LampRig(tmp_path, monkeypatch, geometry=False)
    dark = _dark(_scene())
    rig.model.no_position = True
    out = rig.settle(dark, peak=200)
    assert out.get("occlusion") is True
    ref = rig.st.ref_frames
    _wait_adopt(rig, dark)
    assert rig.st.ref_frames is ref
    assert not rig.rows("light_ref_adopt")


def test_a_dart_thrown_before_the_second_look_is_never_adopted(tmp_path, monkeypatch):
    rig = _LampRig(tmp_path, monkeypatch)
    dark = _lamp_off(rig)
    rig.mon.board_now = dark
    rig.tick()
    rig.clock.advance(params.LIGHT_REF_QUIET_S)
    rig.tick()                                  # first look
    dart = _darts_on(dark, A)
    rig.settle(dart, peak=700)
    rig.clock.advance(params.LIGHT_REF_LOOK_S)
    rig.tick()
    assert not rig.rows("light_ref_adopt")
    assert board_change(rig.st.empty_anchor, _scene()) < params._EMPTY_THRESH


def test_motion_between_looks_starts_the_looks_over(tmp_path, monkeypatch):
    rig = _LampRig(tmp_path, monkeypatch)
    dark = _lamp_off(rig)
    rig.mon.board_now = dark
    rig.tick()
    rig.clock.advance(params.LIGHT_REF_QUIET_S)
    rig.tick()                                  # first look
    rig.mon.motion = params.RECONCILE_QUIET_PX + 10
    rig.tick()
    rig.mon.motion = 0
    rig.clock.advance(params.LIGHT_REF_LOOK_S)
    rig.tick()                                  # quiet restarted; not yet two looks
    assert not rig.rows("light_ref_adopt")


def test_a_change_that_goes_away_again_is_not_adopted(tmp_path, monkeypatch):
    rig = _LampRig(tmp_path, monkeypatch)
    _lamp_off(rig)
    rig.mon.board_now = _scene()                # the lamp is back on
    rig.mon.motion = 0
    rig.tick()
    rig.clock.advance(params.LIGHT_REF_QUIET_S)
    rig.tick()
    assert not rig.rows("light_ref_adopt")
    assert board_change(rig.st.ref_frames, _scene()) < params._EMPTY_THRESH


def test_a_verdict_flash_lit_blocks_adoption(tmp_path, monkeypatch):
    rig = _LampRig(tmp_path, monkeypatch)
    dark = _lamp_off(rig)
    rig.st.verdict_flash_at = time.time()
    _wait_adopt(rig, dark)
    assert not rig.rows("light_ref_adopt")


def test_the_lamp_guard_is_a_per_rig_switch(tmp_path, monkeypatch):
    monkeypatch.setattr(params, "LIGHT_REF", False)
    rig = _LampRig(tmp_path, monkeypatch)
    dark = _lamp_off(rig)
    _wait_adopt(rig, dark)
    assert not rig.rows("light_ref_adopt")
    assert board_change(rig.st.ref_frames, _scene()) < params._EMPTY_THRESH


def test_a_lamp_switched_with_darts_in_the_board_is_not_adopted(tmp_path, monkeypatch):
    rig = _LampRig(tmp_path, monkeypatch)
    rig.settle(_scene(A), peak=700)
    assert len(rig.st.held) == 1
    dark = _dark(_scene(A))
    rig.model.no_position = True
    rig.settle(dark, peak=200)
    rig.model.no_position = False
    _wait_adopt(rig, dark)
    assert not rig.rows("light_ref_adopt")


def test_the_lamp_coming_back_on_is_adopted_again(tmp_path, monkeypatch):
    rig = _LampRig(tmp_path, monkeypatch)
    dark = _lamp_off(rig)
    _wait_adopt(rig, dark)
    assert rig.rows("light_ref_adopt")
    bright = _scene()
    rig.model.no_position = True
    out = rig.settle(bright, peak=200)
    assert out.get("occlusion") is True
    rig.model.no_position = False
    _wait_adopt(rig, bright)
    assert len(rig.rows("light_ref_adopt")) == 2
    assert board_change(rig.st.ref_frames, bright) < params._EMPTY_THRESH
