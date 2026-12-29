"""Players & IDs on a PIN-protected board.

Two shapes: the requests that wait today (a parked new ID or import; an arrived household pass) keep
waiting, list the admins with a PIN instead of the residents, and are approved with an admin's token;
every other gated route answers 409 `admin_pin` and the screen sends it again with the token. A tap on
a name approves nothing. (An open board answers as before: test_admin_open_board.)"""
import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_household import WORDS, _key, member_phone
from trainer.tests.test_identity import other_words
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN = "2580"
WORDS2 = other_words()


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id="seat-n1")


@pytest.fixture
def board(tmp_path):
    """tester owns the board and has a PIN: the board is PIN-protected."""
    c = TestClient(_app(tmp_path))
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    return c, owner, tmp_path


def _tok(c, owner):
    return {"X-OCD-Admin": c.post(A + "/unlock", json={"npub": owner, "pin": PIN}).json()["token"]}


def _admin_pin(r):
    assert r.status_code == 409, r.text
    b = r.json()
    assert b["code"] == "admin_pin" and b["detail"] == "An admin approves this: enter your PIN."
    assert [a["name"] for a in b["admins"]] == ["tester"]
    return b


@pytest.mark.parametrize("route,body", [
    ("/identity/new", {"player": "tester2"}),
    ("/identity/import", {"player": "tester2", "words": WORDS}),
    ("/identity/scan-text", {"player": "tester2", "text": WORDS2}),
])
def test_a_new_id_waits_for_an_admins_pin_and_a_tap_approves_nothing(board, route, body):
    c, owner, out = board
    b = _admin_pin(c.post(route, json=body))
    assert b["pending_id"] and b["player"] == "tester2" and b["expires_s"] == 120
    assert "residents" not in b
    # the owner's name tapped, as on an open board: nothing happens
    r = c.post("/identity/approve", json={"pending_id": b["pending_id"], "approver": owner})
    _admin_pin(r)
    assert identity.load(str(out), "tester2") is None
    # the PIN approves it, and stays good for the next thing
    h = _tok(c, owner)
    r = c.post("/identity/approve", json={"pending_id": b["pending_id"]}, headers=h)
    assert r.status_code == 200, r.text
    assert identity.load(str(out), "tester2") is not None
    assert c.get(A + "/state", headers=h).json()["you"]["npub"] == owner


def test_the_request_sent_again_with_the_token_goes_straight_on(board):
    c, owner, out = board
    _admin_pin(c.post("/identity/new", json={"player": "tester2"}))
    r = c.post("/identity/new", json={"player": "tester2"}, headers=_tok(c, owner))
    assert r.status_code == 200 and r.json()["words"]
    assert identity.load(str(out), "tester2") is not None


def test_a_missing_token_does_not_use_up_the_waiting_request(board):
    c, owner, _out = board
    b = _admin_pin(c.post("/identity/new", json={"player": "tester2"}))
    _admin_pin(c.post("/identity/approve", json={"pending_id": b["pending_id"]}))
    r = c.post("/identity/approve", json={"pending_id": b["pending_id"]}, headers=_tok(c, owner))
    assert r.status_code == 200, r.text


def test_a_protected_board_where_nobody_lives_still_asks(tmp_path):
    """The owner can be a claimed board-made ID: nobody is a resident, and the words still wait."""
    c = TestClient(_app(tmp_path))
    c.post("/roster", json={"player": "kiddo"})
    kid = _npub_of(tmp_path, "kiddo")
    c.post(A + "/claim", json={"npub": kid})
    c.post(A + "/pin", json={"npub": kid, "pin": PIN})
    assert c.app.state.ctx.residents() == []
    r = c.post("/identity/import", json={"player": "tester", "words": WORDS})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    assert identity.load(str(tmp_path), "tester") is None


def test_a_raw_key_needs_the_pin_too(tmp_path):
    c = TestClient(_app(tmp_path))
    c.post("/roster", json={"player": "kiddo"})
    kid = _npub_of(tmp_path, "kiddo")
    c.post(A + "/claim", json={"npub": kid})
    c.post(A + "/pin", json={"npub": kid, "pin": PIN})
    nsec = identity.generate()[1].nsec
    r = c.post("/identity/import", json={"player": "tester", "words": nsec, "confirm_own_board": True})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    h = {"X-OCD-Admin": c.post(A + "/unlock", json={"npub": kid, "pin": PIN}).json()["token"]}
    r = c.post("/identity/import", json={"player": "tester", "words": nsec, "confirm_own_board": True}, headers=h)
    assert r.status_code == 200, r.text


def test_free_forget_and_the_words_ask_for_the_pin(board):
    c, owner, out = board
    h = _tok(c, owner)
    assert c.post("/identity/new", json={"player": "tester2"}, headers=h).status_code == 200
    _admin_pin(c.post("/identity/forget", json={"player": "tester2"}))
    assert identity.load(str(out), "tester2") is not None
    h = _tok(c, owner)                                                      # a removal asks every time
    assert c.post("/identity/forget", json={"player": "tester2"}, headers=h).status_code == 200
    # Free this name: the tap that worked on an open board approves nothing now
    _admin_pin(c.post("/identity/free", json={"player": "tester2", "approver": owner}))
    assert c.post("/identity/free", json={"player": "tester2"}, headers=h).status_code == 200
    # a board-made ID's 12 words
    c.post("/roster", json={"player": "kiddo"})
    _admin_pin(c.post("/identity/backup", json={"player": "kiddo", "approver": owner}))
    h = _tok(c, owner)                                                      # and so do the 12 words
    r = c.post("/identity/backup", json={"player": "kiddo"}, headers=h)
    assert r.status_code == 200 and r.json()["token"]
    assert c.post("/identity/backup/show", json={"token": r.json()["token"]}).status_code == 200


def test_enabling_a_pin_invalidates_outstanding_pre_pin_display_tokens(tmp_path):
    """A 12-word display token minted while the board was open cannot be redeemed once a PIN is set."""
    c = TestClient(_app(tmp_path))
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    c.post("/roster", json={"player": "kiddo"})
    r = c.post("/identity/backup", json={"player": "kiddo", "approver": owner})
    assert r.status_code == 200 and r.json()["token"]
    tok = r.json()["token"]
    assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    show = c.post("/identity/backup/show", json={"token": tok})
    assert show.status_code == 410 and show.json()["code"] == "display_gone"


def test_a_household_pass_waits_for_an_admins_pin(board):
    c, owner, _out = board
    o = c.post("/guest/open", json={"household": True}).json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"],
                                         "event": member_phone(ch, name="Bea", parent=_key("member"))})
    p = c.get("/guest/pending").json()
    assert p["approve"] == "admin_pin"
    assert p["residents"] == [{"npub": owner, "name": "tester"}]                # the admins with a PIN
    _admin_pin(c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                         "approver": owner}))
    h = _tok(c, owner)
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"]}, headers=h)
    assert r.status_code == 200, r.text
    assert c.get(A + "/state", headers=h).json()["you"]["npub"] == owner
    gid = r.json()["grant_id"]
    _admin_pin(c.post("/guest/end", json={"grant_id": gid}))
    assert c.post("/guest/end", json={"grant_id": gid}, headers=_tok(c, owner)).status_code == 200


def test_a_live_guests_pass_ends_without_a_pin(board):
    from trainer.tests.test_guest_endpoints import phone
    c, _owner, _out = board
    o = c.post("/guest/open", json={}).json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch)})
    assert r.status_code == 200, r.text
    g = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "display_name": "Visitor"})
    assert g.status_code == 200, g.text
    assert c.post("/guest/end", json={"grant_id": g.json()["grant_id"]}).status_code == 200


def test_a_name_minted_at_game_start_stays_open(board):
    c, _owner, out = board
    r = c.post("/game/new", json={"mode": "x01", "player": "aunty",
                                  "config": {"players": ["aunty", "tester"], "start": 301}})
    assert r.status_code == 200, r.text
    assert identity.load(str(out), "aunty") is not None


def test_the_hosted_page_is_told_to_change_it_at_the_board(board):
    c, owner, _out = board
    r = c.post("/identity/forget", json={"player": "tester"}, headers={"x-dt-source": "hosted",
                                                                          "X-OCD-Admin": _tok(c, owner)["X-OCD-Admin"]})
    assert r.status_code == 403 and r.json() == {"code": "at_board", "detail": "Change this at the board."}
