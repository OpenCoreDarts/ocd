"""Each rule of the empty-board light change on its own (trainer/pipeline/light_ref.py), and the
flash rule's edges. test_light_guards.py plays whole visits through the decide loop; there several
rules cover for each other, so a missing one would not show.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from trainer import params
from trainer.pipeline import anchor, decide, light_ref
from trainer.session import SessionState
from trainer.tests._clock import FakeClock
from trainer.tests.test_pull_judge_empty import _Rig, _scene


def _frames(fill: int) -> dict:
    return {c: np.full((720, 1280, 3), fill, np.uint8) for c in (0, 1, 2)}


def _state() -> SessionState:
    no_model: Any = None
    return SessionState(session_dir=Path("."), throw_source=no_model, model_version="none", player="Ann")


BRIGHT, DARK, DARKER = _frames(200), _frames(140), _frames(80)


class _Board:
    """A board with nothing in it, as far as light_ref asks: state, camera, judge, clock."""

    def __init__(self, monkeypatch):
        self.clock = FakeClock(monkeypatch)
        self.rows: list[dict] = []
        self.wrote: list[str] = []
        self.darts = 0
        self.reading: int | None = 0
        self.now_sees = DARK
        self.st = _state()
        self.st.ref_frames = BRIGHT
        self.st.empty_anchor = BRIGHT
        self.st.occlusion_at = 1.0
        self.st.board_judge = SimpleNamespace(empty_thresh=30, empty_change=lambda f: self.reading)
        self.monitor = SimpleNamespace(motion=0, spec_frames=lambda: None, reset_peak=lambda: None,
                                       recent_board=lambda: self.now_sees)
        self.ctx = SimpleNamespace(monitor=self.monitor,
                                   elog=lambda kind, **kw: self.rows.append({"type": kind, **kw}))

    def darts_down_now(self):
        return self.darts

    def flash_lit(self):
        return False

    def celebrate_lit(self):
        return False

    def write_anchor(self, frames, who, captured_at=None):
        self.wrote.append(who)
        self.st.empty_anchor = frames
        return True

    def jump(self, reading=0):
        light_ref.note_jump(self, SimpleNamespace(inc=7000, numbers={"bj_empty_change": reading}))

    def tick(self, after: float = 0.1) -> bool:
        self.clock.advance(after)
        return light_ref.tick(self)

    def why(self):
        return [r["why"] for r in self.rows if r["type"] == "light_ref_gave_up"]


@pytest.fixture
def board(monkeypatch):
    return _Board(monkeypatch)


def _quiet(board):
    """The still second before the first look."""
    assert board.tick() is False
    assert board.st.light_jump is not None


# ---- which obstruction is remembered -------------------------------------------------------------

@pytest.mark.parametrize("reading,kept", [(0, True), (29, True), (30, False), (2219, False), (None, False), (True, False)])
def test_only_a_reading_under_the_judges_threshold_is_remembered(board, reading, kept):
    board.jump(reading)
    assert (board.st.light_jump is not None) is kept


def test_a_dart_down_or_held_is_not_remembered(board):
    board.darts = 1
    board.jump()
    assert board.st.light_jump is None
    board.darts, board.st.held = 0, [{"label": "S20"}]
    board.jump()
    assert board.st.light_jump is None


# ---- the looks -----------------------------------------------------------------------------------

def test_two_agreeing_looks_after_a_still_second_adopt_the_new_picture(board):
    board.jump()
    _quiet(board)
    assert board.tick(0.6) is False         # still for 0.6 s only
    assert board.st.light_jump["look"] is None
    assert board.tick(0.5) is False         # the first look
    assert board.st.light_jump["look"] is DARK
    assert board.tick(0.3) is False         # too soon for the second
    assert board.tick(0.3) is True
    assert board.wrote == ["light_change"]
    assert board.st.ref_frames is DARK and board.st.empty_anchor is DARK
    assert board.st.occlusion_at is None    # nothing is left to be seen leaving
    assert board.st.light_jump is None
    row = [r for r in board.rows if r["type"] == "light_ref_adopt"]
    assert len(row) == 1 and row[0]["judge"] == 0 and row[0]["residual"] > params._EMPTY_THRESH


def test_looks_that_differ_from_each_other_start_again(board):
    board.jump()
    _quiet(board)
    board.tick(1.1)
    board.now_sees = DARKER                 # a second lamp went off between the looks
    assert board.tick(0.6) is False
    assert not board.wrote
    assert board.tick(0.6) is True
    assert board.st.ref_frames is DARKER


@pytest.mark.parametrize("bad", [None, 30, 5000])
def test_a_look_the_judge_does_not_read_empty_starts_them_again(board, bad):
    board.jump()
    _quiet(board)
    board.tick(1.1)                         # one good look
    board.reading = bad
    for _ in range(4):
        assert board.tick(0.6) is False
    board.reading = 0
    assert board.tick(0.6) is False         # one good look is not two
    assert not board.wrote
    assert board.tick(0.6) is True


def test_motion_makes_the_still_second_start_over(board):
    board.jump()
    _quiet(board)
    board.tick(1.1)
    board.monitor.motion = params.RECONCILE_QUIET_PX
    board.tick(0.6)
    board.monitor.motion = 0
    assert board.tick(0.6) is False and board.tick(0.6) is False
    assert not board.wrote


# ---- when it is forgotten ------------------------------------------------------------------------

def test_a_change_that_left_is_forgotten(board):
    board.jump()
    _quiet(board)
    board.now_sees = BRIGHT
    board.tick(1.1)
    assert board.st.light_jump is None and not board.wrote
    assert board.st.occlusion_at is not None        # what stood there may still be seen leaving


def test_another_reference_ends_it(board):
    board.jump()
    _quiet(board)
    board.st.ref_frames = _frames(200)
    board.tick(1.1)
    assert board.why() == ["ref_changed"] and board.st.light_jump is None


def test_it_gives_up_after_the_limit(board):
    board.jump()
    board.monitor.motion = 5000
    board.tick(params.LIGHT_REF_MAX_S - 1.0)
    assert board.st.light_jump is not None
    board.tick(1.5)
    assert board.why() == ["timeout"] and board.st.light_jump is None


def test_a_dart_ends_it(board):
    board.jump()
    board.darts = 1
    board.tick()
    assert board.why() == ["dart_down"] and board.st.light_jump is None


def test_a_pull_being_checked_is_waited_for(board):
    board.jump()
    _quiet(board)
    board.st.takeout_recheck = {"t": 0.0}
    for _ in range(4):
        assert board.tick(0.6) is False
    assert not board.wrote
    board.st.takeout_recheck = None
    board.tick(0.1)
    board.tick(1.1)
    assert board.tick(0.6) is True


@pytest.mark.parametrize("path", ["/visit/new", "/review/clear", "/detection/pause"])
def test_a_new_visit_a_cleared_one_and_a_pause_forget_it(tmp_path, monkeypatch, path):
    rig = _Rig(tmp_path, monkeypatch)
    rig.st.light_jump = {"t": 0.0, "inc": 7000, "ref": rig.st.ref_frames}
    r = rig.cl.post(path, json={})
    assert r.status_code == 200, r.text
    assert rig.st.light_jump is None


def test_cameras_going_to_sleep_forget_it(tmp_path, monkeypatch):
    rig = _Rig(tmp_path, monkeypatch)
    monkeypatch.setattr(type(rig.mon), "sleep", lambda self, reason: True, raising=False)
    rig.st.light_jump = {"t": 0.0, "inc": 7000, "ref": rig.st.ref_frames}
    assert rig.pipe._sleep_cameras("test") is True
    assert rig.st.light_jump is None


def test_a_picture_from_under_the_flash_is_not_taken():
    st = _state()
    st.verdict_flash_at, st.empty_anchor = 100.0, BRIGHT
    assert anchor.write_anchor(st, DARK, "light_change", captured_at=100.5, elog=lambda *a, **k: None) is False
    assert st.empty_anchor is BRIGHT


# ---- the flash rule's edges ----------------------------------------------------------------------

def test_a_second_camera_that_sees_it_is_enough_to_keep_the_throw():
    assert decide.flash_shape(210, {0: 210, 1: 0, 2: 9}, 223, None) is True
    assert decide.flash_shape(210, {0: 210, 1: 0, 2: 10}, 223, None) is False


@pytest.mark.parametrize("source,light", [("settle", True), ("timeout", False), ("reconcile", False)])
def test_only_a_settle_can_be_the_flash(source, light):
    st = _state()
    st.verdict_flash_at = 100.0
    tick = decide._Tick(ev=_scene(), source=source, landed_at=100.88)
    reading = decide._Reading(inc=210, empty_change=0, content_before=0, content_after=0, verdict="throw",
                              numbers={"inc_cams": {0: 210, 1: 0, 2: 0}})
    host: Any = SimpleNamespace(st=st)
    assert (decide._flash_on_change(host, tick, reading, 223) is not None) is light
