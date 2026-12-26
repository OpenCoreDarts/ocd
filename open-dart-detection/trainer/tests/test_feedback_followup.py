"""Quick snap from the tablet, the words added later on a PC.

A tablet is a bad keyboard mid-match. The player sends the screen with no words, sees a short
reference, and later opens the board's page on a PC (#feedback) to type what went wrong. The PC
has no ocdarts.com key: the board keeps its recent reports and sends the words with its own rig
token — riding along with the report while it is still queued, or as a note job once delivered.
"""
import base64
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from trainer.routes.feedback_followup import _ref

from trainer.central_client import NullCentral, Submitter
from trainer.feedback_history import KEEP, FeedbackHistory, public
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.tests.test_central_client import _http_error

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
PNG_B64 = base64.b64encode(PNG).decode()
JSON = {"Content-Type": "application/json"}


class Central:
    """central's two feedback routes, recorded; `note_status` makes the note route refuse."""
    def __init__(self):
        self.reports, self.notes, self.up, self.note_status = [], [], True, None

    def post_feedback(self, payload):
        if not self.up:
            raise RuntimeError("offline")
        self.reports.append(payload)
        return {"ok": True, "id": 100 + len(self.reports)}

    def post_feedback_note(self, central_id, note):
        if not self.up:
            raise RuntimeError("offline")
        if self.note_status:
            raise _http_error(self.note_status)
        self.notes.append((central_id, note))
        return {"ok": True, "id": central_id}


def _board(tmp_path):
    central = Central()
    sub = Submitter(central, Outbox(str(tmp_path)), auto_flush=False)
    app = create_app(out_dir=str(tmp_path), stage_dir=str(tmp_path / "stage"), submitter=sub,
                     telemetry_start=False)
    return TestClient(app), sub, central


# --- the history ------------------------------------------------------------------------------
def test_the_history_keeps_the_last_reports_and_their_pictures_only(tmp_path):
    h = FeedbackHistory(tmp_path)
    refs = [h.add(note="n%d" % i, player="", screenshot_b64=PNG_B64, has_audio=False,
                  status="queued")["ref"] for i in range(KEEP + 3)]
    kept = [e["ref"] for e in h.recent()]
    assert kept == list(reversed(refs[-KEEP:])), "newest first, the oldest gone"
    assert all(h.shot_path(r).exists() for r in refs[-KEEP:])
    assert not any(h.shot_path(r).exists() for r in refs[:3]), "a dropped report keeps no picture"


def test_a_reference_is_short_and_readable(tmp_path):
    h = FeedbackHistory(tmp_path)
    ref = h.add(note="", player="", screenshot_b64=None, has_audio=False, status="queued")["ref"]
    assert len(ref) == 6 and not set(ref) & set("01ilo")


def test_a_picture_that_is_not_a_png_is_not_kept(tmp_path):
    h = FeedbackHistory(tmp_path)
    e = h.add(note="", player="", screenshot_b64=base64.b64encode(b"<svg/>").decode(),
              has_audio=False, status="queued")
    assert e["has_shot"] is False and not h.shot_path(e["ref"]).exists()


def test_a_screenshot_over_the_decoded_size_cap_is_refused(tmp_path):
    """The UI raster is at most 1600 px, and the cameras pack stays under 4 MB."""
    from trainer.feedback_history import SHOT_MAX
    assert SHOT_MAX == 4 * 1024 * 1024
    c, _, central = _board(tmp_path)
    huge = b"\x89PNG\r\n\x1a\n" + b"0" * SHOT_MAX
    r = c.post("/feedback", json={"text": "too big", "screenshot_b64": base64.b64encode(huge).decode()})
    assert r.status_code == 413
    assert list((tmp_path / "feedback").glob("*.png")) == []
    assert central.reports == []


def test_only_the_newest_screenshots_are_kept_and_report_text_stays(tmp_path):
    from trainer.feedback_history import SHOT_KEEP
    h = FeedbackHistory(tmp_path)
    refs = [h.add(note="n%d" % i, player="", screenshot_b64=PNG_B64, has_audio=False,
                  status="queued")["ref"] for i in range(KEEP)]
    (tmp_path / "feedback" / "orphan1.png").write_bytes(PNG)
    (tmp_path / "feedback" / "orphan2.png").write_bytes(PNG)
    newest = h.add(note="n%d" % KEEP, player="", screenshot_b64=PNG_B64, has_audio=False,
                   status="queued")["ref"]
    shots = list((tmp_path / "feedback").glob("*.png"))
    assert SHOT_KEEP == KEEP
    assert len(shots) <= SHOT_KEEP
    kept = h.recent()
    assert [e["note"] for e in kept] == ["n%d" % i for i in range(KEEP, 0, -1)]
    got = h.get(newest)
    assert got is not None and got["note"] == "n%d" % KEEP
    assert h.get(refs[0]) is None


# --- quick snap -------------------------------------------------------------------------------
def test_a_quick_snap_needs_no_words_and_gives_a_reference(tmp_path):
    c, sub, central = _board(tmp_path)
    r = c.post("/feedback", json={"text": "", "quick": True, "screenshot_b64": PNG_B64, "client": {"msg": "x"}})
    body = r.json()
    assert r.status_code == 200 and body["ok"] and len(body["ref"]) == 6
    sub.flush()
    assert central.reports[0]["text"] == "" and central.reports[0]["ref"] == body["ref"]
    assert central.reports[0]["context"]["quick"] is True


def test_an_empty_send_without_quick_is_refused(tmp_path):
    c, _, central = _board(tmp_path)
    assert c.post("/feedback", json={"text": "   "}).status_code == 400
    assert central.reports == []


def test_the_reference_travels_to_central_in_the_context(tmp_path, monkeypatch):
    """central's own id comes back later; the board's reference is what the player saw."""
    from trainer.central_client import CentralClient
    sent = {}

    def fake_post(url, data=None, files=None, headers=None, timeout=None):
        sent.update(data=data, files=files, url=url)
        return type("R", (), {"raise_for_status": lambda self: None, "json": lambda self: {"id": 7}})()
    monkeypatch.setattr("httpx.post", fake_post)
    CentralClient("https://central.example", "tok").post_feedback(
        {"rig_id": "r", "text": "", "ref": "abc234", "context": {"quick": True}})
    assert json.loads(sent["data"]["context"]) == {"quick": True, "feedback_ref": "abc234"}
    assert sent["files"] is None


# --- finishing it on a PC ---------------------------------------------------------------------
def test_words_typed_while_the_report_is_queued_go_out_with_it(tmp_path):
    c, sub, central = _board(tmp_path)
    central.up = False
    ref = c.post("/feedback", json={"text": "", "quick": True}).json()["ref"]
    sub.flush()                                                     # offline: still queued
    got = c.post("/feedback/%s/note" % ref, json={"note": "T20 counted as 5"}).json()
    assert got["status"] == "queued" and got["note_pending"] is True
    central.up = True
    sub.flush()
    assert central.reports[0]["text"] == "T20 counted as 5" and central.notes == []
    row = c.get("/feedback/recent").json()["reports"][0]
    assert row["status"] == "sent" and row["note_pending"] is False


def test_words_added_after_delivery_follow_as_a_note_with_the_central_id(tmp_path):
    c, sub, central = _board(tmp_path)
    ref = c.post("/feedback", json={"text": "", "quick": True}).json()["ref"]
    sub.flush()
    assert central.reports and central.notes == []
    assert c.post("/feedback/%s/note" % ref, json={"note": "leg 2, dart 3"}).json()["note_pending"] is True
    sub.flush()
    assert central.notes == [(101, "leg 2, dart 3")]
    assert c.get("/feedback/recent").json()["reports"][0]["note_pending"] is False
    # edited twice before the queue runs: one note job, the latest words
    c.post("/feedback/%s/note" % ref, json={"note": "a"})
    c.post("/feedback/%s/note" % ref, json={"note": "b"})
    sub.flush()
    assert central.notes[-1] == (101, "b") and len(central.notes) == 2


def test_a_note_central_refuses_is_marked_never_claimed_sent(tmp_path):
    """An old central has no note route (404). The PC view must say so, not show it as sent."""
    c, sub, central = _board(tmp_path)
    ref = c.post("/feedback", json={"text": "", "quick": True}).json()["ref"]
    sub.flush()
    central.note_status = 404
    c.post("/feedback/%s/note" % ref, json={"note": "words"})
    sub.flush()
    row = c.get("/feedback/recent").json()["reports"][0]
    assert row["status"] == "refused" and row["note_pending"] is True and row["detail"]
    assert sub.pending() == 0, "a refused note must not wall off the queue"


def test_the_pc_view_lists_reports_and_serves_their_pictures(tmp_path):
    c, _, _ = _board(tmp_path)
    ref = c.post("/feedback", json={"text": "", "quick": True, "screenshot_b64": PNG_B64}).json()["ref"]
    row = c.get("/feedback/recent").json()["reports"][0]
    assert row["ref"] == ref and row["shot"] == "/feedback/%s/shot.png" % ref
    assert c.get(row["shot"]).content == PNG
    assert c.get("/feedback/zzzzzz/shot.png").status_code == 404
    assert c.get("/feedback/..%2Fhistory.json/shot.png").status_code == 404
    assert c.get("/feedback/%s%%0A/shot.png" % ref).status_code == 404


def test_a_report_ref_with_a_trailing_line_break_is_refused():
    with pytest.raises(HTTPException) as err:
        _ref("abcdef\n")
    assert err.value.status_code == 404


def test_a_note_needs_json_and_an_existing_report(tmp_path):
    """A web page the tablet visits can POST a form to the board, never JSON."""
    c, _, _ = _board(tmp_path)
    ref = c.post("/feedback", json={"text": "", "quick": True}).json()["ref"]
    r = c.post("/feedback/%s/note" % ref, content="note=spam", headers={"Content-Type": "text/plain"})
    assert r.status_code == 415
    assert c.post("/feedback/%s/note" % ref, json={"note": 5}).status_code == 400
    assert c.post("/feedback/abcdef/note", json={"note": "x"}).status_code == 404
    assert c.get("/feedback/recent").json()["reports"][0]["note"] == ""


def test_feedback_note_requires_admin_pin_on_pin_board(tmp_path):
    import pytest
    from trainer import identity
    from trainer.tests.test_every_player_an_id import _npub_of
    if not identity.AVAILABLE:
        pytest.skip("crypto libraries not installed")
    c, _, _ = _board(tmp_path)
    ref = c.post("/feedback", json={"text": "", "quick": True}).json()["ref"]
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200

    r = c.post("/feedback/%s/note" % ref, json={"note": "tampered"})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    rh = c.post("/feedback/%s/note" % ref, json={"note": "tampered"}, headers={"x-dt-source": "hosted"})
    assert rh.status_code == 403 and rh.json()["code"] == "at_board"

    tok = c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]
    ok = c.post("/feedback/%s/note" % ref, json={"note": "real note"}, headers={"X-OCD-Admin": tok})
    assert ok.status_code == 200 and ok.json()["note"] == "real note"


def test_post_feedback_requires_admin_pin_and_protects_board_mic_clip(tmp_path, monkeypatch):
    import pytest
    from trainer import board_mic, identity
    from trainer.tests.test_board_mic import FakeArecord
    from trainer.tests.test_every_player_an_id import _npub_of
    if not identity.AVAILABLE:
        pytest.skip("crypto libraries not installed")
    monkeypatch.setattr(board_mic, "capture_devices", lambda: ["plughw:1,0"])
    monkeypatch.setattr(board_mic.shutil, "which", lambda n: "/usr/bin/arecord")
    monkeypatch.setattr(board_mic.subprocess, "Popen", lambda argv, **kw: FakeArecord(argv))
    c, _sub, _central = _board(tmp_path)
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200
    tok = c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]
    hdr = {"X-OCD-Admin": tok}
    assert c.post("/feedback/mic/start", json={}, headers=hdr).status_code == 200
    assert c.post("/feedback/mic/stop", json={}, headers=hdr).status_code == 200

    # Unauthenticated LAN caller cannot post feedback or steal the recorded mic clip.
    r = c.post("/feedback", json={"text": "steal", "board_mic": True})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    rh = c.post("/feedback", json={"text": "hosted"}, headers={"x-dt-source": "hosted"})
    assert rh.status_code == 403 and rh.json()["code"] == "at_board"

    # Admin's clip is still intact and can be sent with a valid admin token.
    ok = c.post("/feedback", json={"text": "admin report", "board_mic": True}, headers=hdr)
    assert ok.status_code == 200 and ok.json()["ok"] is True


def test_no_central_records_nothing_to_finish(tmp_path):
    app = create_app(out_dir=str(tmp_path), stage_dir=str(tmp_path / "stage"), telemetry_start=False)
    c = TestClient(app)
    assert c.post("/feedback", json={"text": "", "quick": True}).json()["no_central"] is True
    got = c.get("/feedback/recent").json()
    assert got == {"reports": [], "connected": False}


def test_the_screen_can_ask_before_anybody_types_whether_a_report_can_leave(tmp_path):
    off = TestClient(create_app(out_dir=str(tmp_path / "a"), stage_dir=str(tmp_path / "a" / "stage"), telemetry_start=False))
    assert off.get("/feedback/connected").json() == {"connected": False}
    c, _, _ = _board(tmp_path / "b")
    assert c.get("/feedback/connected").json() == {"connected": True}


def test_null_central_has_the_note_surface():
    n = NullCentral()
    assert n.post_feedback_note("abc234") is None and n.attach_feedback_history(None) is None


def test_public_says_whether_central_has_the_words():
    e = {"ref": "abc234", "ts": 1.0, "note": "x", "sent_note": "x", "status": "sent", "has_shot": False}
    assert public(e)["note_pending"] is False and public(e)["shot"] is None
    assert public({**e, "note": "y"})["note_pending"] is True


def _queued(tmp_path, central, rig_id=None):
    sub = Submitter(central, Outbox(str(tmp_path)), auto_flush=False, rig_id=rig_id)
    h = FeedbackHistory(tmp_path)
    sub.attach_feedback_history(h)
    return sub, h


def test_a_voice_note_an_old_central_did_not_keep_is_marked(tmp_path):
    """A central from before voice notes takes the report and ignores the clip (no "audio": true)."""
    central = Central()
    sub, h = _queued(tmp_path, central)
    ref = h.add(note="", player="", screenshot_b64=None, has_audio=True, status="queued")["ref"]
    sub.post_feedback({"rig_id": "r", "ref": ref, "text": "", "audio_b64": "T2dnUw=="})
    sub.flush()
    row = public(h.get(ref) or {})
    assert row["status"] == "sent" and row["audio_lost"] is True and row["has_audio"] is False
    assert "voice note" in row["detail"]


def test_a_clip_central_will_not_take_is_set_aside_not_retried(tmp_path):
    class Refuses(Central):
        def post_feedback(self, payload):
            raise _http_error(415)
    sub, h = _queued(tmp_path, Refuses())
    ref = h.add(note="", player="", screenshot_b64=None, has_audio=True, status="queued")["ref"]
    sub.post_feedback({"rig_id": "r", "ref": ref, "text": "", "audio_b64": "eA=="})
    sub.flush()
    assert sub.pending() == 0, "a 415 must not sit at the head of the queue"
    assert (h.get(ref) or {})["status"] == "refused"


def test_a_note_job_goes_out_on_a_board_with_its_rig_id(tmp_path):
    """The note job carries no rig id of its own, so the stamped-elsewhere check never sets it aside."""
    central = Central()
    sub, h = _queued(tmp_path, central, rig_id="seat-n2")
    ref = h.add(note="", player="", screenshot_b64=None, has_audio=False, status="queued")["ref"]
    sub.post_feedback({"rig_id": "seat-n2", "ref": ref, "text": ""})
    sub.flush()
    h.set_note(ref, "words")
    sub.post_feedback_note(ref)
    sub.flush()
    assert central.notes == [(101, "words")] and sub.pending() == 0
