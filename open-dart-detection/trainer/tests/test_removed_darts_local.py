"""Every removed-dart record is also a row in the board's own stats.db.

Before, a removed dart lived in a ramdisk folder and an upload job: a board with no central wrote
the folder, queued nothing, and lost it at the next reboot — so it could never count a phantom.
One record, two sinks: the row is written whether or not a central exists, and it is the same
record central gets."""
import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_bounce import _frames
from trainer.tests.test_record_ids import _revert
from trainer.tests.test_removed_dart_record import _Sub, _Walk, _removed
from trainer.tests.test_stats_followups_0_11_43 import _unpaired_revert


def _cl(tmp_path, central: bool, *, batch=True, config=None):
    sub = _Sub() if central else None
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", throw_source=_Walk(),
                     batch_review=batch, submitter=sub)
    cl = TestClient(app)
    assert app.state.ctx.submitter.configured is central
    assert cl.post("/game/new", json={"mode": "count_up", "config": config or {"rounds": 5}}).status_code == 200
    return cl, sub


def _rows(cl):
    return cl.app.state.ctx.stats.removed_darts()


def _tid(st, n, rnd):
    return "%s-r%04d-t%02d" % (st.session_dir.name, rnd, n)


def _same_as_central(cl, sub):
    """With a central, the rows are exactly the records it was sent — same ids, same facts."""
    if sub is None:
        return
    sent = _removed(sub)
    rows = _rows(cl)
    key = ("capture_id", "reason", "dart_origin", "voided_capture_id", "run_id", "removed_ts", "held_ts")
    assert [tuple(r[k] for k in key) for r in rows] == [tuple(m.get(k) for k in key) for m in sent]


both = pytest.mark.parametrize("central", [False, True], ids=["no-central", "central"])


@both
def test_a_phantom_a_removed_dart_and_a_legacy_bounce_are_one_row_each(tmp_path, central):
    cl, sub = _cl(tmp_path, central)
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    assert cl.post("/review/remove", json={"idx": 2, "reason": "bounce"}).status_code == 200
    assert cl.post("/review/remove", json={"idx": 1, "reason": "remove"}).status_code == 200
    assert cl.post("/review/remove", json={"idx": 0, "reason": "phantom"}).status_code == 200
    rows = _rows(cl)
    assert [r["reason"] for r in rows] == ["bounce", "remove", "phantom"]
    assert all(r["dart_origin"] == "detected" and r["trigger"] == "model" for r in rows)
    assert all(r["voided_capture_id"] is None and r["rig_id"] == "dev" for r in rows)
    assert all(r["run_id"] == st.run_id and r["round_idx"] == st.round_idx for r in rows)
    assert [r["held_idx"] for r in rows] == [2, 1, 0]
    assert all(r["removed_ts"] and r["held_ts"] and r["proposed_y_mm"] is not None for r in rows)
    assert len({r["capture_id"] for r in rows}) == 3
    assert cl.app.state.ctx.stats.throws(st.run_id) == [], "a removed dart is never a dart of the game"
    _same_as_central(cl, sub)


@both
def test_a_dart_the_player_typed_in_and_removed_says_whose_it_was(tmp_path, central):
    cl, sub = _cl(tmp_path, central)
    assert cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 60.0}}).status_code == 200
    assert cl.post("/review/remove", json={"idx": 0, "reason": "remove"}).status_code == 200
    (r,) = _rows(cl)
    assert r["dart_origin"] == "added_by_player" and r["reason"] == "remove"
    _same_as_central(cl, sub)


@both
def test_an_undo_after_the_flush_is_a_row_that_names_its_throw(tmp_path, central):
    cl, sub = _cl(tmp_path, central, batch=False, config={"rounds": 1})
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    assert st.finished
    rnd = st.round_idx
    assert cl.post("/undo").status_code == 200
    (r,) = _rows(cl)
    assert r["reason"] == "undone" and r["voided_capture_id"] == _tid(st, 3, rnd)
    assert r["dart_origin"] == "detected" and r["held_idx"] is None
    throws = cl.app.state.ctx.stats.throws_with_rig()
    assert [(t["capture_id"], t["voided"]) for t in throws] == [
        (_tid(st, 1, rnd), 0), (_tid(st, 2, rnd), 0), (_tid(st, 3, rnd), 1)]
    _same_as_central(cl, sub)


@both
def test_an_undo_of_a_dart_that_never_left_the_board_is_no_row(tmp_path, central):
    cl, sub = _cl(tmp_path, central, batch=False)
    cl.post("/detect")
    cl.post("/detect")
    assert cl.post("/undo").status_code == 200
    assert _rows(cl) == []
    _same_as_central(cl, sub)


@both
def test_clear_is_one_cleared_row_per_held_dart(tmp_path, central):
    cl, sub = _cl(tmp_path, central)
    cl.post("/detect")
    cl.post("/detect")
    assert cl.post("/review/clear").status_code == 200
    rows = _rows(cl)
    assert [(r["reason"], r["held_idx"], r["voided_capture_id"]) for r in rows] == [
        ("cleared", 0, None), ("cleared", 1, None)]
    _same_as_central(cl, sub)


@both
def test_a_reverted_dart_removed_as_a_phantom_names_the_throw_it_voids(tmp_path, central):
    cl, sub = _cl(tmp_path, central)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/detect")
    rnd = st.round_idx
    _revert(cl)
    assert cl.post("/review/remove", json={"idx": 1, "reason": "phantom"}).status_code == 200
    (r,) = _rows(cl)
    assert r["reason"] == "phantom" and r["voided_capture_id"] == _tid(st, 2, rnd)
    _same_as_central(cl, sub)


@both
def test_an_unpaired_revert_then_the_pull_is_one_superseded_row_per_original(tmp_path, central):
    cl, sub = _cl(tmp_path, central)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/detect")
    rnd = st.round_idx
    _unpaired_revert(cl)
    cl.post("/visit/commit")
    cl.post("/visit/new")
    rows = _rows(cl)
    assert [r["reason"] for r in rows] == ["superseded", "superseded"]
    assert sorted(r["voided_capture_id"] for r in rows) == [_tid(st, 1, rnd), _tid(st, 2, rnd)]
    _same_as_central(cl, sub)


@both
def test_clear_after_an_unpaired_revert_is_two_cleared_and_two_superseded(tmp_path, central):
    cl, sub = _cl(tmp_path, central)
    cl.post("/detect")
    cl.post("/detect")
    _unpaired_revert(cl)
    assert cl.post("/review/clear").status_code == 200
    rows = _rows(cl)
    assert sorted((r["reason"], bool(r["voided_capture_id"])) for r in rows) == [
        ("cleared", False), ("cleared", False), ("superseded", True), ("superseded", True)]
    _same_as_central(cl, sub)


def test_a_stats_db_that_cannot_be_written_never_costs_the_tap(tmp_path):
    cl, _ = _cl(tmp_path, False)
    ctx = cl.app.state.ctx
    cl.post("/detect")

    def broken(meta):
        raise RuntimeError("disk on fire")
    ctx.stats.add_removed = broken
    r = cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    assert r.status_code == 200 and ctx.st.held == []
