"""One undeliverable job must not wall off the queue — nor strand the rest in RAM.

One board had 37 jobs stuck, none moving, nothing logged.
The head job was a 5.9 MB throw and the client timeout is 10 s, so it could never
succeed. flush() spills the FAILING job and then `break`s, so:

    head fails (timeout)
      -> head is spilled to SD, queue stops
      -> the 29 jobs behind it are never reached, so never spilled
      -> their frames sit in /dev/shm (a RAMDISK) — 146 MB of training data one
         power-cut away from gone
      -> next flush hits the same head, fails identically, forever

The queue depth never moved and the worker's `except Exception: pass` meant not one
line reached the journal. Same family as the reference stall: silent, permanent.

Two properties are asserted here:
  1. a failing job does not stop the ones behind it being tried
  2. when a flush gives up, EVERY ramdisk-staged job still queued is spilled to
     durable storage — data safety must not depend on reaching a job in the queue
"""
import json

from trainer.central_client import Submitter


class FakeOutbox:
    def __init__(self, jobs, dirpath):
        self.jobs = dict(jobs)
        self.removed = []
        self.dir = dirpath          # _spill_to_disk writes next to the outbox

    def pending(self):
        return list(self.jobs)

    def load(self, path):
        return self.jobs[path]

    def remove(self, path):
        self.jobs.pop(path, None)
        self.removed.append(path)


class FlakyClient:
    """Fails for one specific throw dir (the oversized head), succeeds for everything else."""

    def __init__(self, poison_dir):
        self.poison = str(poison_dir)
        self.sent = []

    def submit_throw(self, meta, td):
        if str(td) == self.poison:
            raise TimeoutError("upload exceeded the client timeout")
        self.sent.append(str(td))
        return {"ok": True}


def _throw_dir(base, name, ramdisk_root=None):
    d = (ramdisk_root or base) / name
    d.mkdir(parents=True, exist_ok=True)
    for cam in (0, 1, 2):
        (d / ("cam%d.png" % cam)).write_bytes(b"PNG")
    (d / "label.json").write_text(json.dumps({"score": "T20"}))
    return d


def _job(path, td, dart_index=1):
    return (path, {"id": path, "kind": "throw",
                   "payload": {"throw_dir": str(td),
                               "meta": {"dart_index": dart_index, "capture_id": path}}})


def test_a_failing_job_does_not_block_the_ones_behind_it(tmp_path):
    poison = _throw_dir(tmp_path, "big-head")
    ok1 = _throw_dir(tmp_path, "next-1")
    ok2 = _throw_dir(tmp_path, "next-2")
    outbox = FakeOutbox([_job("0001", poison), _job("0002", ok1), _job("0003", ok2)],
                        tmp_path / "outbox")

    sub = Submitter.__new__(Submitter)
    sub.outbox = outbox
    sub.client = FlakyClient(poison)
    sub.rejected = ""

    sub.flush()

    assert str(ok1) in sub.client.sent and str(ok2) in sub.client.sent, (
        "jobs behind the failing one were never attempted — the queue is walled off")
    assert "0001" not in outbox.removed, "the failing job must stay queued for retry"


def test_giving_up_spills_every_ramdisk_job_still_queued(tmp_path, monkeypatch):
    """The data-safety property, in the case that actually stranded 146 MB: central is
    DOWN, so every job fails. The flush gives up after a few attempts — and before it
    does, every ramdisk-staged job STILL QUEUED must be made durable. Data safety must
    not depend on the queue reaching a job."""
    ram = tmp_path / "ramdisk"
    ram.mkdir()
    dirs = [_throw_dir(tmp_path, "t%d" % i, ramdisk_root=ram) for i in range(5)]
    outbox = FakeOutbox([_job("%04d" % i, d) for i, d in enumerate(dirs)],
                        tmp_path / "outbox")

    class DeadCentral:
        def submit_throw(self, meta, td):
            raise TimeoutError("central unreachable")

    sub = Submitter.__new__(Submitter)
    sub.outbox = outbox
    sub.client = DeadCentral()
    sub.rejected = ""

    spilled = []
    monkeypatch.setattr(sub, "_spill_to_disk", lambda job, path: spilled.append(job["payload"]["throw_dir"]))

    sub.flush()

    missing = [str(d) for d in dirs if str(d) not in spilled]
    assert not missing, (
        "%d job(s) were left staged in RAM after the flush gave up: %s — this is how "
        "146 MB of training frames ended up one reboot from gone" % (len(missing), missing))
    assert len(outbox.pending()) == 5, "nothing should be dropped; they retry next cycle"
