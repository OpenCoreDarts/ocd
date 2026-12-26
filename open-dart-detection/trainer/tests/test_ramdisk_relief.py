"""A long upload backlog must not fill the ramdisk.

500 queued throws kept their frames on /dev/shm until they uploaded, the ramdisk filled, and the next
game could not save its empty-board reference: the tablet said "could not start (camera?)". Pinned:
  - frames move to durable storage, oldest first, before the ramdisk is full — and LEAVE the ramdisk
  - a spill frees the ramdisk copy (it used to stay until a reboot)
  - a refused (4xx) throw is set aside with its frames, never deleted
  - /game/new frees the ramdisk and retries once; if it still cannot write, it says so (507)
  - a failed frame write names the full filesystem, not just "imwrite failed"
  - a throw that never finished saving is set aside (kept) instead of "pending" forever, and a
    throw still being saved is never copied off the ramdisk half-written
"""
import json
from collections import namedtuple
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import central_client
from trainer.central_client import Submitter
from trainer.outbox import Outbox
from trainer.throw_store import StageWriteError, _write_cams

Usage = namedtuple("Usage", "total used free")


def _queued_throw(outbox, ram, name, ready=True, ref=False):
    d = ram / name
    d.mkdir(parents=True)
    (d / "cam0.png").write_bytes(b"PNG" * 100)
    if ready and not ref:
        (d / "label.json").write_text("{}")
    meta = {"capture_id": name, "dart_index": 0 if ref else 1, "rig_id": "r"}
    outbox.enqueue("throw", {"meta": meta, "throw_dir": str(d)})
    return d


def _submitter(tmp_path, client=None):
    ob = Outbox(str(tmp_path / "data"))
    sub = Submitter(client, ob, auto_flush=False)
    # tmp_path is one filesystem; the "ramdisk" is the dir named ram/
    sub._on_ramdisk = lambda td: Path(td).exists() and "/ram/" in str(td) + "/"
    return sub, ob


def _full_ramdisk(monkeypatch, free_fraction):
    monkeypatch.setattr(central_client.shutil, "disk_usage",
                        lambda p: Usage(1000, int(1000 * (1 - free_fraction)), int(1000 * free_fraction)))


def test_a_nearly_full_ramdisk_moves_ready_queued_frames_to_durable_storage(tmp_path, monkeypatch):
    sub, ob = _submitter(tmp_path)
    ram = tmp_path / "ram"
    old = _queued_throw(ob, ram, "s-r0001-t01")
    ref = _queued_throw(ob, ram, "s-r0002-ref", ref=True)
    busy = _queued_throw(ob, ram, "s-r0002-t01", ready=False)     # still being saved
    _full_ramdisk(monkeypatch, 0.05)

    assert sub.relieve_ramdisk() == 2
    assert not old.exists() and not ref.exists(), "the ramdisk copy must go, or nothing was freed"
    assert busy.exists(), "a throw still being written must never be copied half-saved"
    moved = [ob.load(p)["payload"]["throw_dir"] for p in ob.pending()]
    assert sum("/spill/" in m for m in moved) == 2
    assert all((Path(m) / "cam0.png").exists() for m in moved if "/spill/" in m)


def test_nothing_moves_while_the_ramdisk_has_room(tmp_path, monkeypatch):
    sub, ob = _submitter(tmp_path)
    d = _queued_throw(ob, tmp_path / "ram", "s-r0001-t01")
    _full_ramdisk(monkeypatch, 0.6)
    assert sub.relieve_ramdisk() == 0 and d.exists()


def test_a_spill_frees_the_ramdisk_copy(tmp_path):
    sub, ob = _submitter(tmp_path)
    d = _queued_throw(ob, tmp_path / "ram", "s-r0001-t01")
    path = ob.pending()[0]
    sub._spill_to_disk(ob.load(path), path)
    assert not d.exists()
    assert (Path(ob.load(path)["payload"]["throw_dir"]) / "cam0.png").exists()


class _Refusing:
    def submit_throw(self, meta, td):
        r = httpx.Response(422, request=httpx.Request("POST", "http://central/v1/throws"))
        raise httpx.HTTPStatusError("refused", request=r.request, response=r)


def test_a_refused_throw_is_set_aside_with_its_frames_not_deleted(tmp_path):
    sub, ob = _submitter(tmp_path, _Refusing())
    d = _queued_throw(ob, tmp_path / "ram", "s-r0001-t01")
    sub.flush()
    assert ob.pending() == []                          # it no longer walls off the queue
    kept = list((ob.dir / "orphaned").glob("*.json"))
    assert len(kept) == 1, "a 422 used to delete the job"
    job = json.loads(kept[0].read_text())
    assert "422" in job["set_aside"]["reason"]
    assert (Path(job["payload"]["throw_dir"]) / "cam0.png").exists() and not d.exists()


def test_a_failed_frame_write_names_the_full_filesystem(tmp_path, monkeypatch):
    monkeypatch.setattr("trainer.throw_store.cv2.imwrite", lambda *a, **k: False)
    with pytest.raises(StageWriteError, match="MB free of .* frame storage is probably full"):
        _write_cams(tmp_path / "ref", {0: np.zeros((4, 4, 3), np.uint8)})


class _Relief:
    configured = False
    rejected = ""

    def __init__(self):
        self.calls = 0

    def relieve_ramdisk(self, min_free=None):
        self.calls += 1
        return 3

    def __getattr__(self, name):          # every other submitter verb is a no-op here
        return lambda *a, **k: None


def _app(mk_app, sub, fail_times, monkeypatch):
    app = mk_app(lambda: {}, submitter=sub)
    pipe = app.state.ctx.pipeline if hasattr(app.state.ctx, "pipeline") else None
    calls = {"n": 0}
    from trainer.pipeline.core import Pipeline
    real = Pipeline.start_game

    def flaky(self, *a, **k):
        calls["n"] += 1
        if calls["n"] <= fail_times:
            raise StageWriteError("could not save a camera frame to /dev/shm/x (0 MB free of 1900 MB) "
                                  "— the rig's frame storage is probably full")
        return real(self, *a, **k)

    monkeypatch.setattr(Pipeline, "start_game", flaky)
    return app, calls, pipe


def test_game_new_frees_the_ramdisk_and_retries_once(mk_app, monkeypatch):
    sub = _Relief()
    app, calls, _ = _app(mk_app, sub, fail_times=1, monkeypatch=monkeypatch)
    r = TestClient(app).post("/game/new", json={"mode": "count_up", "player": "p"})
    assert r.status_code == 200, r.text
    assert sub.calls == 1 and calls["n"] == 2


def test_game_new_says_why_when_the_frame_store_stays_full(mk_app, monkeypatch):
    sub = _Relief()
    app, _, _ = _app(mk_app, sub, fail_times=5, monkeypatch=monkeypatch)
    r = TestClient(app).post("/game/new", json={"mode": "count_up", "player": "p"})
    assert r.status_code == 507
    assert "frame storage is probably full" in r.json()["detail"]


class _Recording:
    def __init__(self):
        self.sent = []

    def submit_throw(self, meta, td):
        self.sent.append(meta["capture_id"])


def test_a_reference_whose_frames_are_gone_is_set_aside_not_sent_empty(tmp_path, monkeypatch):
    """A reference skips the label gate, so with its folder gone it was POSTed with no files and
    central's form check 422'd it — duplicate refs."""
    cl = _Recording()
    sub, ob = _submitter(tmp_path, cl)
    gone = tmp_path / "ram" / "session-1-r0047-reference"
    ob.enqueue("throw", {"meta": {"capture_id": "session-1-r0047-ref", "dart_index": 0},
                         "throw_dir": str(gone)})
    monkeypatch.setattr(central_client, "ORPHAN_AFTER_S", 0.0)
    sub.flush()
    assert cl.sent == [], "an empty upload is a guaranteed 422"
    kept = list((ob.dir / "orphaned").glob("*.json"))
    assert len(kept) == 1 and json.loads(kept[0].read_text())["set_aside"]["reason"] == "frames_gone"


def test_a_round_whose_reference_cannot_be_saved_still_gets_its_own_folder(tmp_path, monkeypatch):
    """round_idx moved on while round_dir stayed on the previous round, so the next
    visit's darts overwrote that round's frames under new capture ids (picture of one dart, label of
    another, on central)."""
    from trainer import throw_store
    calls = []
    monkeypatch.setattr(throw_store.cv2, "imwrite", lambda *a, **k: False)
    rd = throw_store.open_round(tmp_path, 48, {0: np.zeros((4, 4, 3), np.uint8)},
                                relieve=lambda: calls.append(1))
    assert rd == tmp_path / "round-0048" and rd.is_dir()
    assert calls == [1], "it must try to free space before giving up the reference"
    assert not (rd / "reference").exists(), "a half-written reference must never upload as a baseline"
    assert (rd / "reference.partial").exists(), "…but it is kept, not deleted"


def test_begin_visit_keeps_round_number_and_folder_together_when_the_reference_fails(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from trainer.pipeline import visit
    from trainer import throw_store

    def full(*a, **k):
        raise StageWriteError("could not save a camera frame (0 MB free) — probably full")
    monkeypatch.setattr(throw_store, "new_round", full)
    old = tmp_path / "round-0047"
    st = SimpleNamespace(throw_in_visit=3, awaiting_pull=True, game=None, empty_anchor=None,
                         dirty_takeout_residuals=None, round_idx=47, round_dir=old,
                         session_dir=tmp_path, resumed_takeout=False, pending=None,
                         visit_frames=[], history=[], ref_frames=None, visit_cap=3)
    relieved = []
    host: Any = SimpleNamespace(
        st=st,
        ctx=SimpleNamespace(touch=lambda: None, capture_fn=lambda: {}, monitor=None,
                            elog=lambda *_a, **_k: None, tournaments=None, match_port=None,
                            submitter=SimpleNamespace(relieve_ramdisk=lambda: relieved.append(1))),
        flush_visit=lambda: None, handover_from_bulloff=lambda: None,
        record_highscore=lambda: None, compute_visit_cap=lambda: 3, pub_turn=lambda: None)
    visit.begin_visit(host, {0: np.zeros((4, 4, 3), np.uint8)}, 0.0)
    assert st.round_idx == 48 and st.round_dir == tmp_path / "round-0048"
    assert relieved == [1]


def _old(monkeypatch):
    monkeypatch.setattr(central_client, "ORPHAN_AFTER_S", 0.0)


def _half_saved(outbox, parent, name, cams=2):
    """A throw folder whose save stopped part-way: some camera frames, no label.json."""
    d = parent / name
    d.mkdir(parents=True)
    for c in range(cams):
        (d / ("cam%d.png" % c)).write_bytes(b"PNG" * 100)
    outbox.enqueue("throw", {"meta": {"capture_id": name, "dart_index": 2, "rig_id": "r"},
                             "throw_dir": str(d)})
    return d


def test_a_throw_whose_save_never_finished_is_set_aside_not_pending_forever(tmp_path, monkeypatch):
    """60 queued throws sat in spill/ with 0-2 of 3 camera frames and no label.json.
    The flush skipped them as "not saved yet" on every pass, so the upload counter never left 60."""
    cl = _Recording()
    sub, ob = _submitter(tmp_path, cl)
    d = _half_saved(ob, tmp_path / "data" / "spill", "s-r0003-t02")
    _old(monkeypatch)
    sub.flush()
    assert cl.sent == [], "a dart with a camera missing must never reach the training set"
    assert ob.pending() == [], "it can never finish saving: waiting held the queue count forever"
    kept = list((ob.dir / "orphaned").glob("*.json"))
    assert len(kept) == 1 and json.loads(kept[0].read_text())["set_aside"]["reason"] == "save_incomplete"
    assert (d / "cam0.png").exists(), "set aside, never deleted"


def test_a_throw_still_being_saved_is_left_alone(tmp_path):
    cl = _Recording()
    sub, ob = _submitter(tmp_path, cl)
    _half_saved(ob, tmp_path / "ram", "s-r0003-t02")
    sub.flush()                                  # just queued: its save thread may still be writing
    assert len(ob.pending()) == 1 and cl.sent == []
    assert not (ob.dir / "orphaned").exists()


def test_an_unfinished_save_is_never_copied_off_the_ramdisk_half_written(tmp_path):
    """The copy is what froze a board's throws half-saved: the job was re-pointed at the copy and the
    ramdisk original — which the save thread was still filling — was deleted."""
    sub, ob = _submitter(tmp_path)
    d = _half_saved(ob, tmp_path / "ram", "s-r0003-t02")
    path = ob.pending()[0]
    sub._spill_all_pending()
    assert d.exists() and ob.load(path)["payload"]["throw_dir"] == str(d)
    (d / "cam2.png").write_bytes(b"PNG" * 100)
    (d / "label.json").write_text("{}")          # the save finishes
    sub._spill_all_pending()
    moved = Path(ob.load(path)["payload"]["throw_dir"])
    assert "/spill/" in str(moved) and (moved / "label.json").exists() and not d.exists()


def test_an_unfinished_save_set_aside_from_the_ramdisk_keeps_its_frames_off_it(tmp_path, monkeypatch):
    sub, ob = _submitter(tmp_path, _Recording())
    d = _half_saved(ob, tmp_path / "ram", "s-r0003-t02", cams=1)
    _old(monkeypatch)
    sub.flush()
    job = json.loads(next((ob.dir / "orphaned").glob("*.json")).read_text())
    kept = Path(job["payload"]["throw_dir"])
    assert job["set_aside"]["reason"] == "save_incomplete"
    assert "/spill/" in str(kept) and (kept / "cam0.png").exists() and not d.exists()

