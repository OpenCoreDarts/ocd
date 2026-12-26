"""A pull (hand removing a dart) changes as many pixels as a throw, so ABSOLUTE board_change can't
tell them apart — a partial pull (board not yet empty) got scored as a phantom throw. `is_pull()`
checks DIRECTION instead: a throw ADDS content vs the empty board, a pull REMOVES it. Only a clear
content drop counts, so a real throw — which increases content — is never suppressed.
Root cause: the player pulled, the hand's huge motion triggered, board_change crossed the 'a dart
landed' threshold, and because the board wasn't fully empty the takeout check didn't fire.
"""
from trainer.monitor_port import MonitorBase
import cv2
import numpy as np

from trainer.monitor import is_pull


def _board(n):
    """A light board (200) with n dark dart-like rectangles (20). n=0 is the empty reference."""
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    spots = [(200, 300), (600, 300), (1000, 300)]
    for c in (0, 1, 2):
        for i in range(n):
            x, y = spots[i]
            cv2.rectangle(f[c], (x, y), (x + 40, y + 120), (20, 20, 20), -1)
    return f


EMPTY = _board(0)


def test_throw_adds_content_is_not_a_pull():
    assert is_pull(_board(1), _board(2), EMPTY) is False      # 1 -> 2 darts = a throw


def test_pull_removes_content():
    assert is_pull(_board(2), _board(1), EMPTY) is True       # 2 -> 1 dart = a pull


def test_partial_pull_3_to_2_is_a_pull():
    assert is_pull(_board(3), _board(2), EMPTY) is True       # 3 -> 2 = a pull


def test_first_dart_from_empty_is_not_a_pull():
    assert is_pull(EMPTY, _board(1), EMPTY) is False          # empty -> 1: before-content is 0


def test_same_board_is_not_a_pull():
    assert is_pull(_board(2), _board(2), EMPTY) is False      # nothing changed


# --- /poll integration: the guard turns a partial pull into a takeout, not a phantom throw --------
import glob
import json
import os

from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.throw_source import Proposal


class _Model:
    source = "model"
    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")   # S20


class _ScriptedMonitor(MonitorBase):
    """poll_event() hands back a queued sequence of settled boards, one per /poll call."""
    motion = 0
    last_peak = 0

    def __init__(self, boards):
        self._q = list(boards)

    def poll_event(self):
        return self._q.pop(0) if self._q else None

    def snapshot(self):
        return _board(0)

    def pop_flight(self):
        return None

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds):
        pass


def _events(out_dir):
    rows = []
    for p in glob.glob(os.path.join(str(out_dir), "**", "events-*.jsonl"), recursive=True):
        with open(p) as f:
            rows += [json.loads(line) for line in f if line.strip()]
    return rows


def test_poll_pull_after_two_darts_is_takeout_not_a_third(tmp_path):
    # throw, throw, then a PULL (board drops from 2 darts back to 1 — content DOWN, not up).
    boards = [_board(1), _board(2), _board(1)]
    board = {"now": None}      # what capture_fn sees; None = the default empty board
    app = create_app(str(tmp_path),
                     capture_fn=lambda: (board["now"] if board["now"] is not None else _board(0)),
                     ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=_ScriptedMonitor(boards), batch_review=False)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})

    a = cl.get("/poll").json()
    assert a["event"] is True and not a.get("takeout")            # dart 1 scored
    b = cl.get("/poll").json()
    assert b["event"] is True and not b.get("takeout")            # dart 2 scored
    c = cl.get("/poll").json()
    # Not confirmed-empty (one dart still stands) -> the pull-confirmation wait holds it one
    # beat (test_takeout_confirm.py); a TRUE partial pull resolves at the ceiling.
    assert c.get("event") is False and c.get("confirming") is True
    st = cl.app.state.test_hooks["st"]
    board["now"] = _board(1)              # the re-read agrees: one dart truly standing
    st.takeout_confirm["t"] -= 60.0       # age past the confirm ceiling
    c = cl.get("/poll").json()
    assert c.get("takeout") is True                               # the PULL -> takeout, NOT a 3rd throw

    evs = _events(tmp_path)
    # the gate's rule 3 (content moved toward the anchor by ratio) replaces the old flag-gated
    # pull_guard — that event type is gone; the takeout log now carries WHY.
    takeouts = [e for e in evs if e["type"] == "takeout"]
    assert takeouts and takeouts[-1]["reason"] == "pull (content toward anchor)", \
        "the gate (rule 3, always on) should log why it took out"
    assert not any(e["type"] == "pull_guard" for e in evs), "pull_guard is gone with the flag"
    assert sum(1 for e in evs if e["type"] == "poll_throw") == 2  # exactly two real throws, no phantom
