"""An obstruction is never a dart, and its leaving is never a pull.

Shanghai, cora vs ann, batch review. At 23:15:50 something in front of the board (an arm or a
body) read as a throw: inc 11254, content 0 -> 17741 (a dart reads ~500), no position (confidence
0.19, geometry unanswered). It was held as a MISS at 23:15:52.502. 53 ms later the board read empty
again (content 17741 -> 0) and that counted as the pull: the MISS was committed as cora's whole
first visit and the turn moved on. From there she was one round behind and the game ended by count
two darts into her real last visit.

What the board does now:
- a detection with no position whose change is far larger than any dart (params._OCCLUSION_INC /
  _OCCLUSION_SIZE_RATIO, measured on the stored decision logs) is discarded and logged
  as `occlusion` — never held, never committed, never the rig's dart size, never training data;
- a takeout within params._TAKEOUT_MIN_AFTER_HOLD_S of a hold commits nothing (the narrow guard,
  for an obstruction smaller than that): a dart held that recently with no position is taken off
  as a phantom, one with a position stays.
"""
import json

import cv2
import pytest
from fastapi.testclient import TestClient

import trainer.params as params
from trainer.pipeline import decide as pipeline_decide
from trainer.server import create_app
from trainer.tests._clock import FakeClock
from trainer.tests.test_multi_dart import _Mon, _board
from trainer.throw_source import Proposal


# ---- the rule, on the logs' own numbers -------------------------------------------------------

def test_the_incident_is_an_obstruction():
    assert pipeline_decide.is_occlusion(11254, True, pipeline_decide.occlusion_floor(None))
    # the rig had seen 80+ darts by then: its median dart (~500) changes nothing about the verdict
    assert pipeline_decide.is_occlusion(11254, True, pipeline_decide.occlusion_floor(510.0))


@pytest.mark.parametrize("inc,no_position", [
    (2596, False),   # the largest change with a position in every log: a real dart
    (2596, True),    # the same, had it had no position
    (3114, True),    # no position, left a dart-sized residue — an arm WITH a dart: kept
    (11254, False),  # the same change WITH a position is scored as a dart — never discarded
    (1016, True),    # the session's largest dart, as if it had no position: an ordinary MISS
    (802, True),
    (558, True),     # the fleet median dart
])
def test_a_dart_is_never_an_obstruction(inc, no_position):
    assert not pipeline_decide.is_occlusion(inc, no_position, pipeline_decide.occlusion_floor(None))
    assert not pipeline_decide.is_occlusion(inc, no_position, pipeline_decide.occlusion_floor(558.0))


def test_the_floor_follows_a_rig_with_bigger_darts_but_never_drops():
    assert pipeline_decide.occlusion_floor(None) == params._OCCLUSION_INC
    assert pipeline_decide.occlusion_floor(300.0) == params._OCCLUSION_INC          # never under it
    assert pipeline_decide.occlusion_floor(1000.0) == 1000.0 * params._OCCLUSION_SIZE_RATIO
    # one board: median 347, its largest dart 2596 (7.5x) stays a dart even with no position
    assert not pipeline_decide.is_occlusion(2596, True, pipeline_decide.occlusion_floor(347.0))


def test_the_takeout_clock_is_the_hold():
    """53 ms after the hold is no pull; 2.04 s (the fastest of 812 real pulls) is one."""
    held = [{"motion_held_ts": 100.0}]
    assert pipeline_decide.takeout_too_soon(held, 100.053) == [0]
    assert pipeline_decide.takeout_too_soon(held, 102.04) == []
    # a dart a person put on the card (Detect now, ➕ Dart) has no motion clock
    assert pipeline_decide.takeout_too_soon([{"held_ts": 100.0}], 100.01) == []


# ---- the board ---------------------------------------------------------------------------------

def _arm(base):
    """Something big in front of the board: ~22k px against ~300 for a dart in this harness."""
    f = {c: base[c].copy() for c in base}
    for c in f:
        cv2.rectangle(f[c], (500, 100), (1100, 700), (90, 60, 40), -1)
    return f


class _Model:
    """The model as it answered on the rig: no position for the obstruction, a point for a dart."""
    source = "model"

    def __init__(self):
        self.no_position = False

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model",
                        confidence=0.19 if self.no_position else 0.9, no_position=self.no_position)


def _mk(tmp_path, monkeypatch, batch=True):
    monkeypatch.setenv("DT_STEP3", "off")
    mon, model = _Mon(), _Model()
    app = create_app(str(tmp_path), capture_fn=lambda: mon.board_now, ts_fn=lambda: "1",
                     throw_source=model, monitor=mon, batch_review=batch)
    cl = TestClient(app)
    r = cl.post("/game/new", json={"mode": "shanghai", "config": {"players": ["cora", "ann"]}})
    assert r.status_code == 200, r.text
    pipe = cl.app.state.test_hooks["pipe"]
    clock = FakeClock(monkeypatch)
    clock.advance(3.0)
    pipe.decide_once()            # the quiet ticks after game start (its reference retake) are over
    return cl, pipe, mon, model, clock


def _log(tmp_path, kind):
    rows = []
    for p in sorted(tmp_path.glob("events-*.jsonl")):
        rows += [json.loads(line) for line in open(p)]
    return [r for r in rows if r["type"] == kind]


def _thrower(cl):
    return cl.get("/status").json()["state"]["current_player"]


@pytest.mark.parametrize("batch", [True, False])
def test_the_incident_an_arm_comes_and_goes(tmp_path, monkeypatch, batch):
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch, batch)
    assert _thrower(cl) == "cora"
    model.no_position = True
    clock.advance(3.0)
    mon.land(_arm(_board(0)))
    out = pipe.decide_once()
    assert out.get("occlusion") is True and out["event"] is False
    assert pipe.st.held == [] and pipe.st.throw_in_visit == 0
    (row,) = _log(tmp_path, "occlusion")
    assert row["via"] == "throw" and row["inc"] >= params._OCCLUSION_INC
    assert _log(tmp_path, "poll_throw"), "the detection is still logged as what it looked like"
    # 53 ms later the arm is gone and the board is back to the anchor
    clock.advance(0.053)
    model.no_position = False
    mon.land(_board(0))
    pipe.decide_once()
    assert not _log(tmp_path, "takeout") and not _log(tmp_path, "commit")
    assert pipe.st.held == [] and pipe.st.throw_in_visit == 0
    assert _thrower(cl) == "cora", "the turn never moves for an obstruction"
    assert pipe.st.dart_sizes is None or pipe.st.dart_sizes.median() is None
    assert all(len(v) == 0 for v in [pipe.st.dart_sizes._v] if pipe.st.dart_sizes is not None)


def test_a_dart_that_lands_behind_the_arm_is_detected_when_the_arm_leaves(tmp_path, monkeypatch):
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    model.no_position = True
    clock.advance(3.0)
    mon.land(_arm(_board(0)))
    pipe.decide_once()
    model.no_position = False
    clock.advance(1.5)
    mon.land(_board(1))           # the arm leaves, the dart it hid stays
    out = pipe.decide_once()
    assert out["event"] is True and len(pipe.st.held) == 1
    assert pipe.st.held[0]["no_position"] is False


def test_a_takeout_right_after_a_hold_commits_nothing(tmp_path, monkeypatch):
    """The narrow guard, for an obstruction smaller than the floor: held as a MISS, gone 53 ms later."""
    monkeypatch.setattr(params, "_OCCLUSION_INC", 10 ** 9)
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    model.no_position = True
    clock.advance(3.0)
    mon.land(_arm(_board(0)))
    pipe.decide_once()
    assert len(pipe.st.held) == 1 and pipe.st.held[0]["no_position"]
    clock.advance(0.053)
    mon.land(_board(0))
    out = pipe.decide_once()
    assert out.get("takeout_too_soon") is True
    assert pipe.st.held == [] and not _log(tmp_path, "commit") and not _log(tmp_path, "takeout")
    assert _thrower(cl) == "cora"
    (row,) = _log(tmp_path, "takeout_too_soon")
    assert row["discarded"] == 1 and row["since_hold_s"] < params._TAKEOUT_MIN_AFTER_HOLD_S
    (occ,) = _log(tmp_path, "occlusion")
    assert occ["via"] == "takeout_too_soon"
    (rec,) = _log(tmp_path, "removed_dart_recorded")
    assert rec["reason"] == "phantom"
    label = json.load(open(next(tmp_path.rglob("removed-*/label.json"))))
    assert label["reason"] == "phantom" and label["no_position"] is True


def test_a_board_that_reads_empty_right_after_a_hold_takes_that_dart_off_whatever_its_position(
        tmp_path, monkeypatch):
    """Something got a position (an arm the model placed) and was gone 0.2 s later: the board reads
    empty, so the dart is not in it. Off the card, out of the reference, and the board goes on."""
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    clock.advance(3.0)
    mon.land(_board(1))
    pipe.decide_once()
    assert len(pipe.st.held) == 1 and not pipe.st.held[0]["no_position"]
    clock.advance(0.2)
    mon.land(_board(0))
    out = pipe.decide_once()
    assert out.get("takeout_too_soon") is True
    assert pipe.st.held == [] and not _log(tmp_path, "commit")
    (row,) = _log(tmp_path, "takeout_too_soon")
    assert row["cleared"] is True and row["discarded"] == 1
    assert _thrower(cl) == "cora"
    # quiet ticks, then the real dart 1: held as dart 1, diffed against the empty board
    for _ in range(3):
        clock.advance(1.0)
        pipe.decide_once()
    clock.advance(2.0)
    mon.land(_board(1))
    out = pipe.decide_once()
    assert out["event"] is True and len(pipe.st.held) == 1
    assert not _log(tmp_path, "commit") and _thrower(cl) == "cora"


def test_a_dart_with_a_position_stays_held_when_the_board_did_not_read_empty(tmp_path, monkeypatch):
    """Content moved toward empty but the board is not empty: a dart that HAS a position stays."""
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    clock.advance(3.0)
    mon.land(_board(1))
    pipe.decide_once()
    clock.advance(3.0)
    mon.land(_board(2))
    pipe.decide_once()
    assert len(pipe.st.held) == 2
    clock.advance(0.2)
    mon.land(_board(1))                   # one dart's worth of content gone, 0.2 s after the hold
    out = pipe.decide_once()
    assert out.get("takeout_too_soon") is True
    assert len(pipe.st.held) == 2 and not _log(tmp_path, "commit")
    (row,) = _log(tmp_path, "takeout_too_soon")
    assert row["cleared"] is False and row["discarded"] == 0
    assert _thrower(cl) == "cora"


def test_the_leaving_of_an_obstruction_long_gone_is_no_longer_special(tmp_path, monkeypatch):
    """The 'its leaving records no bounce-out' window has an end (DT_OCCLUSION_LEAVE_S)."""
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    model.no_position = True
    clock.advance(3.0)
    mon.land(_arm(_board(0)))
    pipe.decide_once()
    assert pipe.st.occlusion_at is not None
    clock.advance(params._OCCLUSION_LEAVE_S + 1.0)
    mon.land(_board(0))
    pipe.decide_once()
    assert pipe.st.occlusion_at is None
    assert not any(r.get("via") == "occlusion_leaving" for r in _log(tmp_path, "bounce_lockout"))


def test_a_real_pull_after_the_window_still_commits(tmp_path, monkeypatch):
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    clock.advance(3.0)
    mon.land(_board(1))
    pipe.decide_once()
    clock.advance(params._TAKEOUT_MIN_AFTER_HOLD_S + 1.0)
    mon.land(_board(0))
    pipe.decide_once()
    assert len(_log(tmp_path, "commit")) == 1 and _log(tmp_path, "takeout")
    assert _thrower(cl) == "ann"


def test_an_obstruction_that_stays_is_never_taken_as_the_idle_reference(tmp_path, monkeypatch):
    """The quiet 0-dart idle refresh (idle_ref.py) rolls the reference forward on a still board.
    An arm resting in front of the board after it was discarded is still and 0 darts are down —
    it must never become the board's empty picture."""
    monkeypatch.setattr(params, "IDLE_REF_EVERY_S", 5.0)
    monkeypatch.setattr(params, "IDLE_REF_QUIET_S", 1.0)
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    model.no_position = True
    clock.advance(3.0)
    mon.land(_arm(_board(0)))
    pipe.decide_once()
    ref, anchor = pipe.st.ref_frames, pipe.st.empty_anchor
    mon.peak_since_ref = 0                 # as still as it gets
    for _ in range(40):
        clock.advance(1.0)
        pipe.decide_once()
    assert pipe.st.ref_frames is ref and pipe.st.empty_anchor is anchor
    assert not _log(tmp_path, "idle_ref_refresh")
