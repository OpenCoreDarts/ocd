"""A dart's record id (capture -tNN, dart_index, throw-NN folder, prev_frame) after /undo, a
failed tournament-journal write and ↩ Revert pull.

0.11.40 made a round's record ids skip every id the round had used, so a revert's restored darts
keep their own ids. But /undo never gave the undone id back: undo dart 2 and rethrow, and the new
dart became t03 with prev_frame "throw-02" — a folder /undo had just deleted and never uploaded.
Training drops a throw whose prev frame is missing, and central sees a [1, 3] visit."""
import json
from pathlib import Path

from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_bounce import _frames
from trainer.tests.test_removed_dart_record import _Sub, _Walk, _removed


def _cl(tmp_path, batch=False, rounds=5):
    sub = _Sub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", throw_source=_Walk(),
                     batch_review=batch, submitter=sub)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": rounds}})
    return cl, sub


def _label(st, n):
    return json.loads((Path(st.round_dir) / ("throw-%02d" % n) / "label.json").read_text())


def _darts(sub):
    return [(t["capture_id"][-3:], t["dart_index"], t["proposed_mm"]["y"])
            for t in sub.throws if t.get("dart_index")]


def test_undo_then_rethrow_before_the_flush_reuses_the_id_with_a_valid_prev(tmp_path):
    cl, sub = _cl(tmp_path)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/detect")
    assert cl.post("/undo").status_code == 200           # dart 2 never left the rig
    assert not (Path(st.round_dir) / "throw-02").exists()
    cl.post("/detect")                                    # the rethrow is dart 2 again
    lab = _label(st, 2)
    assert lab["dart_index"] == 2 and lab["prev_frame"] == "throw-01"
    assert (Path(st.round_dir) / lab["prev_frame"]).exists()
    assert not (Path(st.round_dir) / "throw-03").exists()
    cl.post("/detect")
    assert _label(st, 3)["prev_frame"] == "throw-02"
    cl.post("/visit/new")
    assert _darts(sub) == [("t01", 1, 51.0), ("t02", 2, 53.0), ("t03", 3, 54.0)]


def test_undo_of_the_first_dart_gives_back_t01_and_the_reference(tmp_path):
    cl, sub = _cl(tmp_path)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/undo")
    cl.post("/detect")
    assert _label(st, 1)["prev_frame"] == "reference"
    cl.post("/visit/new")
    assert _darts(sub) == [("t01", 1, 52.0)]


def test_undo_after_the_flush_gets_a_fresh_id_and_points_at_a_present_record(tmp_path):
    """Game over flushes the visit: t03 is on central. Undo + rethrow must never relabel it — the
    new dart takes t04, and its prev is the dart before it (t02), not the deleted throw-03."""
    cl, sub = _cl(tmp_path, rounds=1)
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    assert st.finished and len(_darts(sub)) == 3          # flushed at game over
    assert cl.post("/undo").status_code == 200
    cl.post("/detect")
    lab = _label(st, 4)
    assert lab["dart_index"] == 4 and lab["prev_frame"] == "throw-02"
    assert (Path(st.round_dir) / "throw-02").exists()
    d = _darts(sub)
    assert ("t04", 4, 54.0) in d
    assert [x for x in d if x[0] == "t03"] == [("t03", 3, 53.0)]   # never relabelled


def test_a_removed_darts_prev_never_names_an_undone_record(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/detect")
    assert cl.post("/visit/commit").status_code == 200   # ✓ Confirm: t01, t02
    assert cl.post("/undo").status_code == 200            # t02 undone (never uploaded)
    cl.post("/detect")
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    (m,) = _removed(sub)
    assert m["prev_capture_id"] == "%s-r%04d-t01" % (st.session_dir.name, st.round_idx)


class _FailingJournal:
    """A live tournament whose journal write fails once (score.py's PipelineConflict path)."""

    def __init__(self):
        self.fail = False

    def live(self):
        return {}

    def on_throw(self, *a, **k):
        if self.fail:
            self.fail = False
            raise OSError("disk full")

    def __getattr__(self, name):
        return lambda *a, **k: None


def test_a_failed_journal_write_gives_the_id_back(tmp_path):
    cl, sub = _cl(tmp_path)
    st = cl.app.state.ctx.st
    j = _FailingJournal()
    cl.app.state.ctx.tournaments = j
    cl.post("/detect")
    j.fail = True
    cl.post("/detect")                                    # dart 2 NOT recorded (503)
    assert st.throw_in_visit == 1
    assert st.record_last == 1 and st.record_used == {1}
    cl.post("/detect")
    lab = _label(st, 2)
    assert lab["prev_frame"] == "throw-01"


# ── ↩ Revert pull when the flush holds more than the card ───────────

def _revert(cl):
    pipe = cl.app.state.pipe
    pipe.do_takeout(_frames(), "test", {})
    assert cl.post("/visit/resume").status_code == 200


def _by_id(sub):
    """capture id -> every label central was sent under it (a relabel must keep the dart)."""
    out = {}
    for t in sub.throws:
        if t.get("dart_index"):
            out.setdefault(t["capture_id"][-3:], set()).add(t["confirmed_mm"]["y"])
    return out


def test_a_revert_after_a_typed_in_dart_pairs_the_card_by_folder(tmp_path):
    """Dart 1 typed in (/throw commits it at once), darts 2-3 held, pull: the flush carries three
    throws but the card only two, so 0.11.40 could not pair them ("visit_resume_ids_unpaired") and
    left every id spent — the re-committed darts became t04/t05 while t02/t03 stayed on central
    with nothing voiding them. They pair by FOLDER: the flushed throws the snapshot did not already
    hold are the card's, in order."""
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    sess = st.session_dir.name
    assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 40.0}}).status_code == 200
    cl.post("/detect")
    cl.post("/detect")
    _revert(cl)
    rnd = st.round_idx
    assert [h.get("record_index") for h in st.held] == [2, 3]
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    (m,) = _removed(sub)
    assert m["voided_capture_id"] == "%s-r%04d-t02" % (sess, rnd)
    assert m["prev_capture_id"] == "%s-r%04d-t01" % (sess, rnd)
    assert cl.post("/visit/commit").status_code == 200
    cl.post("/visit/new")
    ids = _by_id(sub)
    assert set(ids) == {"t01", "t02", "t03"}, ids             # no t04: nothing duplicated
    assert all(len(v) == 1 for v in ids.values()), ids        # no id got another dart's label
    assert ids["t03"] == {52.0}


def test_an_unpairable_revert_never_hands_out_a_flushed_id(tmp_path):
    """When the flush cannot be matched to the card at all, the restored darts take fresh ids:
    relabelling by position would put a dart's label on another dart's frames as soon as one is
    removed (the 0.11.40 bug). The event says which round, so a cleanup can find both copies."""
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    for _ in range(2):
        cl.post("/detect")
    pipe = cl.app.state.pipe
    pipe.do_takeout(_frames(), "test", {})
    st.last_flushed = {}                                       # the flush is not the card's
    assert cl.post("/visit/resume").status_code == 200
    assert [h.get("record_index") for h in st.held] == [None, None]
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    cl.post("/visit/commit")
    cl.post("/visit/new")
    ids = _by_id(sub)
    assert all(len(v) == 1 for v in ids.values()), ids
    assert set(ids) == {"t01", "t02", "t03"}, ids             # t03 = the kept dart, fresh id


def test_undo_after_a_revert_never_gives_back_an_id_the_pull_flushed(tmp_path):
    """The revert puts the flushed darts back into visit_buf: being its tail is then NOT "never
    left the rig". Undo + rethrow must take a fresh id, never relabel the uploaded t03."""
    cl, sub = _cl(tmp_path)
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    _revert(cl)
    assert cl.post("/undo").status_code == 200
    cl.post("/detect")
    # 0.11.43: the folder is KEPT — the pull's upload job owns it — and central gets a void for t03
    # (test_stats_followups_0_11_43). Deleting it here stranded the job ("frames gone").
    assert (Path(st.round_dir) / "throw-03").exists()
    assert json.loads((Path(st.round_dir) / "throw-03" / "label.json").read_text())["undone"] is True
    assert _label(st, 4)["prev_frame"] == "throw-02"
    cl.post("/visit/new")
    ids = _by_id(sub)
    assert ids["t03"] == {53.0} and ids["t04"] == {54.0}, ids


def test_undo_of_a_typed_in_dart_restored_by_a_revert_keeps_its_id_spent(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 40.0}}).status_code == 200
    cl.post("/detect")
    cl.post("/detect")
    _revert(cl)
    cl.post("/review/remove", json={"idx": 1, "reason": "phantom"})
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    assert cl.post("/undo").status_code == 200            # the typed-in t01, already on central
    assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 41.0}}).status_code == 200
    cl.post("/visit/new")
    ids = _by_id(sub)
    assert ids["t01"] == {40.0}, ids                       # never relabelled
    assert all(len(v) == 1 for v in ids.values()), ids


# ── a SECOND ↩ Revert pull of the same round ─────────────────
# 0.11.41 paired the card with the flushed throws sorted by dart_index. After one revert that is
# no longer the card's order: a dart added in front of a restored one commits FIRST but takes a
# HIGHER id. The second revert then handed every dart another dart's id, and central — which keeps
# the frames it has and takes only the label — stored one dart's label on another dart's frames.

def test_a_second_revert_with_a_dart_added_in_front_keeps_every_id_on_its_own_dart(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    cl.post("/detect")
    cl.post("/detect")                                # A, B on the card
    _revert(cl)                                       # pull (t01, t02), revert
    assert cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 99.0},
                                        "idx": 0}).status_code == 200   # D in front
    _revert(cl)                                       # pull (D, A, B), revert again
    cl.post("/visit/commit")
    cl.post("/visit/new")
    ids = _by_id(sub)
    assert ids and all(len(v) == 1 for v in ids.values()), ids


def test_a_second_revert_then_remove_voids_the_removed_darts_own_throw(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    for _ in range(3):
        cl.post("/detect")                            # A, B, C
    _revert(cl)
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})      # A goes (t01)
    cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 99.0}, "idx": 0})   # D in front
    _revert(cl)                                       # pull (D, B, C), revert again
    st = cl.app.state.ctx.st
    d = st.held[0]
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})      # D goes
    voided = [m["voided_capture_id"] for m in _removed(sub) if m.get("voided_capture_id")]
    assert voided[-1] == d["flushed_capture_id"]      # D's own throw, never B's valid one
    d_throw = [t for t in sub.throws if t["capture_id"] == voided[-1]]
    assert {t["confirmed_mm"]["y"] for t in d_throw} == {99.0}
    cl.post("/visit/commit")
    cl.post("/visit/new")
    ids = _by_id(sub)
    assert all(len(v) == 1 for v in ids.values()), ids


def test_a_card_whose_stamps_disagree_with_the_flush_is_left_unpaired():
    """Fail closed: a held dart that already carries a record id other than the one the flush
    gives it means the pairing is wrong — stamp nothing, the caller logs it as unpaired."""
    from types import SimpleNamespace

    from trainer.pipeline.score import restore_record_ids
    rd = "/x/round-0001"
    flushed = {rd + "/throw-01": {"dart_index": 1, "capture_id": "s-r0001-t01"},
               rd + "/throw-02": {"dart_index": 2, "capture_id": "s-r0001-t02"}}
    st = SimpleNamespace(record_round=rd, record_used={1, 2}, record_last=2, last_flushed=flushed)
    held = [{"record_index": 2}, {"record_index": 1}]
    snap = {"round_dir": rd, "history": [], "visit_buf": [], "held": held, "n_flushed": 2}
    assert restore_record_ids(st, snap) is False
    assert [h["record_index"] for h in held] == [2, 1]
    assert not any("flushed_capture_id" in h for h in held)
