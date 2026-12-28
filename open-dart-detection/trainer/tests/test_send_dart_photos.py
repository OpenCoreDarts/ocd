"""A board can play without sending dart photos.

No stored choice keeps sending. A damaged file stops sending. The config flag
wins. A dart picture leaves only when sending was on at the throw and at the
flush. Off queues nothing, stamps the visit as never sent, and leaves the local
label correctable. Scores and signed results still go.
"""
import json
import random
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import photo_pref
from trainer.central_client import NullCentral, Submitter
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.throw_source import Proposal


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class Model:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model", confidence=0.7)


class _Sub(NullCentral):
    configured = True

    def __init__(self, caps=True):
        self.throws = []
        self.highscores = []
        self.results = []
        self._caps = caps
        self.photo_free = False

    def submit_throw(self, meta, throw_dir):
        self.throws.append((dict(meta), str(throw_dir)))

    def post_highscore(self, payload):
        self.highscores.append(payload)

    def queue_run_result(self, event):
        self.results.append(event)

    def post_elo(self, payload):
        pass

    def post_events(self, *a, **k):
        pass

    def post_feedback(self, *a, **k):
        pass

    def post_calibration(self, *a, **k):
        pass

    def post_identity_claim(self, *a, **k):
        pass

    def pending(self):
        return 0

    def get_leaderboard(self, *a, **k):
        return None

    def get_insights(self, *a, **k):
        return None

    def get_profile(self, *a, **k):
        return None

    def known_capability(self, name):
        if self._caps is None:
            return None
        if name == "photo_free_global":
            return self.photo_free
        return bool(self._caps) and name == "plane_a_v2"


def _app(tmp_path, sub=None, **kw):
    sub = sub or _Sub()
    kw.setdefault("capture_fn", _frames)
    kw.setdefault("ts_fn", lambda: "1")
    kw.setdefault("telemetry_start", False)
    return TestClient(create_app(str(tmp_path), submitter=sub, **kw)), sub


def _play_count_up(c, rounds=1):
    r = c.post("/game/new", json={
        "mode": "count_up", "player": "Ann", "config": {"rounds": rounds},
    })
    assert r.status_code == 200, r.text
    for _ in range(3 * rounds):
        assert c.post("/throw", json={
            "confirmed_mm": {"x": 0.0, "y": 110.0},
            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
        }).status_code == 200
    return r.json()["run_id"]


def _off(c):
    r = c.post("/settings/photos", json={"send_dart_photos": False})
    assert r.status_code == 200, r.text
    return r.json()


def _pictures(root: Path):
    out = []
    for p in root.rglob("*"):
        if p.is_file() and (p.name.startswith("cam") or p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}):
            out.append(p)
    return out


def _log(tmp_path: Path) -> str:
    return "".join(p.read_text() for p in tmp_path.glob("events-*.jsonl"))


def test_no_stored_choice_sends_a_flushed_visit(tmp_path):
    c, sub = _app(tmp_path)
    _play_count_up(c)
    assert sub.throws, "an upgraded board keeps sending"
    assert any(m.get("ring") == "reference" or m.get("source") == "reference" for m, _td in sub.throws)


def test_off_queues_nothing_for_a_flushed_visit(tmp_path):
    c, sub = _app(tmp_path)
    _off(c)
    _play_count_up(c)
    assert sub.throws == []
    st = c.app.state.ctx.st
    assert st.last_flushed
    assert all(m.get("central_skipped") for m in st.last_flushed.values())


def test_off_queues_nothing_for_a_removed_dart(tmp_path):
    c, sub = _app(tmp_path, throw_source=Model(), batch_review=True)
    _off(c)
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}}).status_code == 200
    assert c.post("/detect").status_code == 200
    r = c.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    assert r.status_code == 200, r.text
    assert [m for m, _td in sub.throws if m.get("record") == "removed_dart"] == []
    assert c.app.state.ctx.stats.removed_darts()


def test_off_queues_nothing_for_an_undone_dart(tmp_path):
    c, sub = _app(tmp_path)
    _off(c)
    assert c.post("/game/new", json={
        "mode": "count_up", "player": "Ann", "config": {"rounds": 1},
    }).status_code == 200
    for _ in range(3):
        assert c.post("/throw", json={
            "confirmed_mm": {"x": 0.0, "y": 110.0},
            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
        }).status_code == 200
    assert sub.throws == []
    r = c.post("/undo")
    assert r.status_code == 200, r.text
    assert sub.throws == []


def test_off_queues_nothing_for_a_correction_after_the_flush(tmp_path):
    c, sub = _app(tmp_path)
    _off(c)
    _play_count_up(c)
    assert sub.throws == []
    r = c.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}})
    assert r.status_code == 200, r.text
    assert sub.throws == []


def test_the_local_label_is_still_corrected_when_photos_are_off(tmp_path):
    c, sub = _app(tmp_path)
    _off(c)
    _play_count_up(c)
    st = c.app.state.ctx.st
    td = Path(st.history[-1]["td"])
    before = json.loads((td / "label.json").read_text())
    r = c.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}})
    assert r.status_code == 200, r.text
    after = json.loads((td / "label.json").read_text())
    assert after["contact_mm"]["y"] == 105.0
    assert after["contact_mm"] != before.get("contact_mm")
    assert sub.throws == []


def test_revert_pull_works_with_photos_off(tmp_path):
    c, sub = _app(tmp_path, throw_source=Model(), batch_review=True)
    _off(c)
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}}).status_code == 200
    assert c.post("/detect").status_code == 200
    assert c.post("/detect").status_code == 200
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200
    assert c.get("/status").json()["resumable"] is True
    r = c.post("/visit/resume")
    assert r.status_code == 200, r.text
    assert len(c.app.state.ctx.st.held) == 2
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200
    assert sub.throws == []
    assert all(m.get("central_skipped") for m in c.app.state.ctx.st.last_flushed.values())


def test_resume_works_with_photos_off(tmp_path):
    c, sub = _app(tmp_path)
    _off(c)
    run_id = None
    r = c.post("/game/new", json={
        "mode": "match501", "player": "Ann",
        "config": {"players": ["Ann", "Bob"], "legs": 2, "ranked": False,
                   "starter_mode": "off", "leg_starter": 0},
    })
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    store = StatsStore(str(tmp_path))
    for i in range(1, 4):
        store.add_throw(
            run_id=run_id, round_idx=1, dart_in_visit=i, captured_ts=2.0 + i,
            score="S20", sector=20, ring="single", x_mm=1.0, y_mm=2.0, proposed_mm=None,
            source="model", corrected=False, late_add=False,
            context={"thrower": "Ann", "remaining_after": 501 - 20 * i},
        )
    store.close()
    c2, sub2 = _app(tmp_path, sub=_Sub())
    # The stored choice survives the new process.
    assert c2.get("/settings/photos").json()["send_dart_photos"] is False
    out = c2.post("/game/resume", json={"run_id": run_id})
    assert out.status_code == 200, out.text
    body = out.json()
    assert body.get("resumed") is True
    assert body["state"]["remaining"][0] == 441
    assert sub2.throws == []
    assert sub.throws == []


def test_the_choice_counts_when_the_visit_is_flushed(tmp_path):
    c, sub = _app(tmp_path)
    assert c.post("/game/new", json={
        "mode": "count_up", "player": "Ann", "config": {"rounds": 2},
    }).status_code == 200
    for _ in range(2):
        assert c.post("/throw", json={
            "confirmed_mm": {"x": 0.0, "y": 110.0},
            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
        }).status_code == 200
    _off(c)
    assert c.post("/throw", json={
        "confirmed_mm": {"x": 0.0, "y": 110.0},
        "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
    }).status_code == 200
    assert c.post("/visit/new").status_code == 200
    assert sub.throws == [], "a dart thrown while sending was off skips the visit"


def test_turning_sending_on_before_the_pull_does_not_send_darts_thrown_while_off(tmp_path):
    c, sub = _app(tmp_path)
    _off(c)
    assert c.post("/game/new", json={
        "mode": "count_up", "player": "Ann", "config": {"rounds": 2},
    }).status_code == 200
    for _ in range(2):
        assert c.post("/throw", json={
            "confirmed_mm": {"x": 0.0, "y": 110.0},
            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
        }).status_code == 200
    r = c.post("/settings/photos", json={"send_dart_photos": True})
    assert r.status_code == 200, r.text
    assert c.post("/throw", json={
        "confirmed_mm": {"x": 0.0, "y": 110.0},
        "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
    }).status_code == 200
    assert c.post("/visit/new").status_code == 200
    assert sub.throws == []
    st = c.app.state.ctx.st
    assert st.last_flushed
    assert all(m.get("central_skipped") for m in st.last_flushed.values())


def test_a_visit_flushed_while_on_is_still_sent_after_the_switch_goes_off(tmp_path):
    c, sub = _app(tmp_path)
    _play_count_up(c, rounds=1)
    sent = list(sub.throws)
    assert sent
    _off(c)
    assert sub.throws == sent


def test_turning_photos_back_on_does_not_send_a_skipped_visit(tmp_path):
    c, sub = _app(tmp_path)
    _off(c)
    _play_count_up(c)
    assert sub.throws == []
    r = c.post("/settings/photos", json={"send_dart_photos": True})
    assert r.status_code == 200, r.text
    corr = c.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}})
    assert corr.status_code == 200, corr.text
    assert sub.throws == []


def test_the_stage_folder_holds_no_picture_after_a_finished_game(tmp_path):
    c, _sub = _app(tmp_path)
    _off(c)
    _play_count_up(c)
    assert c.app.state.ctx.st.finished
    left = _pictures(tmp_path)
    assert left == [], left


def test_a_damaged_file_stops_sending_and_is_logged(tmp_path):
    (tmp_path / "settings.json").write_text("{not json")
    c, sub = _app(tmp_path)
    assert c.get("/settings/photos").json()["send_dart_photos"] is False
    _play_count_up(c)
    assert sub.throws == []
    assert "send_dart_photos" in _log(tmp_path)


def test_the_config_flag_wins_and_the_value_is_fixed(tmp_path, monkeypatch):
    (tmp_path / "settings.json").write_text(json.dumps({"send_dart_photos": True}))
    monkeypatch.setenv("DT_SEND_PHOTOS", "0")
    c, sub = _app(tmp_path)
    view = c.get("/settings/photos").json()
    assert view["send_dart_photos"] is False
    assert view["fixed"] is True
    _play_count_up(c)
    assert sub.throws == []
    r = c.post("/settings/photos", json={"send_dart_photos": True})
    assert r.status_code == 409


def test_the_switch_is_hidden_without_the_capability_and_shown_with_it(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "c").mkdir()
    hidden, _ = _app(tmp_path / "a", sub=_Sub(caps=False))
    assert hidden.get("/settings/photos").json()["offered"] is False
    unknown, _ = _app(tmp_path / "b", sub=_Sub(caps=None))
    assert unknown.get("/settings/photos").json()["offered"] is False
    shown, _ = _app(tmp_path / "c", sub=_Sub(caps=True))
    assert shown.get("/settings/photos").json()["offered"] is True
    (tmp_path / "d").mkdir()
    held, _ = _app(tmp_path / "d", sub=_Sub(caps=None))
    _off(held)
    view = held.get("/settings/photos").json()
    assert view["send_dart_photos"] is False
    assert view["offered"] is True


def test_a_board_with_no_stats_server_offers_no_switch(tmp_path):
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              telemetry_start=False))
    view = c.get("/settings/photos").json()
    assert view["offered"] is False
    assert view["stats_server"] is False
    assert "no dart photos" in view["note"].lower()


def test_photos_stay_off_when_the_server_stops_listing_the_capability(tmp_path):
    sub = _Sub(caps=True)
    c, sub = _app(tmp_path, sub=sub)
    _off(c)
    sub._caps = False
    view = c.get("/settings/photos").json()
    assert view["send_dart_photos"] is False
    assert view["offered"] is True
    assert "Global" in view["note"]
    _play_count_up(c)
    assert sub.throws == []


@pytest.mark.parametrize("answer,counts", [(True, True), (False, False), (None, False)])
def test_the_board_says_global_counts_without_photos_only_when_the_server_said_so(tmp_path, answer, counts):
    c, sub = _app(tmp_path)
    sub.photo_free = answer
    view = c.get("/settings/photos").json()
    assert view["global_without_photos"] is counts
    assert view["note"] == ""
    _off(c)
    view = c.get("/settings/photos").json()
    assert view["global_without_photos"] is counts
    assert view["note"] == ("" if counts else "Scores may not appear on Global.")


def test_a_board_with_no_stats_server_promises_nothing_about_global(tmp_path):
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              telemetry_start=False))
    assert c.get("/settings/photos").json()["global_without_photos"] is False


def test_a_score_and_a_signed_result_still_queue_when_photos_are_off(tmp_path):
    from trainer import identity, rig_key, sign_run
    from trainer.ocd_verify import base_run
    if not identity.AVAILABLE:
        pytest.skip("crypto libraries not installed")
    assert rig_key.load_or_create(str(tmp_path)) is not None
    c, sub = _app(tmp_path)
    _off(c)
    run_id = _play_count_up(c)
    assert sub.throws == []
    assert sub.highscores, "the score still leaves the board"
    sign_run.wait()
    signed = c.app.state.ctx.stats.signed_events_for_gid(base_run(run_id))
    assert signed, "the signed result is still written"


def test_a_stats_off_seat_is_unchanged_when_photos_are_on(tmp_path):
    c, sub = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "count_up", "player": "Bob",
        "config": {"rounds": 1, "stats_off": [True]},
    })
    assert r.status_code == 200, r.text
    for _ in range(3):
        assert c.post("/throw", json={
            "confirmed_mm": {"x": 0.0, "y": 110.0},
            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
        }).status_code == 200
    assert sub.throws == []
    assert all(m.get("central_skipped") for m in c.app.state.ctx.st.last_flushed.values())


def test_changing_the_switch_is_logged(tmp_path):
    c, _sub = _app(tmp_path)
    _off(c)
    assert "send_dart_photos" in _log(tmp_path)


def test_the_photo_switch_asks_for_a_pin(tmp_path):
    from trainer import identity
    if not identity.AVAILABLE:
        pytest.skip("crypto libraries not installed")
    from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of

    class Sub(_ClaimSub):
        def known_capability(self, name):
            return name == "plane_a_v2"

    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=Sub(), telemetry_start=False, rig_id="seat-n1"))
    assert c.post("/identity/new", json={"player": "Ann"}).status_code == 200
    owner = _npub_of(tmp_path, "Ann")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200
    blocked = c.post("/settings/photos", json={"send_dart_photos": False})
    assert blocked.status_code == 409 and blocked.json()["code"] == "admin_pin"
    token = c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]
    ok = c.post("/settings/photos", json={"send_dart_photos": False},
                headers={"X-OCD-Admin": token})
    assert ok.status_code == 200, ok.text
    assert ok.json()["send_dart_photos"] is False


class _Caps:
    def known_capability(self, name):
        return name == "plane_a_v2"

    def __getattr__(self, name):
        raise AttributeError(name)


def _queued(tmp_path, **kw):
    sub = Submitter(_Caps(), Outbox(str(tmp_path)), auto_flush=False)
    kw.setdefault("capture_fn", _frames)
    kw.setdefault("ts_fn", lambda: "1")
    kw.setdefault("telemetry_start", False)
    kw.setdefault("throw_source", Model())
    kw.setdefault("batch_review", True)
    return TestClient(create_app(str(tmp_path), submitter=sub, **kw)), sub


def _jobs(sub):
    out = []
    for p in sub.outbox.pending():
        job = sub.outbox.load(p)
        if job.get("kind") != "throw":
            continue
        meta = job["payload"]["meta"]
        td = Path(job["payload"]["throw_dir"])
        pics = [q for q in td.iterdir() if q.is_file() and q.name != "label.json"] if td.is_dir() else []
        out.append((meta, td, pics))
    return out


def _on(c):
    r = c.post("/settings/photos", json={"send_dart_photos": True})
    assert r.status_code == 200, r.text
    return r.json()


def _batch_visit(c, n=2):
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}}).status_code == 200
    for _ in range(n):
        assert c.post("/detect").status_code == 200
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200


def test_a_flush_while_sending_is_off_stamps_darts_central_never_got(tmp_path):
    c, sub = _app(tmp_path)
    _off(c)
    _play_count_up(c)
    st = c.app.state.ctx.st
    assert st.last_flushed
    assert all(m.get("central_skipped") for m in st.last_flushed.values())
    assert sub.throws == []


def test_off_then_on_then_revert_still_skips_the_visit(tmp_path):
    c, sub = _app(tmp_path, throw_source=Model(), batch_review=True)
    _off(c)
    _batch_visit(c)
    assert sub.throws == []
    _on(c)
    assert c.post("/visit/resume").status_code == 200
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200
    assert sub.throws == []


def test_a_fresh_visit_after_a_skipped_one_sends_when_on(tmp_path):
    c, sub = _app(tmp_path, throw_source=Model(), batch_review=True)
    _off(c)
    _batch_visit(c)
    assert sub.throws == []
    _on(c)

    def visit():
        assert c.post("/detect").status_code == 200
        assert c.post("/visit/commit").status_code == 200
        assert c.post("/visit/new").status_code == 200

    visit()
    assert sub.throws == [], "this round opened while sending was off, so its reference picture is gone"
    visit()
    assert sub.throws, "a round opened while sending is on goes normally"
    assert any(m.get("ring") == "reference" or m.get("source") == "reference" for m, _td in sub.throws)


def test_queued_pictures_survive_the_switch_going_off_then_undo(tmp_path):
    c, sub = _queued(tmp_path, batch_review=False)
    assert c.post("/game/new", json={
        "mode": "count_up", "player": "Ann", "config": {"rounds": 1},
    }).status_code == 200
    for _ in range(3):
        assert c.post("/throw", json={
            "confirmed_mm": {"x": 0.0, "y": 110.0},
            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
        }).status_code == 200
    before = _jobs(sub)
    assert before
    ref = next(td for m, td, pics in before if m.get("ring") == "reference" or m.get("source") == "reference")
    assert any(ref.glob("cam*"))
    _off(c)
    assert c.post("/undo").status_code == 200
    assert c.post("/throw", json={
        "confirmed_mm": {"x": 0.0, "y": 110.0},
        "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
    }).status_code == 200
    after = _jobs(sub)
    voids = [m for m, _td, _pics in after if m.get("record") == "removed_dart"]
    assert voids, "undo of a queued dart still voids it with sending off"
    assert all(not pics for m, _td, pics in after if m.get("record") == "removed_dart")
    held = next(td for m, td, _pics in after if td == ref or m.get("capture_id") == before[0][0].get("capture_id"))
    assert any(held.glob("cam*")), "a queued folder keeps its pictures"


def test_queued_pictures_survive_revert_after_the_switch_goes_off(tmp_path):
    c, sub = _queued(tmp_path)
    _batch_visit(c)
    queued = _jobs(sub)
    assert queued
    folders = {td for _m, td, pics in queued if pics}
    assert folders
    _off(c)
    assert c.post("/visit/resume").status_code == 200
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200
    for td in folders:
        if sub.outbox.holds_folder(td):
            assert any(p.is_file() for p in td.iterdir() if p.name != "label.json"), td


def test_removing_an_already_sent_dart_still_voids_it_with_photos_off(tmp_path):
    c, sub = _queued(tmp_path)
    _batch_visit(c)
    assert _jobs(sub)
    _off(c)
    assert c.post("/visit/resume").status_code == 200
    r = c.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    assert r.status_code == 200, r.text
    voids = [m for m, _td, pics in _jobs(sub) if m.get("record") == "removed_dart"]
    assert voids, "central still gets the void of a dart it already has"
    assert voids[0].get("voided_capture_id")
    pics = next(pics for m, _td, pics in _jobs(sub) if m.get("record") == "removed_dart")
    assert pics == []


def test_correcting_an_already_sent_dart_still_updates_with_photos_off(tmp_path):
    c, sub = _queued(tmp_path, batch_review=False)
    _play_count_up(c)
    assert _jobs(sub)
    _off(c)
    r = c.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}})
    assert r.status_code == 200, r.text
    updates = [m for m, _td, _pics in _jobs(sub) if m.get("update")]
    assert updates, "central still gets the new label"
    assert updates[-1]["confirmed_mm"]["y"] == 105.0


def test_recommit_of_a_reverted_dart_with_a_changed_label_updates_central(tmp_path):
    c, sub = _queued(tmp_path)
    _batch_visit(c)
    _off(c)
    assert c.post("/visit/resume").status_code == 200
    r = c.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 105.0}})
    assert r.status_code == 200, r.text
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200
    updates = [(m, td, pics) for m, td, pics in _jobs(sub)
               if m.get("update") or (m.get("confirmed_mm") or {}).get("y") == 105.0]
    assert updates, "a changed label of a dart central already has still leaves"
    assert all(not str(td).endswith(".nophoto") for _m, td, _pics in updates)
    assert all(m.get("update") or (m.get("confirmed_mm") or {}).get("y") == 105.0 for m, _td, _pics in updates)


def test_flight_frames_are_removed_when_sending_is_off(tmp_path):
    c, sub = _app(tmp_path, throw_source=Model(), batch_review=True)
    _off(c)
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}}).status_code == 200
    assert c.post("/detect").status_code == 200
    c.app.state.ctx.st.held[0]["flight"] = _frames()
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200
    left = [p for p in tmp_path.rglob("flight_cam*")]
    assert left == [], left
    assert sub.throws == []


def test_every_kind_of_picture_the_board_writes_is_removed(tmp_path):
    from trainer import frames_io, throw_store
    folder = tmp_path / "throw-01"
    folder.mkdir()
    frames = _frames()
    throw_store._write_cams(folder, frames)
    throw_store.save_flight(folder, frames)
    for cam in (0, 1, 2):
        (folder / frames_io.legacy_name(cam, "webp")).write_bytes(b"x")
        for k in range(frames_io.BURST_N):
            (folder / frames_io.burst_name(cam, k)).write_bytes(b"y")
    (folder / "label.json").write_text("{}")
    from trainer.photo_pref import release_pictures
    release_pictures(folder)
    left = sorted(p.name for p in folder.iterdir() if p.is_file())
    assert left == ["label.json"], left


@pytest.mark.parametrize("delay", [0.05, 0.3])
def test_async_save_still_loses_its_pictures_when_sending_is_off(tmp_path, monkeypatch, delay):
    import threading
    import trainer.pipeline.score as sc

    started = []
    real = threading.Thread

    class Late(real):
        def start(self):
            started.append(self)
            super().start()

        def run(self):
            time.sleep(delay)
            super().run()

    monkeypatch.setattr(sc.threading, "Thread", Late)
    c, sub = _app(tmp_path, async_save=True)
    _off(c)
    _play_count_up(c)
    for thread in started:
        if thread.name != "save-throw":
            continue
        thread.join(timeout=8)
        assert not thread.is_alive()
    assert _pictures(tmp_path) == []
    assert sub.throws == []


def test_a_marked_round_asks_the_save_to_skip_pictures(tmp_path, monkeypatch):
    import trainer.pipeline.score as sc
    seen = []
    orig = sc.throw_store.save_throw

    def spy(*a, **k):
        seen.append(k.get("pictures", True))
        return orig(*a, **k)

    monkeypatch.setattr(sc.throw_store, "save_throw", spy)
    c, _sub = _app(tmp_path)
    _off(c)
    _play_count_up(c)
    assert seen and all(flag is False for flag in seen)


def test_a_save_that_wrote_pictures_drops_them_when_the_marker_appears(tmp_path, monkeypatch):
    import trainer.photo_pref as pref
    import trainer.pipeline.score as sc
    wrote = {"done": False}
    orig_save = sc.throw_store.save_throw

    def save(*a, **k):
        out = orig_save(*a, **k)
        wrote["done"] = True
        return out

    monkeypatch.setattr(sc.throw_store, "save_throw", save)
    monkeypatch.setattr(pref, "kept_here", lambda folder: wrote["done"])
    c, _sub = _app(tmp_path)
    assert c.post("/game/new", json={
        "mode": "count_up", "player": "Ann", "config": {"rounds": 1},
    }).status_code == 200
    assert c.post("/throw", json={
        "confirmed_mm": {"x": 0.0, "y": 110.0},
        "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
    }).status_code == 200
    td = next(tmp_path.glob("session-*/round-*/throw-01"))
    assert wrote["done"]
    assert list(td.glob("cam*")) == []
    assert (td / "label.json").is_file()


def test_async_removed_dart_pictures_are_cleaned_when_sending_is_off(tmp_path):
    c, sub = _app(tmp_path, throw_source=Model(), batch_review=True, async_save=True)
    _off(c)
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}}).status_code == 200
    assert c.post("/detect").status_code == 200
    assert c.post("/review/remove", json={"idx": 0, "reason": "phantom"}).status_code == 200
    deadline = time.time() + 3
    while time.time() < deadline and _pictures(tmp_path):
        time.sleep(0.05)
    assert _pictures(tmp_path) == []
    assert sub.throws == []


def test_two_hundred_visits_leave_no_picture_when_sending_is_off(tmp_path):
    from trainer.photo_pref import kept_here
    c, sub = _app(tmp_path, throw_source=Model(), batch_review=True)
    _off(c)
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 200}}).status_code == 200
    for _ in range(200):
        assert c.post("/detect").status_code == 200
        assert c.post("/visit/commit").status_code == 200
        assert c.post("/visit/new").status_code == 200
    assert _pictures(tmp_path) == []
    assert kept_here(c.app.state.ctx.st.round_dir)
    assert sub.throws == []


def test_a_new_game_keeps_the_marker_of_a_round_opened_while_off(tmp_path):
    from trainer.photo_pref import kept_here
    c, _sub = _app(tmp_path, throw_source=Model(), batch_review=True)
    _off(c)
    _batch_visit(c)
    marked = Path(c.app.state.ctx.st.round_dir)
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}}).status_code == 200
    assert kept_here(marked)
    assert kept_here(c.app.state.ctx.st.round_dir)
    assert _pictures(tmp_path) == []


def test_stats_off_pictures_are_removed_when_sending_is_off(tmp_path):
    c, sub = _app(tmp_path)
    _off(c)
    r = c.post("/game/new", json={
        "mode": "count_up", "player": "Bob",
        "config": {"rounds": 1, "stats_off": [True]},
    })
    assert r.status_code == 200, r.text
    for _ in range(3):
        assert c.post("/throw", json={
            "confirmed_mm": {"x": 0.0, "y": 110.0},
            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
        }).status_code == 200
    assert sub.throws == []
    assert _pictures(tmp_path) == []


def test_empty_pulls_lose_their_pictures_when_sending_is_off(tmp_path):
    c, sub = _app(tmp_path, throw_source=Model(), batch_review=True)
    _off(c)
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}}).status_code == 200
    for _ in range(5):
        assert c.post("/visit/new").status_code == 200
    assert _pictures(tmp_path) == []
    assert sub.throws == []


def test_restart_with_sending_off_cleans_staged_pictures_and_keeps_a_queued_job(tmp_path):
    c, sub = _queued(tmp_path, batch_review=False)
    _play_count_up(c)
    queued = _jobs(sub)
    assert queued
    kept = queued[0][1]
    assert any(kept.glob("cam*"))
    stray = tmp_path / "session-1" / "round-0099" / "throw-01"
    stray.mkdir(parents=True)
    (stray / "cam0.png").write_bytes(b"pic")
    (stray / "label.json").write_text("{}")
    (tmp_path / "settings.json").write_text(json.dumps({"send_dart_photos": False}))
    c2, sub2 = _queued(tmp_path, batch_review=False)
    assert c2.get("/settings/photos").json()["send_dart_photos"] is False
    assert not (stray / "cam0.png").exists()
    assert (stray / "label.json").exists()
    assert any(kept.glob("cam*")), "a queued job survives the restart cleanup"
    assert sub2.outbox.count() >= 1


def test_the_config_flag_accepts_env_flag_spellings(tmp_path, monkeypatch):
    for raw, want in (("false", False), ("off", False), ("no", False), (" 0", False),
                      ("0", False), ("TRUE", True), ("yes", True), (" on", True)):
        monkeypatch.setenv("DT_SEND_PHOTOS", raw)
        folder = tmp_path / ("flag-%d" % len(list(tmp_path.iterdir())))
        folder.mkdir()
        c, _sub = _app(folder)
        assert c.get("/settings/photos").json()["send_dart_photos"] is want, raw
        assert c.get("/settings/photos").json()["fixed"] is True


def test_an_unreadable_config_flag_stops_sending_and_is_logged_once(tmp_path, monkeypatch):
    monkeypatch.setenv("DT_SEND_PHOTOS", "maybe")
    c, sub = _app(tmp_path)
    view = c.get("/settings/photos").json()
    assert view["send_dart_photos"] is False
    assert view["fixed"] is True
    _play_count_up(c)
    assert sub.throws == []
    log = _log(tmp_path)
    assert log.count("DT_SEND_PHOTOS") == 1


def test_the_hosted_page_is_refused_the_photo_switch(tmp_path):
    c, _sub = _app(tmp_path)
    hosted = {"x-dt-source": "hosted"}
    got = c.get("/settings/photos", headers=hosted)
    assert got.status_code == 403 and got.json()["code"] == "at_board"
    posted = c.post("/settings/photos", json={"send_dart_photos": False}, headers=hosted)
    assert posted.status_code == 403 and posted.json()["code"] == "at_board"
    assert c.get("/settings/photos").json()["send_dart_photos"] is True


def test_the_outbox_says_when_a_job_still_names_a_folder(tmp_path):
    box = Outbox(str(tmp_path))
    folder = tmp_path / "session-1" / "round-0001" / "throw-01"
    folder.mkdir(parents=True)
    assert box.holds_folder(folder) is False
    box.enqueue("throw", {"meta": {"capture_id": "x"}, "throw_dir": str(folder)})
    assert box.holds_folder(folder) is True
    spill = tmp_path / "spill" / "x"
    spill.mkdir(parents=True)
    box.enqueue("throw", {"meta": {"capture_id": "y"}, "throw_dir": str(spill)})
    assert box.holds_folder(spill) is True


def _drain(sub):
    import shutil
    for path in list(sub.outbox.pending()):
        job = sub.outbox.load(path)
        if job.get("kind") != "throw":
            continue
        sub.outbox.remove(path)
        if not (job.get("payload") or {}).get("meta", {}).get("update"):
            shutil.rmtree(job["payload"]["throw_dir"], ignore_errors=True)


def _pics_in(folder: Path):
    if not folder.is_dir():
        return []
    return [p for p in folder.rglob("*")
            if p.is_file() and (p.name.startswith("cam") or p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"})]


def test_a_round_opened_on_then_switched_off_never_sends_its_pictures(tmp_path):
    c, sub = _queued(tmp_path)
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}}).status_code == 200
    _off(c)
    assert c.post("/detect").status_code == 200
    assert c.post("/detect").status_code == 200
    _on(c)
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200
    assert _jobs(sub) == []


def test_a_phantom_after_the_switch_goes_on_still_sends_no_picture(tmp_path):
    c, sub = _queued(tmp_path)
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}}).status_code == 200
    _off(c)
    assert c.post("/detect").status_code == 200
    _on(c)
    r = c.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    assert r.status_code == 200, r.text
    jobs = _jobs(sub)
    assert all(not pics for _m, _td, pics in jobs)
    assert [m for m, _td, _pics in jobs if m.get("record") == "removed_dart"] == []


def test_undo_after_a_game_that_ended_while_off_sends_no_picture(tmp_path):
    c, sub = _queued(tmp_path, batch_review=False)
    assert c.post("/game/new", json={
        "mode": "count_up", "player": "Ann", "config": {"rounds": 1},
    }).status_code == 200
    for _ in range(2):
        assert c.post("/throw", json={
            "confirmed_mm": {"x": 0.0, "y": 110.0},
            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
        }).status_code == 200
    _off(c)
    assert c.post("/throw", json={
        "confirmed_mm": {"x": 0.0, "y": 110.0},
        "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
    }).status_code == 200
    _on(c)
    assert c.post("/undo").status_code == 200
    assert c.post("/throw", json={
        "confirmed_mm": {"x": 0.0, "y": 110.0},
        "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
    }).status_code == 200
    assert all(not pics for _m, _td, pics in _jobs(sub))
    assert _jobs(sub) == []


def test_revert_pull_with_every_dart_replaced_sends_no_picture(tmp_path):
    c, sub = _queued(tmp_path)
    _off(c)
    _batch_visit(c)
    _on(c)
    assert c.post("/visit/resume").status_code == 200
    for _ in range(2):
        assert c.post("/review/remove", json={"idx": 0, "reason": "phantom"}).status_code == 200
    assert c.post("/detect").status_code == 200
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200
    jobs = _jobs(sub)
    assert all(not pics for _m, _td, pics in jobs)
    assert not any(m.get("ring") == "reference" or m.get("source") == "reference" for m, _td, pics in jobs if pics)


def test_recommit_while_off_writes_no_pictures_into_a_freed_folder(tmp_path):
    from trainer.photo_pref import kept_here
    c, sub = _queued(tmp_path)
    _batch_visit(c)
    _drain(sub)
    _off(c)
    assert c.post("/visit/resume").status_code == 200
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200
    rnd = tmp_path / "session-1" / "round-0001"
    assert kept_here(rnd)
    assert _pics_in(rnd) == []


def test_a_changed_label_still_leaves_after_the_switch_is_on_again(tmp_path):
    c, sub = _queued(tmp_path)
    _batch_visit(c)
    _drain(sub)
    assert c.post("/visit/resume").status_code == 200
    _off(c)
    assert c.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 105.0}}).status_code == 200
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/detect").status_code == 200
    assert c.post("/visit/commit").status_code == 200
    _on(c)
    assert c.post("/visit/new").status_code == 200
    updates = [m for m, _td, pics in _jobs(sub) if m.get("update") or (m.get("confirmed_mm") or {}).get("y") == 105.0]
    assert updates, "a changed label of a dart central already has still leaves"
    assert all(not pics for _m, _td, pics in _jobs(sub))


def test_a_void_is_written_before_the_save_thread_and_then_sent(tmp_path, monkeypatch):
    import trainer.pipeline.removed as rm
    orig = rm._save

    def late(*a, **k):
        time.sleep(0.1)
        return orig(*a, **k)

    monkeypatch.setattr(rm, "_save", late)
    c, sub = _queued(tmp_path, async_save=True)
    _batch_visit(c, n=1)
    time.sleep(0.4)
    _drain(sub)
    _off(c)
    assert c.post("/visit/resume").status_code == 200
    assert c.post("/review/remove", json={"idx": 0, "reason": "phantom"}).status_code == 200
    voids = [(m, td) for m, td, _pics in _jobs(sub) if m.get("record") == "removed_dart"]
    assert voids, "the void is queued even when the picture save is late"
    assert (voids[0][1] / "label.json").is_file()
    sent = []
    sub.client.submit_removed = lambda meta, td: sent.append(meta.get("voided_capture_id")) or {}
    sub.flush()
    assert sent, "the void leaves on the first flush"


def test_a_sent_update_and_void_leave_no_second_folder(tmp_path):
    c, sub = _queued(tmp_path, batch_review=False)
    _play_count_up(c)
    _drain(sub)
    _off(c)
    assert c.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}}).status_code == 200
    assert c.post("/undo").status_code == 200
    sub.client.submit_throw = lambda meta, td: {}
    sub.client.submit_removed = lambda meta, td: {}
    sub.client.post_highscore = lambda payload: {}
    sub.client.takes_removed_reason = lambda reason: True
    sub.client.get_identity_challenge = lambda: "c"
    sub.client.post_identity_claim = lambda payload: {}
    sub.flush()
    left = [p for p in tmp_path.rglob("*") if p.is_dir() and (p.name.endswith(".nophoto") or p.name.startswith("removed-"))]
    assert left == [], left


def test_a_flush_with_sending_on_does_not_read_the_outbox(tmp_path, monkeypatch):
    from trainer.outbox import Outbox as Box
    calls = [0]
    orig_holds = Box.holds_folder
    orig_held = Box.held_folders

    def holds(self, folder):
        calls[0] += 1
        return orig_holds(self, folder)

    def held(self):
        calls[0] += 1
        return orig_held(self)

    monkeypatch.setattr(Box, "holds_folder", holds)
    monkeypatch.setattr(Box, "held_folders", held)
    c, sub = _queued(tmp_path)
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}}).status_code == 200
    assert c.post("/detect").status_code == 200
    assert c.post("/detect").status_code == 200
    assert c.post("/visit/commit").status_code == 200
    calls[0] = 0
    assert c.post("/visit/new").status_code == 200
    assert calls[0] == 0
    assert _jobs(sub)


def test_copy_and_restore_never_turn_sending_back_on(tmp_path):
    from trainer.photo_pref import PhotoPref
    (tmp_path / "settings.json").write_text(json.dumps({"send_dart_photos": False}))
    pref = PhotoPref(str(tmp_path))
    assert pref.sending() is False
    from trainer import backup
    from trainer.stats.store import StatsStore
    dest = tmp_path / "backups"
    dest.mkdir()
    store = StatsStore(str(tmp_path))
    try:
        store.new_game("A", "501", {}, "Ann", "rig", 1.0)
        (tmp_path / "settings.json").write_text(json.dumps({"send_dart_photos": True}))
        info = backup.export_archive(str(tmp_path), str(dest))
        (tmp_path / "settings.json").write_text(json.dumps({"send_dart_photos": False}))
        backup.import_archive(str(tmp_path), str(dest), info["name"], store)
        assert json.loads((tmp_path / "settings.json").read_text())["send_dart_photos"] is False
    finally:
        store.close()


def test_random_switch_sequences_keep_marked_rounds_clean(tmp_path):
    from trainer.photo_pref import kept_here
    rng = random.Random(20261223)
    c, sub = _queued(tmp_path, async_save=True)
    started = []
    real_start = threading.Thread.start

    def start(self):
        started.append(self)
        return real_start(self)

    threading.Thread.start = start
    try:
        assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 8}}).status_code == 200
        for _ in range(100):
            step = rng.choice(("detect", "commit", "pull", "off", "on", "remove", "resume", "correct"))
            if step == "detect":
                c.post("/detect")
            elif step == "commit":
                c.post("/visit/commit")
            elif step == "pull":
                c.post("/visit/new")
            elif step == "off":
                c.post("/settings/photos", json={"send_dart_photos": False})
            elif step == "on":
                c.post("/settings/photos", json={"send_dart_photos": True})
            elif step == "remove":
                c.post("/review/remove", json={"idx": 0, "reason": "phantom"})
            elif step == "resume":
                c.post("/visit/resume")
            else:
                c.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 105.0}})
            for thread in list(started):
                if thread.name in ("save-throw", "save-removed"):
                    thread.join(timeout=8)
            held = sub.outbox.held_folders()
            for meta, td, pics in _jobs(sub):
                if kept_here(td):
                    if meta.get("update") or meta.get("record") == "removed_dart":
                        assert pics == [], (meta.get("capture_id"), td, pics)
                elif pics == [] and td.is_dir() and not meta.get("update") and meta.get("record") != "removed_dart":
                    assert False, "queued job of an unmarked round lost a picture: %s" % td
            ended = not any(t.is_alive() and t.name in ("save-throw", "save-removed") for t in started)
            if ended:
                for marker in tmp_path.glob("session-*/round-*/no-photos"):
                    for folder in marker.parent.iterdir():
                        if not folder.is_dir() or not _pics_in(folder):
                            continue
                        assert str(folder.resolve()) in held, folder
    finally:
        threading.Thread.start = real_start


def test_a_reverted_dart_removed_with_sending_on_still_brings_its_pictures(tmp_path):
    """The void of a dart central has carries its pictures like any other removed dart."""
    c, sub = _queued(tmp_path)
    _batch_visit(c)
    assert c.post("/visit/resume").status_code == 200
    assert c.post("/review/remove", json={"idx": 0, "reason": "phantom"}).status_code == 200
    voids = [(m, pics) for m, _td, pics in _jobs(sub) if m.get("record") == "removed_dart"]
    assert len(voids) == 1
    assert voids[0][0].get("voided_capture_id")
    assert voids[0][1]


def test_the_switch_waits_for_a_pull_that_is_queueing_its_pictures(tmp_path):
    c, sub = _queued(tmp_path)
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}}).status_code == 200
    ctx = c.app.state.ctx
    done = threading.Event()

    def switch():
        photo_pref.sending_turned_off(ctx)
        done.set()

    with photo_pref.QUEUE_LOCK:
        t = threading.Thread(target=switch)
        t.start()
        assert not done.wait(0.3)
        assert not photo_pref.kept_here(ctx.st.round_dir)
    t.join(5)
    assert done.is_set()
    assert photo_pref.kept_here(ctx.st.round_dir)


def test_a_pull_queues_under_the_same_lock_as_the_switch(tmp_path, monkeypatch):
    c, sub = _queued(tmp_path)
    seen = []
    real = sub.submit_throw

    def submit(meta, td):
        got = []
        t = threading.Thread(target=lambda: got.append(photo_pref.QUEUE_LOCK.acquire(blocking=False)))
        t.start()
        t.join()
        if got == [True]:
            seen.append(meta.get("record") or "throw")
        return real(meta, td)

    monkeypatch.setattr(sub, "submit_throw", submit)
    _batch_visit(c)
    assert _jobs(sub)
    assert seen == []
    assert c.post("/visit/resume").status_code == 200
    assert c.post("/review/remove", json={"idx": 0, "reason": "phantom"}).status_code == 200
    assert seen == []


def _finish_one_round(c):
    assert c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}}).status_code == 200
    for _ in range(3):
        assert c.post("/detect").status_code == 200
    assert c.post("/visit/commit").status_code == 200


def test_undo_of_a_finished_game_while_off_marks_the_round_again_in_play(tmp_path):
    c, sub = _queued(tmp_path)
    _finish_one_round(c)
    st = c.app.state.ctx.st
    assert st.finished
    before = [str(td) for _m, td, pics in _jobs(sub) if pics]
    assert before
    _off(c)
    assert not photo_pref.kept_here(st.round_dir)
    assert c.post("/undo").status_code == 200
    assert photo_pref.kept_here(st.round_dir)
    assert c.post("/detect").status_code == 200
    _on(c)
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200
    assert [str(td) for _m, td, pics in _jobs(sub) if pics] == before


def test_switching_off_right_after_a_pull_leaves_the_visit_that_just_left(tmp_path):
    c, sub = _queued(tmp_path)
    _batch_visit(c)
    ctx = c.app.state.ctx
    sent = Path(_jobs(sub)[-1][1]).parent
    ctx.st.round_dir = sent                       # the next round is not open yet
    _off(c)
    assert not photo_pref.kept_here(sent)
    photo_pref.round_reopened(ctx.st, ctx)
    assert photo_pref.kept_here(sent)


def test_a_second_save_without_pictures_keeps_a_queued_burst_readable(tmp_path, monkeypatch):
    from trainer import frames_io, monitor, params, throw_store
    from trainer.tests.test_burst_ledger import _jpeg

    monkeypatch.setattr(params, "FRAME_STORE", "jpeg3")
    cams = {n: monitor._median_of(n, [_jpeg(10 * n + i) for i in range(3)]) for n in (0, 1, 2)}
    rd = throw_store.new_round(throw_store.new_session(str(tmp_path / "d"), "1"), 1, cams)
    td, _ = throw_store.save_throw(rd, 1, cams, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    sent = [frames_io.cam_files(td, n) for n in (0, 1, 2)]
    assert all(len(f) == 3 for f in sent)
    throw_store.save_throw(rd, 1, cams, {"x": 0.0, "y": 110.0}, 1, "reference", "1", pictures=False)
    assert [frames_io.cam_files(td, n) for n in (0, 1, 2)] == sent
    photo_pref.release_pictures(td)
    _td, label = throw_store.save_throw(rd, 1, cams, {"x": 0.0, "y": 110.0}, 1, "reference", "1", pictures=False)
    assert "frames" not in label


def test_a_dart_held_while_off_right_after_the_bull_off_keeps_its_pictures_here(tmp_path):
    c, sub = _queued(tmp_path)
    assert c.post("/game/new", json={"mode": "x01", "config": {
        "players": ["Ann", "Bob"], "start": 301, "starter_mode": "bulloff_official"}}).status_code == 200
    st = c.app.state.ctx.st
    for i in range(8):
        if st.mode == "x01" and i:
            break
        c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 5.0 + 40 * i},
                               "proposed_mm": {"x": 0.0, "y": 5.0}, "source": "model"})
        c.post("/visit/commit")
    assert st.mode == "x01"
    before = [str(td) for _m, td, pics in _jobs(sub) if pics]
    assert before
    _off(c)
    assert photo_pref.kept_here(st.round_dir)
    assert c.post("/detect").status_code == 200
    assert st.held
    _on(c)
    assert c.post("/visit/commit").status_code == 200
    assert c.post("/visit/new").status_code == 200
    assert [str(td) for _m, td, pics in _jobs(sub) if pics] == before


def test_the_setting_is_read_without_asking_the_stats_server():
    class Asks(_Sub):
        def has_capability(self, _name):
            pytest.fail("the settings page waited for the network")

        def known_capability(self, name):
            return name == "plane_a_v2"

    assert photo_pref.capability(Asks()) is True


def test_a_picture_folder_of_a_set_aside_upload_is_held(tmp_path):
    box = Outbox(str(tmp_path))
    folder = tmp_path / "session-1" / "round-1" / "throw-00"
    folder.mkdir(parents=True)
    box.set_aside(box.enqueue("throw", {"throw_dir": str(folder)}), "bad_meta")
    assert box.pending() == []
    assert box.holds_folder(folder)
