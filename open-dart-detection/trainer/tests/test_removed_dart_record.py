"""A dart removed from the review card (👻 Phantom) is a first-class uploaded record.
Before, it existed only as a `review_remove` decision-log
event, so central's acceptance never saw a phantom. It is KEPT and FLAGGED — never a throw: not in
the game, not in stats.db, and its upload is shaped so that no central can store it as a dart."""
import json
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from trainer.central_client import Submitter
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.tests.test_bounce import Model, RecordingSubmitter, _frames
from trainer.tests.test_central_client import FakeClient
from trainer.throw_source import Proposal


class _Sub(RecordingSubmitter):
    def __init__(self):
        super().__init__()
        self.dirs = []

    def submit_throw(self, meta, throw_dir):
        self.throws.append(meta)
        self.dirs.append(throw_dir)


def _cl(tmp_path):
    sub = _Sub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", throw_source=Model(),
                     batch_review=True, submitter=sub)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    return cl, sub


def _removed(sub):
    return [m for m in sub.throws if m.get("record") == "removed_dart"]


def test_a_removed_phantom_is_queued_with_its_frames_and_flags(tmp_path):
    cl, sub = _cl(tmp_path)
    st = cl.app.state.ctx.st
    assert cl.post("/detect").status_code == 200
    before = cl.get("/status").json()["state"]["score"]
    r = cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    assert r.status_code == 200, r.text
    (m,) = _removed(sub)
    assert m["reason"] == "phantom" and m["trigger"] == "model"
    assert m["dart_origin"] == "detected"
    assert m["proposed_mm"] == {"x": 0.0, "y": 50.0}
    assert m["confidence"] == pytest.approx(0.7)
    assert m["held_idx"] == 0 and m["committed_before"] == 0
    assert m["prev_capture_id"] == "%s-r%04d-ref" % (st.session_dir.name, st.round_idx)
    assert m["capture_id"].startswith("%s-r%04d-rm" % (st.session_dir.name, st.round_idx))
    assert m["run_id"] and m["session_id"] == st.session_dir.name
    assert "calibration_id" in m and "model_version" in m
    assert m["held_ts"] and m["removed_ts"] >= m["held_ts"]
    assert "game_mode" not in m, "a removed dart must never validate as a throw"
    assert "removed" in m["tags"] and "phantom" in m["tags"]
    td = Path(sub.dirs[-1])
    assert td.name == "removed-" + m["capture_id"].rsplit("-rm", 1)[1]
    lab = json.loads((td / "label.json").read_text())
    assert lab["record"] == "removed_dart" and lab["reason"] == "phantom"
    assert len([p for p in td.iterdir() if p.name.startswith("cam")]) >= 3
    # never a dart: the game and the board's own stats are untouched
    assert cl.get("/status").json()["state"]["score"] == before
    assert cl.app.state.ctx.stats.throws(st.run_id) == []


def test_two_removals_in_one_round_get_their_own_records(tmp_path):
    cl, sub = _cl(tmp_path)
    cl.post("/detect")
    cl.post("/detect")
    cl.post("/review/remove", json={"idx": 1, "reason": "phantom"})
    cl.post("/review/remove", json={"idx": 0, "reason": "remove"})
    ms = _removed(sub)
    assert len({m["capture_id"] for m in ms}) == 2
    assert [m["reason"] for m in ms] == ["phantom", "remove"]
    assert ms[0]["prev_capture_id"] is None          # dart 2 had dart 1 before it on the card
    assert ms[0]["held_idx"] == 1


def test_a_removed_dart_never_reaches_a_visit_upload(tmp_path):
    cl, sub = _cl(tmp_path)
    cl.post("/detect")
    cl.post("/detect")
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    assert cl.post("/visit/commit").status_code == 200
    cl.post("/visit/new")
    darts = [m for m in sub.throws if m.get("dart_index")]
    assert len(darts) == 1                            # only the dart that stayed
    assert all(m.get("record") is None for m in darts)


# ── the outbox ──────────────────────────────────────────────────────────────────────────

class _Client(FakeClient):
    def __init__(self, status=None):
        super().__init__()
        self.removed, self.status = [], status

    def submit_removed(self, meta, throw_dir):
        if self.status:
            resp = type("R", (object,), {"status_code": self.status})()
            raise httpx.HTTPStatusError(str(self.status), request=None, response=resp)
        self.removed.append((meta, throw_dir))
        return {"ok": True}


def _job(tmp_path, s):
    td = tmp_path / "r1" / "removed-01"
    td.mkdir(parents=True)
    (td / "cam0.png").write_bytes(b"x")
    (td / "label.json").write_text("{}")
    s.submit_throw({"record": "removed_dart", "capture_id": "s-r0001-rm01"}, str(td))
    return td


def test_the_outbox_sends_a_removed_dart_to_its_own_endpoint(tmp_path):
    c = _Client()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    td = _job(tmp_path, s)
    assert s.flush() == 1
    assert c.throws == [], "never through /v1/throws"
    assert len(c.removed) == 1 and s.pending() == 0
    assert not td.exists()                            # central has it: the rig's copy is freed


def test_an_old_central_keeps_the_removed_dart_queued_and_does_not_block(tmp_path):
    c = _Client(status=404)
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    td = _job(tmp_path, s)
    t2 = tmp_path / "r1" / "throw-01"
    t2.mkdir()
    (t2 / "label.json").write_text("{}")
    s.submit_throw({"capture_id": "s-r0001-t01"}, str(t2))
    assert s.flush() == 1                             # the throw behind it still went
    assert len(c.throws) == 1 and s.pending() == 1    # the removed dart is KEPT, not dropped
    assert td.exists() or any((tmp_path / "spill").glob("*")), "frames kept"
    assert s.oldest_age_s() is None, "a deferred job must not read as a stalled queue"
    c.status = None                                   # central deployed
    assert s.flush() == 0                             # deferred: not retried at once
    assert s.flush(now=time.time() + 4000) == 1
    assert len(c.removed) == 1 and s.pending() == 0


def _real_cl(tmp_path, client):
    sub = Submitter(client, Outbox(str(tmp_path / "ob")), auto_flush=False)
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", throw_source=Model(),
                     batch_review=True, submitter=sub)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    return cl, sub


def test_a_second_removal_after_the_first_was_sent_gets_its_own_id(tmp_path):
    """The uploader frees a sent folder: a first-free-slot counter would reuse the first id, and
    central would answer "idempotent" for the second phantom — lost."""
    c = _Client()
    cl, sub = _real_cl(tmp_path, c)
    cl.post("/detect")
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    assert sub.flush() >= 1 and len(c.removed) == 1
    cl.post("/detect")
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    sub.flush()
    assert len(c.removed) == 2
    assert c.removed[0][0]["capture_id"] != c.removed[1][0]["capture_id"]


def test_a_second_removal_after_the_first_was_deferred_keeps_its_own_frames(tmp_path):
    c = _Client(status=404)
    cl, sub = _real_cl(tmp_path, c)
    cl.post("/detect")
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    sub.flush()                                         # deferred: spilled, folder moved
    cl.post("/detect")
    cl.post("/review/remove", json={"idx": 0, "reason": "remove"})
    sub.flush()
    c.status = None
    sub.flush(now=time.time() + 4000)
    assert sorted(m["reason"] for m, _ in c.removed) == ["phantom", "remove"]
    assert len({m["capture_id"] for m, _ in c.removed}) == 2
    assert len({d for _, d in c.removed}) == 2          # two folders, not one re-pointed twice


# ── ───────────────────────────────────────────────────────────────────

class _Walk:
    """A model whose every dart lands at a new spot, so labels say WHICH dart they belong to."""
    source = "model"

    def __init__(self):
        self.i = 0

    def propose(self, frames, prev=None):
        self.i += 1
        return Proposal(contact_mm={"x": 0.0, "y": 50.0 + self.i}, source="model", confidence=0.7)


def _walk_cl(tmp_path):
    sub = _Sub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", throw_source=_Walk(),
                     batch_review=True, submitter=sub)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 5}})
    return cl, sub


def test_after_a_confirm_the_board_before_slot_0_is_the_last_committed_dart(tmp_path):
    """✓ Confirm commits held darts mid-visit: a phantom in card slot 0 after two confirmed darts
    stood on a board with two darts, not on the empty reference."""
    cl, sub = _walk_cl(tmp_path)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/detect")
    assert cl.post("/visit/commit").status_code == 200        # ✓ Confirm: two darts committed
    cl.post("/detect")
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    (m,) = _removed(sub)
    assert m["held_idx"] == 0 and m["committed_before"] == 2
    assert m["prev_capture_id"] == "%s-r%04d-t02" % (st.session_dir.name, st.round_idx)
    assert "n_held_before" not in m


def test_the_board_before_is_unknown_for_a_later_slot(tmp_path):
    cl, sub = _walk_cl(tmp_path)
    cl.post("/detect")
    cl.post("/detect")
    cl.post("/review/remove", json={"idx": 1, "reason": "phantom"})
    (m,) = _removed(sub)
    assert m["prev_capture_id"] is None and m["committed_before"] == 0


def _revert(cl):
    pipe = cl.app.state.pipe
    pipe.do_takeout(_frames(), "test", {})
    assert cl.post("/visit/resume").status_code == 200


def test_removing_a_dart_brought_back_by_a_revert_names_the_throw_it_voids(tmp_path):
    """↩ Revert pull then 👻: the dart already went to central as a throw. The record says so, and
    the darts that stay keep THEIR capture ids — before, every later dart shifted one id down and
    its label was written over the removed dart's frames (t01 got dart 2's label)."""
    cl, sub = _walk_cl(tmp_path)
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    _revert(cl)
    sess, rnd = st.session_dir.name, st.round_idx
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    (m,) = _removed(sub)
    assert m["was_flushed"] is True
    assert m["voided_capture_id"] == "%s-r%04d-t01" % (sess, rnd)
    assert cl.post("/visit/commit").status_code == 200
    cl.post("/visit/new")
    darts = [(t["capture_id"][-3:], t["proposed_mm"]["y"]) for t in sub.throws if t.get("dart_index")]
    assert darts[:3] == [("t01", 51.0), ("t02", 52.0), ("t03", 53.0)]          # the first flush
    assert darts[3:] == [("t02", 52.0), ("t03", 53.0)], darts                  # re-commit: own ids


def test_a_dart_added_after_a_revert_does_not_take_a_restored_darts_id(tmp_path):
    cl, sub = _walk_cl(tmp_path)
    for _ in range(2):
        cl.post("/detect")
    _revert(cl)
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}})
    cl.post("/visit/commit")
    cl.post("/visit/new")
    later = [t for t in sub.throws if t.get("dart_index")][2:]
    ids = [t["capture_id"][-3:] for t in later]
    assert len(set(ids)) == 2 and "t01" not in ids, ids      # t01 is the voided phantom's
    by = {t["capture_id"][-3:]: t for t in later}
    assert by["t02"]["proposed_mm"]["y"] == 52.0


def test_an_unrestored_removal_is_not_flushed(tmp_path):
    cl, sub = _walk_cl(tmp_path)
    cl.post("/detect")
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    (m,) = _removed(sub)
    assert m["was_flushed"] is False and m["voided_capture_id"] is None


# ── the outbox against an old central ─────────────────────────────────────────────────

class _Counting(_Client):
    def __init__(self, status=None, caps=None):
        super().__init__(status)
        self.calls = 0
        self.caps = caps

    def submit_removed(self, meta, throw_dir):
        self.calls += 1
        return super().submit_removed(meta, throw_dir)

    def takes_removed(self):
        return self.caps


def _rm_job(tmp_path, s, n):
    td = tmp_path / "r1" / ("removed-%d" % n)
    td.mkdir(parents=True)
    (td / "label.json").write_text("{}")
    s.submit_throw({"record": "removed_dart", "capture_id": "s-r0001-rm%d" % n}, str(td))


def test_a_central_that_says_it_has_no_removed_endpoint_is_not_uploaded_to(tmp_path):
    c = _Counting(caps=False)
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    _rm_job(tmp_path, s, 1)
    assert s.flush() == 0 and c.calls == 0 and s.pending() == 1


def test_one_404_defers_every_removed_dart_of_the_pass(tmp_path):
    c = _Counting(status=404)
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    for n in (1, 2, 3):
        _rm_job(tmp_path, s, n)
    s.flush()
    assert c.calls == 1, "the frames of a whole backlog re-sent against a central that lacks the route"
    assert s.pending() == 3


def test_a_deferred_removed_dart_goes_behind_the_throws(tmp_path):
    c = _Counting(status=404)
    ob = Outbox(str(tmp_path))
    s = Submitter(c, ob, auto_flush=False)
    _rm_job(tmp_path, s, 1)
    s.flush()                                          # deferred
    t = tmp_path / "r1" / "throw-01"
    t.mkdir()
    (t / "label.json").write_text("{}")
    s.submit_throw({"capture_id": "s-r0001-t01"}, str(t))
    kinds = [(ob.load(p)["payload"]["meta"].get("record")) for p in ob.pending()]
    assert kinds == [None, "removed_dart"], kinds


# ── a correction is newer than the throw it corrects ───────────────────────────────────

def test_a_throw_carries_a_label_ts_and_a_correction_raises_it(tmp_path):
    cl, sub = _walk_cl(tmp_path)
    cl.post("/detect")
    cl.post("/visit/commit")
    first = dict(cl.app.state.ctx.st.visit_buf[-1]["meta"])
    assert first["label_ts"] > 0
    assert cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 100.0}}).status_code == 200
    cl.post("/visit/new")
    (t,) = [m for m in sub.throws if m.get("dart_index")]
    assert t["label_ts"] > first["label_ts"] and t["score"] == "T20"
