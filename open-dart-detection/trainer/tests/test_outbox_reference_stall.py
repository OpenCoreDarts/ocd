"""A spilled empty-board REFERENCE must still upload. It could not, and it was silent.

The outbox decided "is this a reference?" by sniffing the directory NAME for "reference". But
_spill_to_disk() flattens a failed job's path to `session-<id>-r0045-ref`. So:

    upload fails once (offline, a token rotation, a restart)
      -> the job is spilled, and the spill RENAMES the directory
      -> is_ref goes False
      -> the flush now demands a label.json, which a reference NEVER has by design
      -> `continue` — skipped on every flush, FOREVER.

The empty-board reference is the baseline every incremental dart diff is measured against. Losing it
is not cosmetic. Three were stuck in the dev rig's outbox, and nothing said so: the queue kept
draining other jobs, so it looked healthy — just a number that never went to zero.

The fix asks the METADATA (dart_index 0 IS the reference), which no rename can touch.
"""
import json
import shutil


from trainer.central_client import Submitter


class FakeOutbox:
    """flush() iterates outbox.pending() (a LIST of job paths) and loads each with outbox.load()."""

    def __init__(self, jobs, dirpath=None):
        self.jobs = dict(jobs)          # path -> job
        self.removed = []
        self.dir = dirpath              # the real Outbox always has one (spill + ramdisk checks)

    def pending(self):
        return list(self.jobs)

    def load(self, path):
        return self.jobs[path]

    def remove(self, path):
        self.jobs.pop(path, None)
        self.removed.append(path)


class FakeClient:
    def __init__(self):
        self.sent = []

    def submit_throw(self, meta, td):
        self.sent.append((meta.get("capture_id"), str(td)))
        return {"ok": True}


def _spilled_reference(tmp_path):
    """A reference AFTER a failed upload: flattened name, no label.json — exactly what was stuck."""
    d = tmp_path / "spill" / "capture-s5192-r0045-ref"
    d.mkdir(parents=True)
    for cam in (0, 1, 2):
        (d / ("cam%d.webp" % cam)).write_bytes(b"WEBP")
    assert not (d / "label.json").exists(), "a reference has no label.json — that is the point"
    return d


def test_a_spilled_reference_still_uploads(tmp_path, monkeypatch):
    """THE bug. Its directory no longer says "reference", so the old code demanded a label.json it
    can never have, and skipped it on every flush forever."""
    d = _spilled_reference(tmp_path)
    job = {"kind": "throw", "payload": {
        "throw_dir": str(d),
        "meta": {"capture_id": "capture-s5192-r0045-ref", "dart_index": 0, "rig_id": "seat-n1"}}}

    ob = FakeOutbox({"j1": job}, tmp_path / "outbox")
    cl = FakeClient()
    sub = Submitter(cl, ob, auto_flush=False)
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **k: None)   # keep the fixture around

    sent = sub.flush()
    assert sent == 1, "the spilled reference was skipped again — it will never upload"
    assert cl.sent and cl.sent[0][0] == "capture-s5192-r0045-ref"
    assert len(ob.pending()) == 0, "the job stayed in the outbox and will be retried forever"


def test_a_real_throw_still_WAITS_for_its_label(tmp_path, monkeypatch):
    """The skip exists for a reason: a real throw's frames are written in the background, so a job
    whose label.json has not landed yet must be left alone rather than uploaded half-saved."""
    d = tmp_path / "spill" / "session-x-r0001-d1"
    d.mkdir(parents=True)
    (d / "cam0.webp").write_bytes(b"WEBP")            # no label.json yet -> still being written
    job = {"kind": "throw", "payload": {
        "throw_dir": str(d),
        "meta": {"capture_id": "session-x-r0001-d1", "dart_index": 1}}}

    ob = FakeOutbox({"j1": job}, tmp_path / "outbox")
    cl = FakeClient()
    sub = Submitter(cl, ob, auto_flush=False)
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **k: None)

    assert sub.flush() == 0, "a half-saved throw was uploaded before its label existed"
    assert len(ob.pending()) == 1, "and it must stay queued, not be dropped"

    (d / "label.json").write_text(json.dumps({"contact_mm": {"x": 1, "y": 2}}))
    assert sub.flush() == 1, "once the label lands, it must go"
    assert len(ob.pending()) == 0
