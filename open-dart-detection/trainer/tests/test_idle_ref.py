"""Quiet 0-dart idle reference refresh (trainer/pipeline/idle_ref.py).

Cameras woke from standby and captured the empty-board reference 2.8 s later
while cold, then sat idle at 0 darts for 16m45s before Dart 1. Thermal lens/sensor warm-up shifted edges ~0.6-0.8 px at 1280x720 while 320x180
board_change still read 0 px; Dart 1 (S20) scored MISS until corrected.

These tests pin both sides of the contract:
- cold-wake / thermal warm-up (drift == 0 at 320x180) and slow motionless lighting shifts roll
  st.ref_frames, st.empty_anchor, and the stored round reference forward every IDLE_REF_EVERY_S;
- a dart (or any non-empty change with motion, standing darts, pending anchor/recheck, or noisy
  scene) is NEVER absorbed into the reference."""
import json
import os
from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient

import trainer.params as params
from trainer import frames_io
from trainer.monitor_port import MonitorBase
from trainer.server import create_app
from trainer.tests._clock import FakeClock
from trainer.throw_source import Proposal


def _board(fill: int = 200, *, subpixel_bar: int | None = None, dart: bool = False,
           light_patch_px: int = 0):
    """Build a 3-cam 720p synthetic board frame dict.

    - subpixel_bar: draws a crisp 1-px vertical line at x=subpixel_bar (changes full-res 1280x720
      edges while staying 0 px under 320x180 Gaussian-blurred board_change — the thermal warm-up
      signature).
    - light_patch_px: draws a mild brightness patch producing a controlled non-zero 320x180 drift.
    - dart: draws a dark dart-sized rectangle (hundreds of 320x180 pixels).
    """
    frames = {c: np.full((720, 1280, 3), fill, np.uint8) for c in (0, 1, 2)}
    if subpixel_bar is not None:
        for c in (0, 1, 2):
            frames[c][:, subpixel_bar:subpixel_bar + 1] = max(0, fill - 90)
    if light_patch_px > 0:
        for c in (0, 1, 2):
            # 320x180 is 1/4 scale in each axis -> a 4*side x 4*side patch is ~side^2 px at 320x180
            side = max(4, int(round(light_patch_px ** 0.5)) * 4)
            frames[c][100:100 + side, 100:100 + side] = max(0, fill - 50)
    if dart:
        for c in (0, 1, 2):
            cv2.rectangle(frames[c], (400, 200), (480, 480), (15, 15, 15), -1)
    return frames


class _Mon(MonitorBase):
    def __init__(self, initial=None):
        self.board_now = initial if initial is not None else _board(200)
        self.pending = None
        self.motion = 0
        self.last_peak = 0
        self.peak_since_ref = 0
        self.spec = None
        self.reset_peak_calls = 0

    def recent_board(self):
        return self.board_now

    def snapshot(self):
        return self.board_now

    def land(self, frames, peak: int = 900):
        self.board_now = frames
        self.peak_since_ref = max(self.peak_since_ref, peak)
        self.pending = {"frames": frames, "flight": None, "peak": peak}

    def poll_event_bundle(self):
        b, self.pending = self.pending, None
        return b

    def spec_frames(self):
        return self.spec

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def reset_peak(self):
        self.reset_peak_calls += 1
        self.peak_since_ref = 0


class _RecordingModel:
    source = "model"

    def __init__(self):
        self.seen_prev = []

    def propose(self, frames, prev=None):
        self.seen_prev.append(prev)
        return Proposal(contact_mm={"x": 0.0, "y": 80.0}, source="model")


def _mk(tmp_path, monkeypatch, initial=None, every_s=60.0):
    """`every_s`: the refresh is OFF by default since 0.11.80 (DT_IDLE_REF_EVERY_S=0); the tests
    that exercise it switch it on here, as a rig does with DT_IDLE_REF_EVERY_S=60."""
    monkeypatch.setenv("DT_STEP3", "off")
    monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 0.0, raising=False)
    if every_s is not None:
        monkeypatch.setattr(params, "IDLE_REF_EVERY_S", every_s, raising=False)
    monkeypatch.setattr(params, "IDLE_REF_QUIET_S", 10.0, raising=False)
    monkeypatch.setattr(params, "IDLE_REF_MAX_DRIFT", 150, raising=False)
    clock = FakeClock(monkeypatch)
    mon = _Mon(initial=initial)
    model = _RecordingModel()
    app = create_app(str(tmp_path), capture_fn=lambda: mon.board_now, ts_fn=lambda: "1",
                     throw_source=model, monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 9}})
    pipe = cl.app.state.test_hooks["pipe"]
    # Flush the game_new lighting recapture (~1.5 s after start) so the board enters steady 0-dart idle.
    clock.advance(2.0)
    cl.get("/poll")
    assert pipe.st.seat_anchor_pending is None
    return cl, pipe, mon, model, clock


def _log(tmp_path, kind):
    rows = []
    for p in sorted(tmp_path.glob("events-*.jsonl")):
        rows += [json.loads(line) for line in open(p)]
    return [r for r in rows if r["type"] == kind]


def test_the_refresh_is_off_by_default(tmp_path, monkeypatch):
    """The idle refresh ships OFF. With the shipped default, a warm board after
    65 quiet seconds changes nothing: no idle_ref_refresh, ref_frames and the empty anchor untouched."""
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "-c", "from trainer import params; print(params.IDLE_REF_EVERY_S)"],
                         capture_output=True, text=True, cwd=str(Path(__file__).resolve().parents[2]),
                         env={k: v for k, v in os.environ.items() if k != "DT_IDLE_REF_EVERY_S"})
    assert out.returncode == 0, out.stderr
    assert float(out.stdout.strip()) == 0.0
    monkeypatch.setattr(params, "IDLE_REF_EVERY_S", float(out.stdout.strip()))
    cold = _board(200, subpixel_bar=600)
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch, initial=cold, every_s=None)
    ref, anchor = pipe.st.ref_frames, pipe.st.empty_anchor
    cl.get("/poll")
    mon.board_now = _board(200, subpixel_bar=601)
    clock.advance(65.0)
    cl.get("/poll")
    clock.advance(65.0)
    cl.get("/poll")
    assert pipe.st.ref_frames is ref and pipe.st.empty_anchor is anchor
    assert not _log(tmp_path, "idle_ref_refresh")


def test_cold_wake_thermal_drift_refreshes_mem_anchor_and_disk_before_dart_1(tmp_path, monkeypatch):
    """1280x720 warm-up shifts with 0 px 320x180 board_change still refresh ref_frames,
    empty_anchor, and stored round_dir/reference, so Dart 1 diffs against the warm board."""
    cold = _board(200, subpixel_bar=600)
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch, initial=cold)
    ref_at_start = pipe.st.ref_frames
    assert pipe.st.round_ref["state"] == "dirty"  # no prior judge at first game

    # Seed the idle tracker on a quiet tick, then simulate cameras warming up over 65 seconds.
    cl.get("/poll")
    warm = _board(200, subpixel_bar=601)          # 1-px shift at 1280x720; 0 px at 320x180
    mon.board_now = warm
    clock.advance(65.0)
    cl.get("/poll")

    assert pipe.st.ref_frames is warm
    assert pipe.st.ref_frames is not ref_at_start
    assert pipe.st.empty_anchor is warm
    # Stored reference on disk was retaken (reference.first preserves the cold original),
    # and round_ref stays honest (dirty does NOT flip to clean without an independent judge).
    assert (pipe.st.round_dir / "reference.first").is_dir()
    stored_cam0, _ = frames_io.read_cam_verified(str(pipe.st.round_dir / "reference"), 0)
    assert int(stored_cam0[360, 601, 0]) == 110
    assert pipe.st.round_ref["state"] == "dirty"

    rows = _log(tmp_path, "idle_ref_refresh")
    assert len(rows) == 1
    assert rows[0]["drift"] == 0
    assert rows[0]["stored"] is True

    # Dart 1 now lands: the detector MUST diff against the warm refreshed reference, not cold.
    dart1 = _board(200, subpixel_bar=601, dart=True)
    mon.land(dart1)
    cl.get("/poll")
    assert len(model.seen_prev) == 1
    assert model.seen_prev[0] is warm


def test_motionless_lighting_shift_below_max_drift_refreshes(tmp_path, monkeypatch):
    """A motionless ambient lighting change (_EMPTY_THRESH <= drift < IDLE_REF_MAX_DRIFT,
    peak_since_ref < RECONCILE_MIN_PEAK) is absorbed safely."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch, initial=_board(200))
    cl.get("/poll")
    lit = _board(200, light_patch_px=64)          # ~64 px at 320x180: above _EMPTY_THRESH (30), < 150
    mon.board_now = lit
    mon.peak_since_ref = 0
    clock.advance(65.0)
    cl.get("/poll")

    assert pipe.st.ref_frames is lit
    assert pipe.st.empty_anchor is lit
    rows = _log(tmp_path, "idle_ref_refresh")
    assert len(rows) == 1
    assert rows[0]["drift"] >= params._EMPTY_THRESH


def test_dart_sized_change_is_never_absorbed(tmp_path, monkeypatch):
    """A dart sitting in the board (drift >= IDLE_REF_MAX_DRIFT) is NEVER absorbed, even with
    peak_since_ref == 0."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch, initial=_board(200))
    orig_ref = pipe.st.ref_frames
    orig_anchor = pipe.st.empty_anchor
    cl.get("/poll")

    mon.board_now = _board(200, dart=True)
    mon.peak_since_ref = 0
    clock.advance(65.0)
    cl.get("/poll")

    assert pipe.st.ref_frames is orig_ref
    assert pipe.st.empty_anchor is orig_anchor
    assert _log(tmp_path, "idle_ref_refresh") == []
    skipped = _log(tmp_path, "idle_ref_skipped")
    assert len(skipped) == 1
    assert skipped[0]["drift"] >= params.IDLE_REF_MAX_DRIFT


def test_moderate_drift_with_motion_is_never_absorbed(tmp_path, monkeypatch):
    """A small dart (drift >= _EMPTY_THRESH, < IDLE_REF_MAX_DRIFT) that produced motion
    (peak_since_ref >= RECONCILE_MIN_PEAK) is refused — only empty (< _EMPTY_THRESH) or
    strictly motionless (< RECONCILE_MIN_PEAK) changes may refresh."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch, initial=_board(200))
    orig_ref = pipe.st.ref_frames
    cl.get("/poll")

    mon.board_now = _board(200, light_patch_px=64)
    mon.peak_since_ref = params.RECONCILE_MIN_PEAK + 50
    clock.advance(65.0)
    cl.get("/poll")

    assert pipe.st.ref_frames is orig_ref
    assert _log(tmp_path, "idle_ref_refresh") == []
    assert len(_log(tmp_path, "idle_ref_skipped")) == 1


def test_passerby_motion_earlier_does_not_block_empty_thermal_refresh(tmp_path, monkeypatch):
    """Walking past the board raises peak_since_ref, then the board settles back to empty
    (drift < _EMPTY_THRESH): once continuously quiet for IDLE_REF_QUIET_S, thermal refresh
    still works and resets peak_since_ref."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch, initial=_board(200, subpixel_bar=600))
    cl.get("/poll")

    # Someone walks past at t+20s (motion spike, then quiet again)
    clock.advance(20.0)
    mon.motion = params.RECONCILE_QUIET_PX + 10
    mon.peak_since_ref = 120
    cl.get("/poll")
    mon.motion = 0
    cl.get("/poll")                               # quiet_since starts here (t+20)

    # At t+25s (only 5s quiet), even if age >= 60s, must wait for full IDLE_REF_QUIET_S
    warm = _board(200, subpixel_bar=601)
    mon.board_now = warm
    clock.advance(5.0)
    # Manually backdate ref_at so age >= 60s while quiet_s == 5s
    pipe.st.idle_ref["ref_at"] -= 60.0
    cl.get("/poll")
    assert pipe.st.ref_frames is not warm

    # After 6 more quiet seconds (total 11s >= 10s), refresh fires and clears peak_since_ref
    clock.advance(6.0)
    cl.get("/poll")
    assert pipe.st.ref_frames is warm
    assert mon.peak_since_ref == 0
    assert mon.reset_peak_calls >= 1


def test_refuses_while_awaiting_pull_dirty_streak_pending_round_ref_or_disabled(tmp_path, monkeypatch):
    """All safety guards refuse refresh: awaiting_pull, dirty_new_streak, pending round_ref,
    active settle (spec_frames), flash/celebrate, and DT_IDLE_REF_EVERY_S=0."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch, initial=_board(200))
    orig = pipe.st.ref_frames
    warm = _board(200, subpixel_bar=601)
    cl.get("/poll")
    mon.board_now = warm

    # 1. awaiting_pull
    pipe.st.awaiting_pull = True
    clock.advance(65.0)
    cl.get("/poll")
    assert pipe.st.ref_frames is orig
    pipe.st.awaiting_pull = False

    # 2. dirty_new_streak
    pipe.st.dirty_new_streak = 1
    clock.advance(65.0)
    cl.get("/poll")
    assert pipe.st.ref_frames is orig
    pipe.st.dirty_new_streak = 0

    # 3. round_ref pending
    pipe.st.round_ref["state"] = "pending"
    clock.advance(65.0)
    cl.get("/poll")
    assert pipe.st.ref_frames is orig
    pipe.st.round_ref["state"] = "clean"

    # 4. settle in progress (spec_frames non-None)
    mon.spec = (warm, 1.0)
    clock.advance(65.0)
    cl.get("/poll")
    assert pipe.st.ref_frames is orig
    mon.spec = None

    # 5. disabled (IDLE_REF_EVERY_S = 0)
    monkeypatch.setattr(params, "IDLE_REF_EVERY_S", 0.0, raising=False)
    clock.advance(65.0)
    cl.get("/poll")
    assert pipe.st.ref_frames is orig
    assert _log(tmp_path, "idle_ref_refresh") == []
