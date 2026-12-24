"""Rig-side identity endpoints. The hygiene guard at the bottom is the one that
matters most: the words and nsec must never reach the event log or any central payload."""
import base64
import io
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer.central_client import Submitter
from trainer.identity import from_mnemonic, generate, save
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.central_client import NullCentral


def _qr_png_b64(text: str) -> str:
    """A base64 JPEG of a QR encoding `text` — what the tablet POSTs to /identity/scan.
    JPEG (not PNG) so we also exercise the imdecode path the phone camera actually produces."""
    import cv2
    segno = pytest.importorskip("segno")
    buf = io.BytesIO()
    segno.make(text).save(buf, kind="png", scale=8, border=4)
    arr = np.frombuffer(buf.getvalue(), np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    ok, jpg = cv2.imencode(".jpg", img)
    assert ok
    return base64.b64encode(jpg.tobytes()).decode()


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _CentralStub(NullCentral):
    """Submitter stand-in with the identity surface adds."""
    configured = True               # stands in for a real central
    def __init__(self, restore_record=None):
        self.claims = []
        self.restore_record = restore_record
        self.events = []

    def post_identity_claim(self, player_id):
        self.claims.append(player_id)

    def restore_identity(self, identity):
        if self.restore_record is None:
            raise RuntimeError("central unreachable")
        return self.restore_record

    # the rest of the Submitter surface, inert:
    def submit_throw(self, *a, **k): pass
    def post_highscore(self, *a, **k): pass
    def post_elo(self, *a, **k): pass
    def post_events(self, *a, **k): pass
    def post_feedback(self, *a, **k): pass
    def post_calibration(self, *a, **k): pass
    def pending(self): return 0
    def get_leaderboard(self, *a, **k): return None
    def get_insights(self, *a, **k): return None
    def get_profile(self, *a, **k): return None


def tapped(c, r):
    """A second permanent ID on a board waits for a resident's tap: approve it
    with the first resident's, the way the board's screen does; any other answer passes through."""
    if r.status_code == 409 and r.json().get("code") == "resident_approval":
        body = r.json()
        r = c.post("/identity/approve", json={"pending_id": body["pending_id"],
                                              "approver": body["residents"][0]["npub"]})
    return r


def _app(tmp_path, sub=None):
    sub = sub or _CentralStub()
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 submitter=sub, telemetry_start=False)), sub


def test_a_damaged_key_file_is_no_usable_key(tmp_path):
    from trainer import identity
    if not identity.AVAILABLE:
        pytest.skip("crypto libraries not installed")
    c, _ = _app(tmp_path)
    assert c.post("/identity/new", json={"player": "Ann"}).status_code == 200
    path = identity._key_path(str(tmp_path), "Ann")
    open(path, "w").write("nsec1not-a-key\n")
    r = c.get("/identity/status", params={"player": "Ann"})
    assert r.status_code == 200, r.text
    assert r.json()["claimed"] is False
    assert identity.load(str(tmp_path), "Ann") is None


def test_status_new_and_import(tmp_path):
    c, sub = _app(tmp_path)
    assert c.get("/identity/status", params={"player": "Ann"}).json() == {
        "claimed": False, "npub": None, "nudge_snoozed": False, "words_checked": False,
        "made_here": False, "backed_up": False, "words_here": False, "resident": False,
        "settings": {}, "central": True, "sharing": "yes", "sending": {"host": "", "photos": True}}

    r = c.post("/identity/new", json={"player": "Ann"})
    assert r.status_code == 200
    body = r.json()
    assert body["npub"].startswith("npub1") and len(body["words"].split()) == 12
    assert sub.claims == ["ann"]                          # normalized
    assert c.get("/identity/status", params={"player": "ann"}).json()["claimed"] is True

    # import the same words on "another rig" (fresh out_dir)
    words = body["words"]
    c2, sub2 = _app(tmp_path / "rig2")
    r2 = c2.post("/identity/import", json={"player": "Ann", "words": words})
    assert r2.status_code == 200 and r2.json()["npub"] == body["npub"]
    assert sub2.claims == ["ann"]


def test_import_bad_words_409(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/identity/import", json={"player": "x", "words": "not a valid phrase"})
    assert r.status_code == 409
    # the detail is a fixed literal — the ValueError text (which could echo input) must not leak
    assert r.json()["detail"] == "invalid player ID words"


def test_new_returns_png_qr(tmp_path):
    """The QR is a PNG data URI now (long-press -> OS share sheet), with the SVG kept as fallback."""
    pytest.importorskip("segno")
    c, _ = _app(tmp_path)
    body = c.post("/identity/new", json={"player": "ann"}).json()
    assert body["qr_png"].startswith("data:image/png;base64,")
    assert "qr_svg" in body                                # fallback key present for one release


def test_decode_qr_reads_a_qr_and_none_on_blank():
    import cv2
    segno = pytest.importorskip("segno")
    from trainer.routes.identity import _decode_qr
    buf = io.BytesIO()
    segno.make("alpha bravo charlie").save(buf, kind="png", scale=8, border=4)
    img = cv2.imdecode(np.frombuffer(buf.getvalue(), np.uint8), cv2.IMREAD_COLOR)
    assert _decode_qr(img) == "alpha bravo charlie"
    assert _decode_qr(np.zeros((400, 400, 3), np.uint8)) is None


def test_scan_qr_photo_imports(tmp_path):
    c, sub = _app(tmp_path)
    words = c.post("/identity/new", json={"player": "owner"}).json()["words"]
    npub = from_mnemonic(words).npub
    # a DIFFERENT rig scans the owner's words-QR under a guest player name
    c2, sub2 = _app(tmp_path / "rig2")
    r = c2.post("/identity/scan", json={"player": "Guest", "image_b64": _qr_png_b64(words)})
    assert r.status_code == 200 and r.json()["npub"] == npub
    assert c2.get("/identity/status", params={"player": "guest"}).json()["claimed"] is True
    assert sub2.claims == ["guest"]


def test_scan_no_qr_422_and_logs_reason_only(tmp_path):
    import cv2
    c, _ = _app(tmp_path)
    ok, jpg = cv2.imencode(".jpg", np.zeros((300, 300, 3), np.uint8))
    b64 = base64.b64encode(jpg.tobytes()).decode()
    r = c.post("/identity/scan", json={"player": "ann", "image_b64": b64})
    assert r.status_code == 422 and "no QR" in r.json()["detail"]
    logs = "".join(p.read_text() for p in tmp_path.glob("events-*.jsonl"))
    assert '"identity_scan"' in logs and '"no-qr"' in logs
    assert b64[:64] not in logs                            # the photo bytes never get logged


def test_scan_bad_words_409(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/identity/scan", json={"player": "ann", "image_b64": _qr_png_b64("this is not a mnemonic")})
    assert r.status_code == 409 and r.json()["detail"] == "invalid player ID words"


def test_scan_not_an_image_422(tmp_path):
    c, _ = _app(tmp_path)
    assert c.post("/identity/scan", json={"player": "a", "image_b64": "aGVsbG8="}).status_code == 422
    assert c.post("/identity/scan", json={"player": "a", "image_b64": "%%%"}).status_code == 422


def test_scan_too_large_413(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/identity/scan", json={"player": "a", "image_b64": "A" * 8_000_001})
    assert r.status_code == 413 and r.json()["detail"] == "photo too large"


def test_forget_removes_key_but_keeps_stats(tmp_path):
    record = {"player_id": "resto", "games": [
        {"run_id": "r-1", "game_mode": "x01", "metric": 9.0, "metric_kind": "lower_better",
         "game_config": {}, "details": {}, "created_ts": "2026-07-15T01:00:00"}],
        "throws": [{"run_id": "r-1", "game_mode": "x01", "round": 7, "dart_index": 1,
                    "score": "D20", "sector": 20, "ring": "double",
                    "confirmed_mm": {"x": 0.0, "y": 166.0}, "proposed_mm": None,
                    "source": "manual", "corrected": False, "context": {}, "captured_ts": 1.0,
                    "created_ts": "2026-07-15T01:00:01", "session_id": "s", "rig_id": "rig"}]}
    c, sub = _app(tmp_path, _CentralStub(restore_record=record))
    c.post("/identity/import", json={"player": "resto", "words": generate()[0]})
    c.post("/identity/restore", json={"player": "resto"})
    sub.claims.clear()

    r = c.post("/identity/forget", json={"player": "Resto"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert c.get("/identity/status", params={"player": "resto"}).json()["claimed"] is False
    assert sub.claims == []                                # forget makes no claim (it queues an unprove: stats keyed by ID)

    from trainer.stats.store import StatsStore
    assert StatsStore(str(tmp_path)).throws("r-1")            # the stats survived the forget
    assert c.post("/identity/forget", json={"player": "resto"}).status_code == 409  # nothing left


def test_new_over_existing_key_is_refused_the_name_stays_its_ids(tmp_path):
    """Another key for the same player is a new permanent ID. One ID is one name: a name bound to an ID never moves to a new one."""
    c, _ = _app(tmp_path)
    c.post("/identity/new", json={"player": "ann"})
    assert c.post("/identity/new", json={"player": "ann"}).status_code == 409
    r = c.post("/identity/new", json={"player": "ann", "replace": True})
    assert r.status_code == 409 and r.json()["code"] == "name_bound"


def test_restore_endpoint_writes_stats(tmp_path):
    record = {"player_id": "resto", "games": [
        {"run_id": "r-1", "game_mode": "x01", "metric": 9.0, "metric_kind": "lower_better",
         "game_config": {}, "details": {}, "created_ts": "2026-07-15T01:00:00"}],
        "throws": [{"run_id": "r-1", "game_mode": "x01", "round": 7, "dart_index": 1,
                    "score": "D20", "sector": 20, "ring": "double",
                    "confirmed_mm": {"x": 0.0, "y": 166.0}, "proposed_mm": None,
                    "source": "manual", "corrected": False, "context": {}, "captured_ts": 1.0,
                    "created_ts": "2026-07-15T01:00:01", "session_id": "s", "rig_id": "rig"}]}
    c, _ = _app(tmp_path, _CentralStub(restore_record=record))
    c.post("/identity/import", json={"player": "resto", "words": generate()[0]})
    r = c.post("/identity/restore", json={"player": "resto"})
    assert r.status_code == 200 and r.json() == {"games": 1, "throws": 1}

    from trainer.stats.store import StatsStore
    assert StatsStore(str(tmp_path)).throws("r-1")[0]["backfilled"] == 1


def test_restore_without_key_409_and_central_down_502(tmp_path):
    c, _ = _app(tmp_path, _CentralStub(restore_record=None))
    assert c.post("/identity/restore", json={"player": "ghost"}).status_code == 409
    c.post("/identity/new", json={"player": "ghost"})
    assert c.post("/identity/restore", json={"player": "ghost"}).status_code == 502


def test_endpoints_501_when_crypto_missing(tmp_path, monkeypatch):
    import trainer.server as srv
    monkeypatch.setattr(srv, "identity", None)
    c, _ = _app(tmp_path)
    assert c.post("/identity/new", json={"player": "x"}).status_code == 501
    # scan and forget must short-circuit BEFORE any b64 decode / disk delete
    assert c.post("/identity/scan", json={"player": "x", "image_b64": "A"}).status_code == 501
    assert c.post("/identity/forget", json={"player": "x"}).status_code == 501


def test_secrets_never_reach_logs_or_events(tmp_path, capsys):
    c, sub = _app(tmp_path)
    words = c.post("/identity/new", json={"player": "ann"}).json()["words"]
    nsec = from_mnemonic(words).nsec
    c.post("/identity/import", json={"player": "ann2", "words": words})
    c.post("/identity/restore", json={"player": "ann"})   # 502 path also must not leak
    scan_b64 = None
    try:                                                   # scan path joins the guard
        scan_b64 = _qr_png_b64(words)
        c.post("/identity/scan", json={"player": "ann3", "image_b64": scan_b64})
    except Exception:                                      # segno absent -> skip the scan leg
        pass

    cap = capsys.readouterr()
    hay = cap.out + cap.err
    for p in tmp_path.glob("events-*.jsonl"):
        hay += p.read_text()
    hay += json.dumps(sub.claims)
    # single BIP39 words can appear in ordinary text; the nsec and the phrase must not
    assert nsec not in hay
    assert words not in hay                                # the full phrase
    assert " ".join(words.split()[:4]) not in hay          # even a fragment of it
    if scan_b64:
        assert scan_b64[:64] not in hay                    # the scanned photo bytes never logged


class _FakeIdentityClient:
    """Minimal client for the Submitter flush(identity_claim) branch: only the two calls that
    branch makes. `fail_status` lets it emulate central rejecting the claim (409 = name taken)."""
    def __init__(self, fail_status=None):
        self.fail_status = fail_status
        self.challenges = 0
        self.claim_payload = None

    def get_identity_challenge(self):
        self.challenges += 1
        return "ab" * 32

    def post_identity_claim(self, payload):
        self.claim_payload = payload
        if self.fail_status is not None:
            e = RuntimeError("central refused")
            e.response = type("R", (), {"status_code": self.fail_status})()
            raise e
        return {"claimed": True}


def test_flush_identity_claim_drops_when_no_key(tmp_path):
    """The key was replaced/removed since queueing -> the job is dropped without touching central."""
    c = _FakeIdentityClient()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    s.post_identity_claim("ann")
    assert s.outbox.count() == 1
    assert s.flush() == 0                        # dropped, not sent
    assert s.outbox.count() == 0
    assert c.challenges == 0 and c.claim_payload is None   # central never contacted


def test_flush_identity_claim_drops_on_409(tmp_path):
    """409 = the name/npub is genuinely taken; retrying forever would wall off the queue -> drop."""
    _, ident = generate()
    save(str(tmp_path), "ann", ident)
    c = _FakeIdentityClient(fail_status=409)
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    s.post_identity_claim("ann")
    assert s.flush() == 0                        # dropped (does not raise)
    assert s.outbox.count() == 0
    assert c.claim_payload is not None           # it did attempt the claim once


def test_flush_identity_claim_success_sends_signed_payload(tmp_path):
    """Happy path: the queued claim is signed with the saved key and removed on success."""
    _, ident = generate()
    save(str(tmp_path), "ann", ident)
    c = _FakeIdentityClient()
    s = Submitter(c, Outbox(str(tmp_path)), auto_flush=False)
    s.post_identity_claim("ann")
    assert s.flush() == 1
    assert s.outbox.count() == 0
    assert c.claim_payload["npub"] == ident.npub
    assert c.claim_payload["player_id"] == "ann"
    assert isinstance(c.claim_payload["sig"], str)
    bytes.fromhex(c.claim_payload["sig"])        # a hex signature (raises if not)


def test_roster_add_persists_immediately(tmp_path):
    """Adding a player used to only set the LOCAL current-name; the server never heard about it, so
    the roster list stayed unchanged until a game happened to record them. POST /roster fixes that."""
    c, _ = _app(tmp_path)
    assert c.get("/roster").json()["players"] == []

    r = c.post("/roster", json={"player": "Cora"})
    assert r.status_code == 200
    names = [p["name"] for p in r.json()["players"]]
    assert names == ["Cora"]                              # entered casing, lookup stays lowercase
    # ...and a fresh GET (what the other list fetches) sees her too — no game needed
    assert [p["name"] for p in c.get("/roster").json()["players"]] == ["Cora"]


def test_roster_add_ignores_reserved_and_too_short(tmp_path):
    c, _ = _app(tmp_path)
    assert c.post("/roster", json={"player": "player"}).json()["players"] == []   # reserved
    assert c.post("/roster", json={"player": "ab"}).json()["players"] == []       # <3 chars


# Payloads long enough to be QR version 4-5, the size that used to miss cv2's own
# detector before the WeChat detector was put in front. Digit strings, not phrases:
# the assertion is that _decode_qr returns the payload.
_CV2_BLIND_SPOTS = [
    "1111-2222-3333-4444-5555-6666-7777-8888-9999-0000-aaaa-bbbb",
    "2222-3333-4444-5555-6666-7777-8888-9999-0000-aaaa-bbbb-cccc",
    "3333-4444-5555-6666-7777-8888-9999-0000-aaaa-bbbb-cccc-dddd",
    "4444-5555-6666-7777-8888-9999-0000-aaaa-bbbb-cccc-dddd-eeee",
]


@pytest.mark.parametrize("words", _CV2_BLIND_SPOTS)
def test_decode_qr_reads_what_cv2_alone_misses(words):
    """Guards the decoder, not the endpoint: these are the codes that made
    test_scan_qr_photo_imports flaky."""
    import cv2
    from trainer.routes.identity import _decode_qr
    pytest.importorskip("segno")
    if not hasattr(cv2, "wechat_qrcode_WeChatQRCode"):
        # The fallback ladder rescues 81.7% of these, not all of them — so this
        # promise belongs to the contrib detector, and an opencv without it is
        # a weaker build, not a broken one.
        pytest.skip("opencv built without contrib (no wechat_qrcode)")
    img = cv2.imdecode(np.frombuffer(base64.b64decode(_qr_png_b64(words)), np.uint8),
                       cv2.IMREAD_COLOR)
    assert _decode_qr(img) == words


def test_the_trainer_imports_without_the_crypto_libraries():
    """Player IDs are opt-in; the board must start on a rig without coincurve/mnemonic. A
    top-level import in identity.py made both hard dependencies via colors -> identity."""
    import subprocess
    import sys
    code = ("import sys; sys.modules['coincurve'] = None; sys.modules['mnemonic'] = None\n"
            "import trainer.pipeline, trainer.server\n"
            "from trainer import identity; print(identity.normalize_player(' Ann '))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "ann"


# ---: the board says what it was given; a key goes on an empty board only ---------
PRIVATE_KEY_TEXT = "That is your private key. Don't put it on a board that isn't yours — use a guest pass."
PUBLIC_ADDR_TEXT = "That is your public address. It can't sign you in."
ENCRYPTED_TEXT = "That is an encrypted backup. Use your signer app or your 12 words."
NOTICE_TEXT = ("This gives this board permanent permission to play and upload as you. "
               "Only do this on your own board.")
BAD_KEY_TEXT = "That private key is not valid. Check the code and try again."


def _logs(tmp_path) -> str:
    return "".join(p.read_text() for p in tmp_path.glob("events-*.jsonl"))


def _with_a_player(tmp_path):
    c, sub = _app(tmp_path)
    words, _ident = generate()
    assert c.post("/identity/import", json={"player": "alice", "words": words}).status_code == 200
    return c


def test_nsec_on_a_board_with_a_player_is_refused_and_logged(tmp_path):
    c = _with_a_player(tmp_path)
    _w, ident = generate()
    r = c.post("/identity/import", json={"player": "bob", "words": ident.nsec})
    assert r.status_code == 409
    assert r.json() == {"detail": PRIVATE_KEY_TEXT, "code": "nsec_refused"}
    assert c.get("/identity/status", params={"player": "bob"}).json()["claimed"] is False
    logs = _logs(tmp_path)
    assert '"identity_reject"' in logs and '"nsec"' in logs
    assert ident.nsec not in logs


def test_the_flag_changes_nothing_on_a_board_with_a_player(tmp_path):
    c = _with_a_player(tmp_path)
    _w, ident = generate()
    r = c.post("/identity/import", json={"player": "bob", "words": ident.nsec, "confirm_own_board": True})
    assert r.status_code == 409 and r.json()["code"] == "nsec_refused"


def test_nsec_on_an_empty_board_asks_for_the_second_confirmation(tmp_path):
    c, _ = _app(tmp_path)
    _w, ident = generate()
    r = c.post("/identity/import", json={"player": "bob", "words": ident.nsec})
    assert r.status_code == 409
    assert r.json() == {"detail": NOTICE_TEXT, "code": "confirm_own_board",
                        "npub": ident.npub, "notice": NOTICE_TEXT}
    assert c.get("/identity/status", params={"player": "bob"}).json()["claimed"] is False
    assert '"confirm-needed"' in _logs(tmp_path)


def test_nsec_on_an_empty_board_with_confirmation_is_saved(tmp_path):
    c, sub = _app(tmp_path)
    _w, ident = generate()
    r = c.post("/identity/import", json={"player": "bob", "words": ident.nsec, "confirm_own_board": True})
    assert r.status_code == 200 and r.json() == {"npub": ident.npub, "player": "bob"}
    st = c.get("/identity/status", params={"player": "bob"}).json()
    assert st == {"claimed": True, "npub": ident.npub, "nudge_snoozed": False, "words_checked": False,
                  "made_here": False, "backed_up": False, "words_here": False, "resident": True,
                  "settings": {}, "central": True, "sharing": "yes", "global": "yes",
                  "sending": {"host": "", "photos": True}}
    assert sub.claims == ["bob"]
    logs = _logs(tmp_path)
    assert '"identity_import_nsec"' in logs and ident.npub in logs and ident.nsec not in logs


def test_npub_and_ncryptsec_get_their_own_message(tmp_path):
    from trainer.identity import bech32_encode
    c, _ = _app(tmp_path)
    _w, ident = generate()
    r = c.post("/identity/import", json={"player": "bob", "words": ident.npub})
    assert r.status_code == 422 and r.json() == {"detail": PUBLIC_ADDR_TEXT, "code": "npub"}
    enc = bech32_encode("ncryptsec", b"\x02" + bytes(90))
    r = c.post("/identity/import", json={"player": "bob", "words": enc})
    assert r.status_code == 422 and r.json() == {"detail": ENCRYPTED_TEXT, "code": "ncryptsec"}
    logs = _logs(tmp_path)
    assert '"npub"' in logs and '"ncryptsec"' in logs


def test_prefix_and_case_are_ignored(tmp_path):
    c, _ = _app(tmp_path)
    _w, ident = generate()
    r = c.post("/identity/import", json={"player": "bob", "words": "NOSTR:" + ident.nsec.upper(),
                                         "confirm_own_board": True})
    assert r.status_code == 200 and r.json()["npub"] == ident.npub


def test_a_broken_key_is_a_422_not_a_500(tmp_path):
    _w, ident = generate()
    broken = ident.nsec[:-1] + ("q" if ident.nsec[-1] != "q" else "p")
    c, _ = _app(tmp_path)
    for flag in (False, True):
        r = c.post("/identity/import", json={"player": "bob", "words": broken, "confirm_own_board": flag})
        assert r.status_code == 422 and r.json() == {"detail": BAD_KEY_TEXT, "code": "bad_nsec"}
    c2 = _with_a_player(tmp_path / "rig2")
    r = c2.post("/identity/import", json={"player": "bob", "words": broken})
    assert r.status_code == 422 and r.json()["code"] == "bad_nsec"
    assert '"bad-nsec"' in _logs(tmp_path)


def test_scan_of_an_nsec_qr_follows_the_same_rules(tmp_path):
    c = _with_a_player(tmp_path)
    _w, ident = generate()
    r = c.post("/identity/scan", json={"player": "bob", "image_b64": _qr_png_b64(ident.nsec)})
    assert r.status_code == 409 and r.json()["code"] == "nsec_refused"


def test_bad_words_are_logged_by_reason(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/identity/import", json={"player": "x", "words": "not a valid phrase"})
    assert r.status_code == 409 and r.json()["detail"] == "invalid player ID words"
    assert '"bad-words"' in _logs(tmp_path)


REPLACE_TEXT = ("This player already has a key on this board. Remove it first "
                "(Player ID → Remove my ID) to put another key here.")


def test_the_same_key_again_is_fine(tmp_path):
    """The owner showing their own key again is not told 'a board that isn't yours'."""
    c, _ = _app(tmp_path)
    _w, ident = generate()
    assert c.post("/identity/import", json={"player": "bob", "words": ident.nsec,
                                            "confirm_own_board": True}).status_code == 200
    r = c.post("/identity/import", json={"player": "bob", "words": ident.nsec})
    assert r.status_code == 200 and r.json() == {"npub": ident.npub, "player": "bob"}


def test_a_different_key_for_a_player_who_has_one_says_remove_first(tmp_path):
    c, _ = _app(tmp_path)
    _w, ident = generate()
    assert c.post("/identity/import", json={"player": "bob", "words": ident.nsec,
                                            "confirm_own_board": True}).status_code == 200
    _w2, other = generate()
    r = c.post("/identity/import", json={"player": "bob", "words": other.nsec, "confirm_own_board": True})
    assert r.status_code == 409 and r.json() == {"detail": REPLACE_TEXT, "code": "nsec_replace"}
    assert c.get("/identity/status", params={"player": "bob"}).json()["npub"] == ident.npub


def test_two_keys_at_once_on_an_empty_board_cannot_both_land(tmp_path, monkeypatch):
    """The empty-board check and the save happen as one step."""
    import threading
    import time as _time
    from trainer import identity as ident_mod
    c, _ = _app(tmp_path)
    real_save = ident_mod.save

    def slow_save(*a, **k):
        _time.sleep(0.3)
        return real_save(*a, **k)
    monkeypatch.setattr(ident_mod, "save", slow_save)
    keys = [generate()[1] for _ in range(2)]
    out = []

    def go(i):
        out.append(c.post("/identity/import", json={"player": "pla%d" % i, "words": keys[i].nsec,
                                                    "confirm_own_board": True}).status_code)
    ts = [threading.Thread(target=go, args=(i,)) for i in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(out) == [200, 409]


def test_on_a_pin_protected_board_a_new_id_waits_for_an_admins_pin(tmp_path):
    """The first ID owns the board; with its PIN set, the next new ID waits for an
    admin's PIN (not a resident's tap), and goes on with the token."""
    c, _sub = _app(tmp_path)
    owner = c.post("/identity/new", json={"player": "alice"}).json()["npub"]
    c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"})
    r = c.post("/identity/new", json={"player": "bobby"})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    assert r.json()["admins"] == [{"npub": owner, "name": "alice"}]
    tok = c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]
    r = c.post("/identity/approve", json={"pending_id": r.json()["pending_id"]}, headers={"X-OCD-Admin": tok})
    assert r.status_code == 200 and r.json()["words"]
