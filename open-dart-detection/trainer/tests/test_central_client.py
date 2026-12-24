import shutil

from trainer.outbox import Outbox
from trainer.central_client import Submitter


class FakeClient:
    def __init__(self):
        self.up = True
        self.highscores = []
        self.throws = []
        self.lb = {"count_up": [{"player": "a", "metric": 100}]}

    def post_highscore(self, payload):
        if not self.up:
            raise RuntimeError("offline")
        self.highscores.append(payload)
        return {"ok": True}

    def submit_throw(self, meta, throw_dir):
        if not self.up:
            raise RuntimeError("offline")
        self.throws.append((meta, throw_dir))
        return {"ok": True}

    def get_leaderboard(self, mode, limit=20, tag=None):
        if not self.up:
            raise RuntimeError("offline")
        return self.lb.get(mode, [])


def test_submit_is_nonblocking_then_worker_sends(tmp_path):
    # submits must NOT block on HTTP (that delayed the takeout ~10s) — they enqueue; flush sends
    c = FakeClient()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    s.post_highscore({"player": "z", "metric": 5})
    assert s.pending() == 1 and c.highscores == []   # enqueued, not yet uploaded
    assert s.flush() == 1                              # the background worker does this
    assert c.highscores == [{"player": "z", "metric": 5}] and s.pending() == 0


def test_pending_reports_outbox_count(tmp_path):
    # /status (_game_view) calls submitter.pending() — the real Submitter must have it
    c = FakeClient()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    assert s.pending() == 0
    s.post_highscore({"player": "z", "metric": 5})
    assert s.pending() == 1


def test_offline_keeps_queue_until_online(tmp_path):
    c = FakeClient()
    c.up = False
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    td = tmp_path / "round-0001" / "throw-01"
    td.mkdir(parents=True)
    (td / "label.json").write_text("{}")            # readiness marker (frames saved)
    s.post_highscore({"player": "z", "metric": 5})
    s.submit_throw({"capture_id": "t1"}, str(td))
    assert s.outbox.count() == 2          # both queued
    assert s.flush() == 0                  # offline -> nothing drains
    c.up = True
    assert s.flush() == 2                  # back online -> both sent
    assert s.outbox.count() == 0
    assert len(c.highscores) == 1 and len(c.throws) == 1


def test_upload_deletes_staged_frames(tmp_path):
    # central is the durable copy -> after a successful upload the staged frames are removed
    td = tmp_path / "r1" / "t1"
    td.mkdir(parents=True)
    (td / "cam0.webp").write_bytes(b"x")
    (td / "label.json").write_text("{}")
    c = FakeClient()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    s.submit_throw({"capture_id": "c1"}, str(td))
    assert s.flush() == 1
    assert not td.exists()              # uploaded -> staged copy freed


def test_offline_spills_ramdisk_to_sd(tmp_path):
    import os
    shm = "/dev/shm/dt-test-spill"
    if not os.path.isdir("/dev/shm"):
        return                          # no ramdisk on this host -> skip
    os.makedirs(shm, exist_ok=True)
    open(shm + "/cam0.webp", "wb").write(b"x")
    open(shm + "/label.json", "w").write("{}")
    try:
        c = FakeClient()
        c.up = False
        s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
        s.submit_throw({"capture_id": "cap1"}, shm)
        s.flush()                       # offline -> spill ramdisk frames to SD
        assert (tmp_path / "spill" / "cap1" / "cam0.webp").exists()
    finally:
        shutil.rmtree(shm, ignore_errors=True)


def test_reference_and_unsaved_do_not_stall_queue(tmp_path):
    # the empty-board reference has no label.json + an unsaved throw is mid-bg-save; neither may
    # stall the queue (the 0.3.17 bug: a reference broke the readiness check and froze everything)
    c = FakeClient()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    ref = tmp_path / "round-0001" / "reference"
    ref.mkdir(parents=True)
    (ref / "cam0.webp").write_bytes(b"x")
    rdy = tmp_path / "round-0001" / "throw-01"
    rdy.mkdir(parents=True)
    (rdy / "label.json").write_text("{}")
    unsaved = tmp_path / "round-0001" / "throw-02"
    unsaved.mkdir(parents=True)   # no label.json yet
    s.submit_throw({"capture_id": "ref"}, str(ref))
    s.submit_throw({"capture_id": "t1"}, str(rdy))
    s.submit_throw({"capture_id": "t2"}, str(unsaved))
    assert s.flush() == 2          # reference + ready throw uploaded; unsaved skipped (not stalled)
    assert s.pending() == 1        # the unsaved throw stays for the next cycle


def test_update_job_sends_even_when_the_original_frames_are_already_gone(tmp_path):
    """A post-commit /correct (trainer/routes/throws.py) re-enqueues the SAME "throw" job shape
    with meta["update"]=True for a throw whose visit already flushed. By the time it sends, the
    ORIGINAL job has typically already uploaded + rmtree'd td -- so the normal "not saved yet"
    readiness gate (label.json must exist) would read "not ready" forever, since the directory
    never comes back, and silently strand the correction at the head of nothing. td here is never
    even created -- exactly that "already cleaned up" state."""
    c = FakeClient()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    td = tmp_path / "r1" / "t1"                              # never created
    s.submit_throw({"capture_id": "t1", "update": True, "confirmed_mm": {"x": 1, "y": 2}}, str(td))
    assert s.flush() == 1
    assert s.pending() == 0
    assert c.throws[-1][0]["update"] is True


def test_update_job_never_deletes_frames_that_are_still_there(tmp_path):
    """An update job conveys a corrected label, not fresh frames -- cleanup after a successful
    send belongs to the ORIGINAL "throw" job alone. If both are still queued (e.g. offline), the
    update job's own send must not rmtree td out from under the original job still ahead of it."""
    td = tmp_path / "r1" / "t1"
    td.mkdir(parents=True)
    (td / "cam0.webp").write_bytes(b"x")
    (td / "label.json").write_text("{}")
    c = FakeClient()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    s.submit_throw({"capture_id": "t1", "update": True}, str(td))
    assert s.flush() == 1
    assert td.exists()          # NOT deleted -- unlike a normal throw job (test_upload_deletes_staged_frames)


def test_normal_throw_job_readiness_gate_is_unaffected_by_the_update_branch(tmp_path):
    """Guardrail against the update bypass leaking into ordinary throw jobs: an unsaved (no
    label.json), non-update job must still be skipped, not stalled or wrongly sent."""
    c = FakeClient()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    unsaved = tmp_path / "round-0001" / "throw-01"
    unsaved.mkdir(parents=True)
    s.submit_throw({"capture_id": "t1"}, str(unsaved))
    assert s.flush() == 0
    assert s.pending() == 1
    assert c.throws == []


def test_leaderboard_falls_back_to_cache(tmp_path):
    c = FakeClient()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    assert s.get_leaderboard("count_up")[0]["player"] == "a"   # online -> caches
    c.up = False
    assert s.get_leaderboard("count_up")[0]["player"] == "a"   # offline -> cached
    assert s.get_leaderboard("shanghai") == []                  # offline, no cache


def test_calibration_enqueue_and_404_405_drop_does_not_block_throws(tmp_path):
    """Phase 2 guardrail: calibration jobs 404/405 (pre-central or old) are dropped best-effort;
    queued throws are never stalled behind them; when central live they send."""
    class F(FakeClient):
        def __init__(self):
            super().__init__()
            self.calibs = []
            self.cal_404 = True
        def post_calibration(self, p):
            if self.cal_404:
                self.cal_404 = False
                import httpx
                resp = type("R", (object,), {"status_code": 404})()
                raise httpx.HTTPStatusError("404", request=None, response=resp)
            self.calibs.append(p)
            return {"ok": True}
    c = F()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    # queue a cal + a throw
    td = tmp_path / "r1" / "t1"
    td.mkdir(parents=True)
    (td/"label.json").write_text("{}")
    (td/"cam0.webp").write_bytes(b"x")
    s.post_calibration({"rig_id": "r", "calibration_id": "cid1", "cams": {}})
    s.submit_throw({"capture_id": "t1"}, str(td))
    # first flush: cal hits 404 -> dropped (best effort, per plan dropped != sent); throw still sends (not blocked)
    n = s.flush()
    assert n == 1  # only throw counted as sent; dropped cal does not increment
    assert len(c.throws) == 1 and len(c.calibs) == 0
    # now live: next cal sends
    s.post_calibration({"rig_id": "r", "calibration_id": "cid2", "cams": {}})
    assert s.flush() == 1
    assert len(c.calibs) == 1 and c.calibs[0]["calibration_id"] == "cid2"


def test_503_waits_and_does_not_upload_the_next_throw(tmp_path):
    """A stuck central pipeline answers 503. The head throw stays queued, the one behind it is
    not uploaded into the same refusal, and the next tick waits out Retry-After."""
    import httpx

    class F(FakeClient):
        def __init__(self):
            super().__init__()
            self.seen = []

        def submit_throw(self, meta, throw_dir):
            self.seen.append(meta["capture_id"])
            req = httpx.Request("POST", "http://central/v1/throws")
            resp = httpx.Response(503, headers={"retry-after": "30"}, request=req)
            raise httpx.HTTPStatusError("503", request=req, response=resp)

    c = F()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    for name in ("head", "next"):
        td = tmp_path / name
        td.mkdir()
        (td / "label.json").write_text("{}")
        (td / "cam0.webp").write_bytes(b"x")
        s.submit_throw({"capture_id": name, "dart_index": 1}, str(td))
    assert s.flush() == 0
    assert c.seen == ["head"]
    assert s.pending() == 2
    assert s.tick() == 0 and c.seen == ["head"]          # inside the 30s wait
    s._pipeline_retry_at = 0
    assert s.flush() == 0 and c.seen == ["head", "head"]  # retries the head, still not the next


def test_throw_reproducible_422_drops_and_does_not_stall_the_queue(tmp_path):
    """A throw payload central will never accept (422 -- e.g. the bounce bug,
    confirmed_mm=null against central's non-Optional schema) must be DROPPED, not retried
    forever. Before this fix the throw branch had no reproducible-4xx guard at all: the 422
    escaped to the outer except, `_is_rejection` doesn't cover it, so the job was spilled and the
    loop broke -- the poisoned job sat at the head of the queue and NOTHING behind it ever sent
    again. Mirrors test_calibration_reproducible_422_drops_and_does_not_stall."""
    class F(FakeClient):
        def __init__(self):
            super().__init__()

        def submit_throw(self, meta, throw_dir):
            import httpx
            resp = type("R", (object,), {"status_code": 422})()
            raise httpx.HTTPStatusError("422", request=None, response=resp)

    c = F()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    td1 = tmp_path / "r1" / "t1"
    td1.mkdir(parents=True)
    (td1 / "label.json").write_text("{}")
    (td1 / "cam0.webp").write_bytes(b"x")
    td2 = tmp_path / "r1" / "t2"
    td2.mkdir(parents=True)
    (td2 / "label.json").write_text("{}")
    (td2 / "cam0.webp").write_bytes(b"x")
    s.submit_throw({"capture_id": "poisoned", "dart_index": 1}, str(td1))
    s.submit_throw({"capture_id": "healthy", "dart_index": 2}, str(td2))
    assert s.flush() == 0                  # both 422 (same fake client) -> neither counted as sent
    assert s.pending() == 0                # BOTH dropped -- the queue is not stuck behind job 1
    assert len(c.throws) == 0


def test_calibration_reproducible_422_drops_and_does_not_stall(tmp_path):
    """A calibration payload central will never accept (4xx like 422) must be DROPPED, not
    retried forever — retry-forever walls off every queued throw behind it (calibration
    jobs must never block the throw queue)."""
    class F(FakeClient):
        def __init__(self):
            super().__init__()
            self.calibs = []

        def post_calibration(self, p):
            import httpx
            resp = type("R", (object,), {"status_code": 422})()
            raise httpx.HTTPStatusError("422", request=None, response=resp)
    c = F()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    td = tmp_path / "r1" / "t1"
    td.mkdir(parents=True)
    (td / "label.json").write_text("{}")
    (td / "cam0.webp").write_bytes(b"x")
    s.post_calibration({"rig_id": "r", "calibration_id": "cid1", "cams": {}})
    s.submit_throw({"capture_id": "t1"}, str(td))
    assert s.flush() == 1                  # throw sent; 422 cal dropped (not sent, not retried)
    assert s.pending() == 0                # nothing left to retry
    assert len(c.throws) == 1 and c.calibs == []


def test_read_throw_files_accepts_png_and_legacy_webp(tmp_path):
    """The rig writes cam{N}.png since 0.5.7 (PNG-3, 8.7x cheaper encode, still lossless; central
    re-encodes to WebP regardless of what arrives). A spill dir written by 0.5.6 or earlier still
    holds .webp — after the upgrade those queued throws MUST still upload, or a deb update silently
    strands everything captured while offline."""
    from trainer.central_client import _read_throw_files
    d = tmp_path / "t-new"
    d.mkdir()
    (d / "cam0.png").write_bytes(b"P0")
    (d / "cam2.png").write_bytes(b"P2")
    files = _read_throw_files(str(d))
    assert [(f[1][0], f[1][2]) for f in files] == [
        ("cam0.median", "image/png"), ("cam2.median", "image/png")]

    legacy = tmp_path / "t-old"
    legacy.mkdir()
    (legacy / "cam1.webp").write_bytes(b"W1")
    files = _read_throw_files(str(legacy))
    assert [(f[1][0], f[1][2]) for f in files] == [("cam1.median", "image/webp")]


def test_a_throw_whose_frames_are_gone_for_good_is_set_aside_not_pending_forever(tmp_path):
    """14 throw jobs pointed at /dev/shm frame folders a reboot had wiped — the oldest 76 days
    old. The readiness gate skipped them on every flush, so they stayed 'pending' forever and pinned the stalled-queue
    age signal. A job whose folder no longer exists and that is older than ORPHAN_AFTER_S can never send: it moves to
    outbox/orphaned/ (kept, never deleted) and stops counting as pending."""
    import os
    import time
    from trainer import central_client as cc
    c = FakeClient()
    ob = Outbox(str(tmp_path))
    s = Submitter(c, ob, auto_flush=False)
    gone = tmp_path / "shm" / "round-0056" / "throw-01"                       # never created: wiped by a reboot
    s.submit_throw({"capture_id": "old"}, str(gone))
    old_job = ob.pending()[0]
    t = time.time() - cc.ORPHAN_AFTER_S - 60
    os.utime(old_job, (t, t))
    fresh = tmp_path / "shm" / "round-0057" / "throw-01"                      # folder not there YET (mid-save)
    s.submit_throw({"capture_id": "fresh"}, str(fresh))
    s.flush()
    assert s.pending() == 1                                                   # only the fresh one still waits
    orphaned = list((ob.dir / "orphaned").glob("*.json"))
    assert len(orphaned) == 1 and "old" in orphaned[0].read_text()


def _http_error(status):
    import httpx
    resp = type("R", (object,), {"status_code": status, "text": "",
                                 "json": lambda self: {"detail": "x"}})()
    return httpx.HTTPStatusError(str(status), request=None, response=resp)


def test_feedback_413_is_dropped_but_401_is_kept(tmp_path):
    """Feedback is best-effort: a report central will never take (413: too large) is dropped so it
    cannot wall off the throw queue — but a 401 keeps it, because a token fix would deliver it."""
    class F(FakeClient):
        status = 413
        def post_feedback(self, p):
            raise _http_error(self.status)
    c = F()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    td = tmp_path / "r1" / "t1"
    td.mkdir(parents=True)
    (td / "label.json").write_text("{}")
    (td / "cam0.webp").write_bytes(b"x")
    s.post_feedback({"text": "x" * 10})
    s.submit_throw({"capture_id": "t1"}, str(td))
    assert s.flush() == 1 and s.pending() == 0 and len(c.throws) == 1   # 413 dropped, throw sent
    c.status = 401
    s.post_feedback({"text": "y"})
    s.flush()
    assert s.pending() == 1                                              # 401: still queued


def test_identity_claim_409_name_taken_is_dropped(tmp_path, monkeypatch):
    """409 = the name or npub is genuinely bound already — unwinnable, so retrying would stall
    the queue forever."""
    import trainer.identity as ident
    monkeypatch.setattr(ident, "load", lambda root, player: type("I", (), {"npub": "npub1x"})())
    monkeypatch.setattr(ident, "sign_challenge", lambda i, ch, msg: "sig")

    class F(FakeClient):
        def get_identity_challenge(self):
            return "ch"
        def post_identity_claim(self, p):
            raise _http_error(409)
    s = Submitter(F(), Outbox(str(tmp_path / "outbox")), auto_flush=False)
    s.post_identity_claim("ann")
    assert s.flush() == 0 and s.pending() == 0


def test_a_sent_throw_frees_its_frames_but_an_update_does_not(tmp_path):
    """Central is the durable copy once a throw sends, so its staged frames go. A post-commit
    /correct re-sends the SAME capture as an update: it owns no frames, so it must not rmtree a
    directory the original job may still be uploading from."""
    c = FakeClient()
    s = Submitter(c, Outbox(str(tmp_path / "outbox")), auto_flush=False)
    td = tmp_path / "r1" / "t1"
    td.mkdir(parents=True)
    (td / "label.json").write_text("{}")
    (td / "cam0.webp").write_bytes(b"x")
    s.submit_throw({"capture_id": "t1", "update": True}, str(td))
    assert s.flush() == 1 and td.exists()
    s.submit_throw({"capture_id": "t1"}, str(td))
    assert s.flush() == 1 and not td.exists()


def test_a_failed_spill_is_logged_and_retried_not_mistaken_for_durable(tmp_path, monkeypatch, capsys):
    """The spill is the data-safety path. A copytree that died halfway used to leave `dest`
    behind, so every later spill saw it and returned — a half-copied throw read as durable while
    the job still pointed at the ramdisk, one reboot from gone. And `except: pass` said nothing."""
    import os
    import trainer.central_client as cc
    shm = "/dev/shm/dt-test-spill-partial"
    if not os.path.isdir("/dev/shm"):
        return
    os.makedirs(shm, exist_ok=True)
    open(shm + "/cam0.webp", "wb").write(b"x")
    open(shm + "/label.json", "w").write("{}")
    real_copytree = shutil.copytree

    def dying_copytree(src, dst, *a, **k):
        os.makedirs(dst)
        open(os.path.join(dst, "cam0.webp"), "wb").write(b"")   # half a copy, then the SD fills
        raise OSError(28, "No space left on device")
    try:
        c = FakeClient()
        c.up = False
        s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
        s.submit_throw({"capture_id": "cap1"}, shm)
        monkeypatch.setattr(cc.shutil, "copytree", dying_copytree)
        s.flush()
        assert "spill failed" in capsys.readouterr().out
        assert not (tmp_path / "spill" / "cap1").exists(), "no half copy may pose as durable"
        monkeypatch.setattr(cc.shutil, "copytree", real_copytree)
        s.flush()                                                  # space freed: the retry lands
        assert (tmp_path / "spill" / "cap1" / "label.json").exists()
        job = s.outbox.load(s.outbox.pending()[0])
        assert job["payload"]["throw_dir"] == str(tmp_path / "spill" / "cap1")
    finally:
        shutil.rmtree(shm, ignore_errors=True)


def test_null_central_matches_submitter():
    """NullCentral is the submitter of every local-only rig and of most tests. If its methods
    took (*a, **k), a wrong-arity call would pass there and only raise once central exists."""
    import inspect
    from trainer.central_client import NullCentral
    def public(cls):
        return {n: inspect.signature(m) for n, m in inspect.getmembers(cls, inspect.isfunction)
                              if not n.startswith("_")}
    assert public(NullCentral) == public(Submitter)
    assert NullCentral.rejected == ""


def test_a_locked_board_queues_everything_and_sends_nothing(tmp_path):
    """No key for this rig id: throws, calibrations and feedback wait in the outbox (NullCentral
    used to drop them), and no request leaves the board — not even a leaderboard read."""
    class Counting:
        calls = 0
        def _hit(self, *a, **k):
            type(self).calls += 1
            return {"ok": True}
        post_highscore = submit_throw = get_leaderboard = post_feedback = _hit
        post_calibration = post_health = post_events = _hit
    c = Counting()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False, locked="no key for 'seat-n2'")
    assert s.rejected == "no key for 'seat-n2'"
    td = tmp_path / "r1" / "t1"
    td.mkdir(parents=True)
    (td / "label.json").write_text("{}")
    (td / "cam0.webp").write_bytes(b"x")
    s.submit_throw({"capture_id": "t1"}, str(td))
    s.post_calibration({"calibration_id": "c1"})
    s.post_feedback({"text": "leaderboard empty"})
    s.post_highscore({"player": "cat", "metric": 18})
    s.post_health({"ok": True})
    assert s.tick(now=0.0) == 0 and s.tick(now=10_000.0) == 0
    assert s.get_leaderboard("x01", tag="group:abc") == []
    assert s.pending() == 4 and Counting.calls == 0


def test_a_refused_board_backs_off_instead_of_retrying_every_pass(tmp_path):
    """A board sent 2,484 refused calibration uploads in 3 h. Refused once, the next attempt waits
    60 s, then 120 s, ... up to 15 min; nothing is dropped, and one success resets it."""
    class Refusing(FakeClient):
        refuse = True
        tries = 0
        def post_calibration(self, p):
            type(self).tries += 1
            if self.refuse:
                raise _http_error(403)
            return {"ok": True}
    c = Refusing()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    s.post_calibration({"calibration_id": "c1"})
    s.tick(now=0.0)
    assert Refusing.tries == 1 and s.rejected and s.pending() == 1
    for t in (5.0, 30.0, 59.0):
        s.tick(now=t)
    assert Refusing.tries == 1                       # waiting out the first 60 s
    s.tick(now=61.0)
    assert Refusing.tries == 2                       # second attempt, now 120 s
    s.tick(now=150.0)
    assert Refusing.tries == 2
    s.tick(now=182.0)
    assert Refusing.tries == 3
    t = 182.0
    for _ in range(10):                              # the wait stops growing at 15 min
        t += 901.0
        s.tick(now=t)
    assert Refusing.tries == 13
    c.refuse = False
    t += 901.0
    assert s.tick(now=t) == 1
    assert s.rejected == "" and s.pending() == 0
    s.post_calibration({"calibration_id": "c2"})
    assert s.tick(now=t + 1.0) == 1                  # reset: no wait after a success


def test_jobs_stamped_for_the_old_board_name_are_set_aside_not_walled(tmp_path):
    """After the key was restored, 13 jobs queued under the new card's first id
    (rig-0123456789ab…) sat at the head of the queue; central refused each one for ever and the flush gave
    up after three, so every new throw and its report waited behind them. They
    are now set aside with the reason, never re-stamped, and the rest of the queue flows."""
    import json as _json

    class C(FakeClient):
        def __init__(self):
            super().__init__()
            self.feedback, self.cals = [], []
        def post_feedback(self, p):
            self.feedback.append(p)
            return {"ok": True}
        def post_calibration(self, p):
            self.cals.append(p)
            return {"ok": True}
    c = C()
    ob = Outbox(str(tmp_path))
    s = Submitter(c, ob, auto_flush=False, rig_id="seat-n2")
    old = []
    for i in range(4):
        td = tmp_path / "old" / ("t%d" % i)
        td.mkdir(parents=True)
        (td / "label.json").write_text("{}")
        (td / "cam0.webp").write_bytes(b"x")
        old.append(ob.enqueue("throw", {"meta": {"capture_id": "o%d" % i, "rig_id": "rig-7d7d7d7d7d7d"},
                                        "throw_dir": str(td)}))
    ob.enqueue("calibration", {"rig_id": "rig-7d7d7d7d7d7d", "calibration_id": "c0"})
    td = tmp_path / "new" / "t9"
    td.mkdir(parents=True)
    (td / "label.json").write_text("{}")
    (td / "cam0.webp").write_bytes(b"x")
    s.submit_throw({"capture_id": "n9", "rig_id": "seat-n2"}, str(td))
    s.post_calibration({"rig_id": "seat-n2", "calibration_id": "c1"})
    s.post_feedback({"rig_id": "seat-n2", "text": "red line again"})
    s.post_highscore({"player": "cat", "metric": 18})           # no rig stamp: sent as is

    assert s.flush() == 4
    assert [m["capture_id"] for m, _ in c.throws] == ["n9"]
    assert [p["calibration_id"] for p in c.cals] == ["c1"]
    assert len(c.feedback) == 1 and len(c.highscores) == 1
    assert s.pending() == 0 and s.rejected == ""
    aside = sorted((tmp_path / "outbox" / "orphaned").glob("*.json"))
    assert len(aside) == 5
    job = _json.loads(aside[0].read_text())
    assert job["payload"]["meta"]["rig_id"] == "rig-7d7d7d7d7d7d"     # never re-stamped
    assert "rig-7d7d7d7d7d7d" in job["set_aside"]["reason"]
    assert all((tmp_path / "old" / ("t%d" % i) / "cam0.webp").exists() for i in range(4))


def test_without_a_known_rig_id_nothing_is_set_aside(tmp_path):
    c = FakeClient()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    s.post_highscore({"player": "a", "metric": 1, "rig_id": "anything"})
    assert s.flush() == 1 and not (tmp_path / "outbox" / "orphaned").exists()


def test_two_tags_go_to_central_as_a_repeated_parameter(monkeypatch):
    """Group + variant reach central as ?tag=group:..&tag=variant:.. — scope first, variant last (an old central
    keeps only the last value, the variant: today's answer)."""
    import httpx
    from trainer.central_client import CentralClient
    seen = {}

    class _R:
        def raise_for_status(self): pass
        def json(self): return []

    def _get(url, params=None, **k):
        seen["q"] = str(httpx.QueryParams(params))
        return _R()
    monkeypatch.setattr(httpx, "get", _get)
    CentralClient("http://central", "tok").get_leaderboard("cricket", 20, tag=["group:abc", "variant:score"],
                                                           scope="group")
    assert seen["q"] == "mode=cricket&limit=20&tag=group%3Aabc&tag=variant%3Ascore&scope=group"


def test_trainer_outbox_enqueue_is_atomic_under_concurrent_readers(tmp_path):
    """The outbox writes each job atomically, so concurrent pending()+load() never see a
    0-byte or half-written *.json."""
    import threading

    ob = Outbox(str(tmp_path / "ob"))
    errors = []
    stop = threading.Event()

    def writer(tag):
        for i in range(60):
            ob.enqueue("highscore", {"tag": tag, "i": i, "pad": "x" * 256})

    def reader():
        while not stop.is_set():
            for p in ob.pending():
                try:
                    job = ob.load(p)
                    assert job["kind"] == "highscore"
                except FileNotFoundError:
                    continue
                except Exception as e:
                    errors.append(repr(e))

    r = threading.Thread(target=reader)
    w1 = threading.Thread(target=writer, args=(1,))
    w2 = threading.Thread(target=writer, args=(2,))
    r.start()
    w1.start()
    w2.start()
    w1.join()
    w2.join()
    stop.set()
    r.join()
    assert errors == [], f"concurrent reader saw partial outbox files: {errors[:5]}"
    assert ob.count() == 120
    assert list(ob.dir.glob("*.tmp")) == []

