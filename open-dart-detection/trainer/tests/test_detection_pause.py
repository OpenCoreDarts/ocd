"""Pause detection (trainer/pipeline/pause.py; all three pauses).

A control mutes the camera, for example to straighten the number ring, without the board
scoring misthrows. While paused the board makes no throw, takeout or bounce verdict — motion is
ignored. Resume waits for a still board and takes a fresh reference, so whatever moved (the ring,
the board) becomes the new baseline, but never adopts a dart: darts of the open visit stay on the
card, and a board it cannot tell about asks to be cleared. A pause never changes a score or a
stored label; `detection_paused` / `detection_resumed` go to the decision log."""
import json

import cv2
import numpy as np
from fastapi.testclient import TestClient

import trainer.params as params
from trainer import frames_io
from trainer.monitor_port import MonitorBase
from trainer.server import create_app
from trainer.tests._clock import FakeClock
from trainer.throw_source import Proposal

JSON = {"Content-Type": "application/json"}


def _board(darts: int = 0, *, ring: int = 0):
    """Three 720p cameras. `darts`: dark dart-sized bars (~300 px each at 320x180). `ring`: a grey
    patch of about `ring` px at 320x180 in the top-left corner — the number ring moved."""
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    for i in range(darts):
        for c in (0, 1, 2):
            cv2.rectangle(f[c], (500 + 200 * i, 300), (540 + 200 * i, 420), (20, 20, 20), -1)
    if ring:
        side = max(4, int(round(ring ** 0.5)) * 4)
        for c in (0, 1, 2):
            f[c][20:20 + side, 20:20 + side] = 120
    return f


class _Mon(MonitorBase):
    def __init__(self):
        self.board_now = _board()
        self.pending = None
        self.motion = 0
        self.last_peak = 0
        self.peak_since_ref = 0
        self.suppressed = []
        self.near = []

    def recent_board(self):
        return self.board_now

    def snapshot(self):
        return self.board_now

    def land(self, frames, peak: int = 900):
        self.board_now = frames
        self.pending = {"frames": frames, "flight": None, "peak": peak}

    def poll_event_bundle(self):
        b, self.pending = self.pending, None
        return b

    def pop_near_misses(self):
        out, self.near = self.near, []
        return out

    def suppress(self, seconds):
        self.suppressed.append(float(seconds))
        self.pending = None

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}


class _Model:
    source = "model"

    def __init__(self):
        self.seen_prev = []

    def propose(self, frames, prev=None):
        self.seen_prev.append(prev)
        return Proposal(contact_mm={"x": 0.0, "y": 80.0}, source="model")


def _mk(tmp_path, monkeypatch):
    monkeypatch.setenv("DT_STEP3", "off")
    monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 0.0, raising=False)
    monkeypatch.setattr(params, "IDLE_REF_EVERY_S", 0.0, raising=False)
    clock = FakeClock(monkeypatch)
    mon = _Mon()
    model = _Model()
    app = create_app(str(tmp_path), capture_fn=lambda: mon.board_now, ts_fn=lambda: "1",
                     throw_source=model, monitor=mon, batch_review=True)
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 9}}).status_code == 200
    pipe = cl.app.state.test_hooks["pipe"]
    clock.advance(2.0)                  # past the game-start lighting recapture
    cl.get("/poll")
    return cl, pipe, mon, model, clock


def _log(tmp_path, kind):
    rows = []
    for p in sorted(tmp_path.glob("events-*.jsonl")):
        rows += [json.loads(line) for line in open(p)]
    return [r for r in rows if r["type"] == kind]


def _throw(cl, mon, clock, frames):
    clock.advance(1.5)
    mon.land(frames)
    return cl.get("/poll").json()


def _pause(cl):
    r = cl.post("/detection/pause", headers=JSON, json={})
    assert r.status_code == 200, r.text
    return r.json()


def _resume(cl, clock, *, ticks=8):
    """Tap Resume, then let the board keep still long enough for the check to read it."""
    r = cl.post("/detection/resume", headers=JSON, json={})
    assert r.status_code == 200, r.text
    for _ in range(ticks):
        clock.advance(params.PAUSE_RESUME_QUIET_S * 0.6)
        cl.get("/poll")
    return cl.get("/status").json()


# ---- while paused -------------------------------------------------------------------------------


def test_while_paused_motion_makes_no_verdict(tmp_path, monkeypatch):
    """A hand at the board (a settle, a pulled-looking board, a dart-sized change) scores nothing,
    pulls nothing and flags no bounce-out. The status says the board is paused."""
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    _throw(cl, mon, clock, _board(1))
    assert len(pipe.st.held) == 1
    seen = len(model.seen_prev)
    v = _pause(cl)
    assert v["detection_pause"]["state"] == "paused"
    for frames in (_board(2), _board(0), _board(1, ring=400), _board(3)):
        out = _throw(cl, mon, clock, frames)
        assert out.get("paused") is True
        assert not out.get("event")
    assert len(pipe.st.held) == 1, "no dart held, none pulled while paused"
    assert len(model.seen_prev) == seen, "the model is never asked while paused"
    assert pipe.st.takeout_confirm is None and pipe.st.pending_takeout is None
    assert _log(tmp_path, "takeout") == []
    assert mon.suppressed, "the motion monitor is held quiet while paused"


def test_pause_is_logged_and_never_changes_the_score(tmp_path, monkeypatch):
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch)
    _throw(cl, mon, clock, _board(1))
    before = cl.get("/status").json()
    _pause(cl)
    clock.advance(42.0)
    cl.get("/poll")
    v = cl.get("/status").json()
    assert v["detection_pause"]["paused_s"] >= 42
    assert v["held"] == before["held"] and v["state"] == before["state"]
    (p,) = _log(tmp_path, "detection_paused")
    assert p["darts_down"] == 1
    after = _resume(cl, clock)
    assert after["detection_pause"] is None
    assert after["held"] == before["held"] and after["state"] == before["state"]
    (r,) = _log(tmp_path, "detection_resumed")
    assert r["paused_s"] >= 42
    assert r["outcome"] == "unchanged"


def test_detect_now_and_pull_are_refused_while_paused(tmp_path, monkeypatch):
    """Both photograph the board — with a hand in it. Corrections still work."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch)
    _throw(cl, mon, clock, _board(1))
    _pause(cl)
    assert cl.post("/detect").status_code == 409
    assert cl.post("/visit/new").status_code == 409
    assert cl.post("/review/clear").status_code == 409       # re-photographs the board as dart 1's reference
    pipe.st.takeout_snapshot = {"held": []}
    assert cl.post("/visit/resume").status_code == 409       # puts a reference back
    assert len(pipe.st.held) == 1


def test_no_anchor_is_written_while_paused(tmp_path, monkeypatch):
    """A deferred anchor write (a seat, a lighting recapture) would photograph the hand as the
    empty board."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch)
    anchor = pipe.st.empty_anchor
    _pause(cl)
    assert pipe.write_anchor(_board(0, ring=400), "confirmed_refresh") is False
    assert pipe.st.empty_anchor is anchor
    (s,) = [e for e in _log(tmp_path, "anchor_write_skipped") if e.get("reason") == "detection_paused"]
    assert s["who"] == "confirmed_refresh"


def test_pause_needs_a_game_in_play(tmp_path, monkeypatch):
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch)
    cl.post("/game/abandon", json={})
    assert cl.post("/detection/pause", headers=JSON, json={}).status_code == 409
    assert cl.request("POST", "/detection/pause", content=b"x", raw=True).status_code == 415


def test_a_new_game_ends_the_pause(tmp_path, monkeypatch):
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch)
    _pause(cl)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 9}})
    assert cl.get("/status").json()["detection_pause"] is None
    clock.advance(2.0)
    out = _throw(cl, mon, clock, _board(1))
    assert out.get("event") and len(pipe.st.held) == 1
    (r,) = _log(tmp_path, "detection_resumed")
    assert r["outcome"] == "game_changed"


# ---- resume, no dart of the visit standing ------------------------------------------------------


def test_resume_takes_the_moved_board_as_the_new_reference(tmp_path, monkeypatch):
    """The ring was straightened: a light-sized change on an empty board becomes the baseline —
    the live reference, the empty anchor and the round's stored reference (dart 1 is trained on
    its picture minus it) — and dart 1 is read against it."""
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    _pause(cl)
    moved = _board(0, ring=64)
    mon.board_now = moved
    v = _resume(cl, clock)
    assert v["detection_pause"] is None
    assert pipe.st.ref_frames is moved
    assert pipe.st.empty_anchor is moved
    stored, _ = frames_io.read_cam_verified(str(pipe.st.round_dir / "reference"), 0)
    assert int(stored[30, 30, 0]) == 120, "the stored round reference shows the moved ring"
    (r,) = _log(tmp_path, "detection_resumed")
    assert r["outcome"] == "rereferenced" and r["drift"] >= params._EMPTY_THRESH
    _throw(cl, mon, clock, _board(1, ring=64))
    assert model.seen_prev[-1] is moved
    assert len(pipe.st.held) == 1


def test_resume_waits_for_a_still_board(tmp_path, monkeypatch):
    """A hand still at the board: Resume says it is checking, then — the board never kept still —
    goes back to paused and says so. Nothing is adopted."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch)
    ref = pipe.st.ref_frames
    _pause(cl)
    mon.motion = params.RECONCILE_QUIET_PX + 100
    mon.board_now = _board(0, ring=64)
    r = cl.post("/detection/resume", headers=JSON, json={}).json()
    assert r["detection_pause"]["state"] == "checking"
    for _ in range(int(params.PAUSE_RESUME_MAX_S) + 2):
        clock.advance(1.0)
        cl.get("/poll")
    v = cl.get("/status").json()
    assert v["detection_pause"]["state"] == "paused"
    assert v["detection_pause"]["ask"] == "not_still"
    assert pipe.st.ref_frames is ref
    assert _log(tmp_path, "detection_resumed") == []
    assert _log(tmp_path, "detection_resume_refused")[0]["why"] == "not_still"


def test_a_dart_sized_change_on_an_empty_visit_asks_to_clear(tmp_path, monkeypatch):
    """Something dart-sized appeared while paused: never adopted as the empty board. Asked once;
    the second Resume is the player saying the board is clear — adopted, but the round's stored
    reference is not trusted for training (fail closed)."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch)
    ref = pipe.st.ref_frames
    _pause(cl)
    mon.board_now = _board(1)
    v = _resume(cl, clock)
    assert v["detection_pause"]["state"] == "paused"
    assert v["detection_pause"]["ask"] == "clear_board"
    assert pipe.st.ref_frames is ref
    (q,) = _log(tmp_path, "detection_resume_refused")
    assert q["why"] == "clear_board" and q["drift"] >= params.PAUSE_ADOPT_MAX
    cleared = _board(0, ring=400)            # the ring moved a lot; nothing in the board now
    mon.board_now = cleared
    v = _resume(cl, clock)
    assert v["detection_pause"] is None
    assert pipe.st.ref_frames is cleared and pipe.st.empty_anchor is cleared
    (r,) = _log(tmp_path, "detection_resumed")
    assert r["outcome"] == "cleared_by_player"
    assert pipe.st.round_ref["state"] == "dirty" and pipe.st.round_ref["opener"] == "pause_resume"


# ---- resume, darts of the visit standing --------------------------------------------------------


def test_resume_with_darts_standing_keeps_them(tmp_path, monkeypatch):
    """Two darts in, the ring nudged: the darts stay on the card, nothing is pulled, the next dart
    is read against the board as it is now — and, its stored picture-before being from before the
    pause, it is stamped so training leaves it out."""
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    _throw(cl, mon, clock, _board(1))
    _throw(cl, mon, clock, _board(2))
    assert len(pipe.st.held) == 2
    _pause(cl)
    now = _board(2, ring=64)
    mon.board_now = now
    v = _resume(cl, clock)
    assert v["detection_pause"] is None
    assert len(pipe.st.held) == 2 and _log(tmp_path, "takeout") == []
    assert pipe.st.empty_anchor is not now, "a board with darts in is never the empty anchor"
    (r,) = _log(tmp_path, "detection_resumed")
    assert r["outcome"] == "visit_kept" and r["darts_down"] == 2
    _throw(cl, mon, clock, _board(3, ring=64))
    assert model.seen_prev[-1] is now
    assert len(pipe.st.held) == 3
    assert cl.post("/visit/commit").status_code == 200
    rows = pipe.ctx.stats.throws(pipe.st.run_id)
    assert [bool(t["context"].get("after_pause")) for t in rows[-3:]] == [False, False, True]


def test_resume_with_darts_on_an_unchanged_board_needs_nothing(tmp_path, monkeypatch):
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    _throw(cl, mon, clock, _board(1))
    before = pipe.prev_frames()
    _pause(cl)
    _resume(cl, clock)
    (r,) = _log(tmp_path, "detection_resumed")
    assert r["outcome"] == "unchanged"
    assert pipe.prev_frames() is before
    _throw(cl, mon, clock, _board(2))
    assert cl.post("/visit/commit").status_code == 200
    rows = pipe.ctx.stats.throws(pipe.st.run_id)
    assert not any(t["context"].get("after_pause") for t in rows)


def test_resume_with_darts_and_a_board_it_cannot_read_asks_to_clear(tmp_path, monkeypatch):
    """The darts were pulled (or the board moved a lot) while paused: the board cannot tell which.
    Fail closed — still paused, the darts stay on the card, the player is asked to pull. The next
    Resume is the pull: the visit's darts count, the board opens the next visit on the empty board."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch)
    _throw(cl, mon, clock, _board(1))
    _throw(cl, mon, clock, _board(2))
    score_before = cl.get("/status").json()["preview_state"]
    _pause(cl)
    mon.board_now = _board(0, ring=400)       # darts out AND the ring moved a lot: cannot tell
    v = _resume(cl, clock)
    assert v["detection_pause"]["state"] == "paused"
    assert v["detection_pause"]["ask"] == "pull_darts"
    assert len(pipe.st.held) == 2
    out = _throw(cl, mon, clock, _board(0, ring=400))
    assert out.get("paused") is True and len(pipe.st.held) == 2
    v = _resume(cl, clock)
    assert v["detection_pause"] is None
    assert pipe.st.held == [] and pipe.st.throw_in_visit == 0
    assert v["state"]["score"] == score_before["score"], "the pull commits what was on the card"
    (r,) = _log(tmp_path, "detection_resumed")
    assert r["outcome"] == "pulled"
    assert _log(tmp_path, "visit_new")


def test_a_board_without_detection_has_nothing_to_pause(tmp_path, monkeypatch):
    monkeypatch.setenv("DT_STEP3", "off")
    app = create_app(str(tmp_path), capture_fn=_board, ts_fn=lambda: "1", monitor=None,
                     batch_review=False)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 9}})
    r = cl.post("/detection/pause", headers=JSON, json={})
    assert r.status_code == 409 and "no dart detection" in r.json()["detail"]


def test_darts_the_count_does_not_hold_are_never_adopted(tmp_path, monkeypatch):
    """A pull executed at the confirm ceiling left two darts in: the count says 0, the visit
    reference shows the darts, the round's reference waits to read empty. A ring nudge reads small
    against that reference — but never makes the darts the empty board."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch)
    anchor = pipe.st.empty_anchor
    mon.board_now = _board(2)
    pipe.do_takeout(_board(2), "pull (content toward anchor)", {"empty_change": 700})
    assert pipe.st.round_ref["state"] == "pending" and pipe.darts_down_now() == 0
    _pause(cl)
    mon.board_now = _board(2, ring=64)
    v = _resume(cl, clock)
    assert v["detection_pause"]["ask"] == "clear_board"
    assert pipe.st.empty_anchor is anchor
    assert pipe.st.round_ref["state"] == "pending"
    assert _log(tmp_path, "detection_resumed") == []


def test_a_full_visit_waiting_for_its_pull_is_a_standing_visit(tmp_path, monkeypatch):
    """awaiting_pull: the game moved on under standing darts. Resume keeps them; no anchor write."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch)
    anchor = pipe.st.empty_anchor
    pipe.st.ref_frames = _board(3)
    pipe.st.awaiting_pull = True
    _pause(cl)
    now = _board(3, ring=64)
    mon.board_now = now
    _resume(cl, clock)
    (r,) = _log(tmp_path, "detection_resumed")
    assert r["outcome"] == "visit_kept"
    assert pipe.st.empty_anchor is anchor and pipe.prev_frames() is now


def test_darts_pulled_while_paused_on_a_board_that_reads_empty_are_the_pull(tmp_path, monkeypatch):
    """The board reads empty against its anchor: the pull is one the board can see — the first
    Resume runs it (the darts count as they stood on the card)."""
    cl, pipe, mon, _model, clock = _mk(tmp_path, monkeypatch)
    _throw(cl, mon, clock, _board(1))
    _pause(cl)
    mon.board_now = _board(0)
    v = _resume(cl, clock)
    assert v["detection_pause"] is None
    assert pipe.st.held == [] and pipe.st.throw_in_visit == 0
    (r,) = _log(tmp_path, "detection_resumed")
    assert r["outcome"] == "pulled" and not r["cleared"]
