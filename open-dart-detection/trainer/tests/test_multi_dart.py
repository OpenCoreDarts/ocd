"""Two darts in one detection.

The after-pull check can measure a dart-sized change (drift 584) and leave it unused. The next
detection then holds both darts (change 1540) and reports one position. The visit stays wrong
until the second dart is separated by hand.

What the board does now: the after-pull check remembers a dart-sized change, and the next
detection whose change is clearly more than that one dart is flagged. It never guesses the second
dart. It says so in the status line, stamps the dart so training leaves it out, and logs it.
"""
import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import trainer.params as params
from trainer import multi_dart
from trainer.monitor_port import MonitorBase
from trainer.pipeline import decide as pipeline_decide
from trainer.server import create_app
from trainer.tests._clock import FakeClock
from trainer.throw_source import Proposal

# ---- the rule, on measured visits --------------------------------------------------------------

# (drift the after-pull check saw, change of the next detection): visits where the board then
# held one dart for two, fixed by hand or left wrong. First row is that case.
TWO_DARTS = [(584, 1540), (724, 2134), (441, 1052), (823, 1580), (585, 1101), (308, 777)]
# the same dart, seen by the check and then detected a quarter second later: three detections
# followed, nothing was fixed
SAME_DART = [(836, 800), (313, 312), (476, 476), (439, 428), (353, 370), (307, 361)]


@pytest.mark.parametrize("drift,inc", TWO_DARTS)
def test_a_detection_clearly_larger_than_the_remembered_dart_is_two_darts(drift, inc):
    out = multi_dart.judge(inc, {"drift": drift, "age_s": 2.0}, median=None)
    assert out is not None and out["arm"] == "recheck"
    assert out["drift"] == drift and out["inc"] == inc


@pytest.mark.parametrize("drift,inc", SAME_DART)
def test_the_same_dart_detected_late_is_one_dart(drift, inc):
    assert multi_dart.judge(inc, {"drift": drift, "age_s": 0.25}, median=None) is None


def test_a_fat_dart_alone_is_one_dart():
    """No change was remembered: size alone never raises the hint (it was wrong more often than
    right). 1558 is a measured 99.9th percentile single dart."""
    assert multi_dart.judge(1558, None, median=562.0) is None
    assert multi_dart.judge(3000, None, median=562.0) is None


def test_the_size_arm_is_off_by_default_and_can_be_switched_on():
    assert params._MULTI_DART_SIZE_RATIO == 0
    out = multi_dart.judge(1800, None, median=562.0, size_ratio=3.0)
    assert out is not None and out["arm"] == "size"
    assert multi_dart.judge(1800, None, median=None, size_ratio=3.0) is None   # no size known yet


def test_an_old_remembered_change_is_not_a_dart():
    """A lamp switched on after the pull is a change too. It is not held against a dart thrown
    half a minute later."""
    assert multi_dart.judge(1540, {"drift": 584, "age_s": params._MULTI_DART_MAX_AGE_S + 1},
                            median=None) is None


def test_what_counts_as_a_dart_sized_change_follows_the_rig():
    """Relative to the rig's own darts once it has seen some; before that, anything the check
    refused to take for a change of light."""
    assert multi_dart.drift_floor(None) == params._REF_ADOPT_MAX
    assert multi_dart.drift_floor(562.0) == pytest.approx(562.0 * params._MULTI_DART_DRIFT_FRAC)
    assert multi_dart.drift_floor(200.0) == params._REF_ADOPT_MAX     # never under the light band
    t = multi_dart.SizeTrack()
    assert t.median() is None
    for v in range(100, 100 + multi_dart.SizeTrack.MIN_N):
        t.add(v)
    assert t.median() is not None


def test_the_numbers_on_every_detection():
    """poll_throw carries them, so the rates can be read from the field."""
    m = multi_dart.measures(1540, {"drift": 584, "age_s": 1.93}, 562.0)
    assert m == {"recheck_drift": 584, "recheck_ratio": 2.64, "recheck_age_s": 1.93, "size_ratio": 2.74}
    assert multi_dart.measures(600, None, None) == {"recheck_drift": None, "recheck_ratio": None,
                                                    "recheck_age_s": None, "size_ratio": None}


# ---- the board ---------------------------------------------------------------------------------

def _board(n, fat=False):
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    for i in range(n):
        for c in (0, 1, 2):
            w = 60 if (fat and i == n - 1) else 40
            cv2.rectangle(f[c], (200 + 300 * i, 300), (200 + w + 300 * i, 420), (20, 20, 20), -1)
    return f


class _Mon(MonitorBase):
    motion = 0
    last_peak = 0

    def __init__(self):
        self.board_now = _board(0)
        self.pending = None

    def recent_board(self):
        return self.board_now

    def land(self, frames):
        """A dart came to rest and the motion trigger saw it."""
        self.board_now = frames
        self.pending = {"frames": frames, "flight": None, "peak": 900}

    def poll_event_bundle(self):
        b, self.pending = self.pending, None
        return b

    def poll_event(self):
        return None

    def pop_near_misses(self):
        return []

    def pop_flight(self):
        return None

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds):
        pass

    def snapshot(self):
        return self.board_now

    def signals(self, emitted):
        return {}

    def states(self):
        return []

    def reset_states(self):
        pass

    def reset_peak(self):
        pass


class _Model:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")


def _mk(tmp_path, monkeypatch, batch=True):
    monkeypatch.setenv("DT_STEP3", "off")
    mon = _Mon()
    app = create_app(str(tmp_path), capture_fn=lambda: mon.board_now, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=batch)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    pipe = cl.app.state.test_hooks["pipe"]
    return cl, pipe, mon, FakeClock(monkeypatch)


def _log(tmp_path, kind):
    rows = []
    for p in sorted(tmp_path.glob("events-*.jsonl")):
        rows += [json.loads(line) for line in open(p)]
    return [r for r in rows if r["type"] == kind]


def _pull_then_check(pipe, mon, clock, board_at_check):
    """The pull, then the after-pull check on a quiet board that shows `board_at_check`."""
    mon.board_now = _board(0)
    pipe.do_takeout(_board(0), "test_pull", {"empty_change": 0})
    mon.board_now = board_at_check
    clock.advance(pipeline_decide._RECHECK_AFTER_S + 0.05)
    pipe.decide_once()


def _incident(tmp_path, monkeypatch, batch=True):
    """Dart 1 lands during the after-pull check and is not detected; the next detection holds
    darts 1 and 2."""
    cl, pipe, mon, clock = _mk(tmp_path, monkeypatch, batch)
    _pull_then_check(pipe, mon, clock, _board(1))
    clock.advance(1.9)
    mon.land(_board(2))
    out = pipe.decide_once()
    return cl, pipe, mon, clock, out


def test_the_incident_two_darts_in_one_detection_after_the_check(tmp_path, monkeypatch):
    cl, pipe, mon, clock, out = _incident(tmp_path, monkeypatch)
    assert out["event"] is True
    assert out["multi_dart_hint"] is True, "the tick that carries the dart carries the hint"
    assert len(pipe.st.held) == 1, "the board never guesses the second dart"
    assert pipe.st.held[0]["multi_dart_suspect"]["arm"] == "recheck"
    assert cl.get("/status").json()["multi_dart_hint"] is True
    (remembered,) = _log(tmp_path, "recheck_dart")
    (row,) = _log(tmp_path, "multi_dart_suspect")
    assert row["drift"] == remembered["drift"] and row["inc"] >= 1.25 * row["drift"]
    (pt,) = _log(tmp_path, "poll_throw")
    assert pt["recheck_drift"] == row["drift"] and pt["recheck_ratio"] >= 1.25


def test_the_next_dart_of_that_visit_is_an_ordinary_dart(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _incident(tmp_path, monkeypatch)
    clock.advance(2.0)
    mon.land(_board(3))
    pipe.decide_once()
    assert len(pipe.st.held) == 2 and not pipe.st.held[1].get("multi_dart_suspect")
    assert cl.get("/status").json()["multi_dart_hint"] is True      # still that visit


def test_the_same_dart_detected_right_after_the_check_is_silent(tmp_path, monkeypatch):
    """The check ran inside the dart's own settle time: it saw the dart, the detection followed.
    One dart. 3.6 % of visits on one rig look like this."""
    cl, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    _pull_then_check(pipe, mon, clock, _board(1))
    assert pipe.st.recheck_dart is not None
    clock.advance(0.25)
    mon.land(_board(1))
    pipe.decide_once()
    assert len(pipe.st.held) == 1 and not pipe.st.held[0].get("multi_dart_suspect")
    assert pipe.st.recheck_dart is None
    assert cl.get("/status").json()["multi_dart_hint"] is False
    assert not _log(tmp_path, "multi_dart_suspect")


def test_a_fat_barrel_after_a_clean_check_is_silent(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    _pull_then_check(pipe, mon, clock, _board(0))
    assert pipe.st.recheck_dart is None
    clock.advance(3.0)
    mon.land(_board(1, fat=True))
    pipe.decide_once()
    assert len(pipe.st.held) == 1 and not pipe.st.held[0].get("multi_dart_suspect")
    assert cl.get("/status").json()["multi_dart_hint"] is False


def test_a_dart_landing_next_to_a_standing_dart_is_silent(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    _pull_then_check(pipe, mon, clock, _board(0))
    clock.advance(3.0)
    mon.land(_board(1))
    pipe.decide_once()
    clock.advance(3.0)
    mon.land(_board(2, fat=True))        # a bigger change than dart 1, beside it
    pipe.decide_once()
    assert len(pipe.st.held) == 2
    assert not any(h.get("multi_dart_suspect") for h in pipe.st.held)
    assert cl.get("/status").json()["multi_dart_hint"] is False


def test_a_check_after_the_first_dart_remembers_nothing(tmp_path, monkeypatch):
    """Only a change on a board with no dart of the visit can be a dart nobody recorded."""
    cl, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    mon.board_now = _board(0)
    pipe.do_takeout(_board(0), "test_pull", {"empty_change": 0})
    mon.land(_board(1))
    pipe.decide_once()                    # dart 1 held before the check came due
    clock.advance(pipeline_decide._RECHECK_AFTER_S + 0.05)
    pipe.decide_once()
    assert pipe.st.recheck_dart is None


def test_the_hint_goes_when_the_visit_is_committed(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _incident(tmp_path, monkeypatch)
    assert cl.get("/status").json()["multi_dart_hint"] is True
    assert cl.post("/visit/commit").status_code == 200
    assert cl.get("/status").json()["multi_dart_hint"] is False


def test_the_hint_goes_when_a_dart_is_added(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _incident(tmp_path, monkeypatch)
    assert cl.post("/review/add", json={"contact_mm": {"x": 10.0, "y": 10.0}}).status_code == 200
    assert cl.get("/status").json()["multi_dart_hint"] is False
    assert pipe.st.held[0]["multi_dart_suspect"], "the pictures still show two darts: the stamp stays"


def test_the_record_is_stamped_and_a_correction_does_not_unstamp_it(tmp_path, monkeypatch):
    """The incident's dart was moved to S13 by the player: the label was right after that, the
    pictures under it still showed two darts."""
    cl, pipe, mon, clock, _ = _incident(tmp_path, monkeypatch)
    stats = pipe.ctx.stats
    run = pipe.st.run_id
    r = cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 30.0, "y": 30.0}})
    assert r.status_code == 200
    cl.post("/visit/commit")
    (t,) = stats.throws(run)
    assert t["context"]["multi_dart_suspect"] is True
    assert t["context"]["multi_dart"]["arm"] == "recheck"
    assert t["corrected"]


def test_a_correction_after_the_commit_keeps_the_stamp(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _incident(tmp_path, monkeypatch)
    run = pipe.st.run_id
    cl.post("/visit/commit")
    assert cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 103.0}}).status_code == 200
    (t,) = pipe.ctx.stats.throws(run)
    assert t["corrected"] and t["context"]["multi_dart_suspect"] is True


def test_a_reverted_pull_brings_the_dart_back_with_its_stamp(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _incident(tmp_path, monkeypatch)
    run = pipe.st.run_id
    mon.board_now = _board(0)
    pipe.do_takeout(_board(0), "test_pull", {"empty_change": 0})
    assert not pipe.st.held
    assert cl.post("/visit/resume").status_code == 200
    assert pipe.st.held[0]["multi_dart_suspect"]["arm"] == "recheck"
    assert cl.get("/status").json()["multi_dart_hint"] is True
    cl.post("/visit/commit")
    flagged = [t for t in pipe.ctx.stats.throws(run) if (t["context"] or {}).get("multi_dart_suspect")]
    assert flagged, "re-committed under its own record, still stamped"


def test_per_dart_mode_stamps_the_record_too(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _incident(tmp_path, monkeypatch, batch=False)
    (t,) = pipe.ctx.stats.throws(pipe.st.run_id)
    assert t["context"]["multi_dart_suspect"] is True
    assert _log(tmp_path, "multi_dart_suspect")


def test_a_forced_detection_takes_the_remembered_dart(tmp_path, monkeypatch):
    """The player pressed Detect for the dart the board did not see: that IS the remembered dart,
    read on its own against the empty board. Nothing is left to flag."""
    cl, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    _pull_then_check(pipe, mon, clock, _board(1))
    assert pipe.st.recheck_dart is not None
    assert cl.post("/detect").status_code == 200
    assert pipe.st.recheck_dart is None
    clock.advance(2.0)
    mon.land(_board(2))
    pipe.decide_once()
    assert not any(h.get("multi_dart_suspect") for h in pipe.st.held)


def test_the_pull_forgets_the_remembered_dart(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    _pull_then_check(pipe, mon, clock, _board(1))
    assert pipe.st.recheck_dart is not None
    mon.board_now = _board(0)
    pipe.do_takeout(_board(0), "test_pull", {"empty_change": 0})
    assert pipe.st.recheck_dart is None


def test_switched_off_it_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(params, "MULTI_DART_HINT", False)
    cl, pipe, mon, clock, _ = _incident(tmp_path, monkeypatch)
    assert not pipe.st.held[0].get("multi_dart_suspect")
    assert cl.get("/status").json()["multi_dart_hint"] is False
