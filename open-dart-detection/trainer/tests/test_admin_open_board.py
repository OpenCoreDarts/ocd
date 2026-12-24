"""Nothing locks on update day: on a board where no admin has a PIN,
every route the PIN gates answers exactly as it did before admins existed.

The expected answers are kept here as literals: this file is a pin, green before and after the
change. It runs over the boards an update meets: one where nobody lives yet, one where someone does
(the resident's tap still approves), and, once admins exist, one with an owner and admins but no
PIN."""
import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_guest_roster import _Sub
from trainer.tests.test_household import WORDS, _key, member_phone
from trainer.tests.test_identity import other_words
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

WORDS2 = other_words()


def _app(tmp_path):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                      telemetry_start=False, rig_id="seat-n1")


def _row(r):
    try:
        body = r.json()
    except ValueError:
        body = {}
    code = body.get("code") if isinstance(body, dict) else None
    return (r.status_code, code)


def _walk(c, tmp_path, *, before=None):
    """One board's life through every gated route; (status, code) per step."""
    out = []
    if before is not None:
        before(c)
    out.append(("groups_join", _row(c.post("/settings/groups", json={"passphrase": "club night", "name": "Club"}))))
    h = c.get("/settings/groups").json()["groups"][0]["hash"]
    out.append(("groups_remove", _row(c.post("/settings/groups/remove", json={"hash": h}))))
    out.append(("models_select", _row(c.post("/models/select", json={"mode": "stable"}))))
    bdir = tmp_path / "bk"
    bdir.mkdir()
    out.append(("backup_save", _row(c.post("/backup", json={"dir": str(bdir), "daily": False}))))
    # the first Player ID: straight on where nobody lives, parked where someone does
    r = c.post("/identity/new", json={"player": "tester"})
    out.append(("new_first", _row(r)))
    residents = c.get("/guest/list")  # noqa: F841 — keeps the board warm, as a screen would
    if r.status_code == 409:
        b = r.json()
        r = c.post("/identity/approve", json={"pending_id": b["pending_id"],
                                              "approver": b["residents"][0]["npub"]})
        out.append(("approve_first", _row(r)))
    ident = identity.load(str(tmp_path), "tester")
    assert ident is not None
    me = ident.npub
    r = c.post("/identity/new", json={"player": "tester2"})
    out.append(("new_second", _row(r)))
    out.append(("approve_bad_tap", _row(c.post("/identity/approve", json={
        "pending_id": r.json().get("pending_id", "x"), "approver": "npub1nobody"}))))
    out.append(("approve_second", _row(c.post("/identity/approve", json={
        "pending_id": r.json().get("pending_id", "x"), "approver": me}))))
    r = c.post("/identity/import", json={"player": "tester3", "words": WORDS})
    out.append(("import", _row(r)))
    r = c.post("/identity/scan-text", json={"player": "tester4", "text": WORDS2})
    out.append(("scan_text", _row(r)))
    # a board-made ID and its 12 words
    c.post("/roster", json={"player": "kiddo"})
    out.append(("backup_words_no_tap", _row(c.post("/identity/backup", json={"player": "kiddo"}))))
    r = c.post("/identity/backup", json={"player": "kiddo", "approver": me})
    out.append(("backup_words_tap", _row(r)))
    out.append(("backup_words_show", _row(c.post("/identity/backup/show", json={"token": r.json().get("token", "")}))))
    out.append(("forget", _row(c.post("/identity/forget", json={"player": "tester2"}))))
    out.append(("free_no_tap", _row(c.post("/identity/free", json={"player": "tester2"}))))
    out.append(("free_tap", _row(c.post("/identity/free", json={"player": "tester2", "approver": me}))))
    # someone who lives here, with the resident's tap
    o = c.post("/guest/open", json={"household": True}).json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"],
                                         "event": member_phone(ch, name="Bea", parent=_key("member"))})
    out.append(("household_bad_tap", _row(c.post("/guest/household/approve", json={
        "nonce": o["nonce"], "host_key": o["host_key"], "approver": "npub1nobody"}))))
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"], "approver": me})
    out.append(("household_tap", _row(r)))
    out.append(("household_end", _row(c.post("/guest/end", json={
        "grant_id": r.json().get("grant_id", ""), "nonce": o["nonce"], "host_key": o["host_key"]}))))
    out.append(("export_keys", _row(c.post("/backup/export", json={"keys": True}))))
    out.append(("import_unknown", _row(c.post("/backup/import", json={"name": "trainer-backup-20000101-000000.tar"}))))
    return out


# Recorded at fecbcede (before the empty-board rows). Do not edit to make a change pass: a changed row is a
# board that locks on update day.
EXPECTED_EMPTY = [
    ("groups_join", (200, None)), ("groups_remove", (200, None)),
    ("models_select", (200, None)), ("backup_save", (200, None)),
    ("new_first", (200, None)),
    ("new_second", (409, "resident_approval")), ("approve_bad_tap", (403, "not_a_resident")),
    ("approve_second", (200, None)),
    ("import", (409, "resident_approval")), ("scan_text", (409, "resident_approval")),
    ("backup_words_no_tap", (403, "not_a_resident")), ("backup_words_tap", (200, None)),
    ("backup_words_show", (200, None)),
    ("forget", (200, None)),
    ("free_no_tap", (403, "not_a_resident")), ("free_tap", (200, None)),
    ("household_bad_tap", (403, "not_a_resident")), ("household_tap", (200, None)),
    ("household_end", (200, None)),
    ("export_keys", (200, None)), ("import_unknown", (400, None)),
]


def test_an_empty_board_answers_every_gated_route_as_before(tmp_path):
    c = TestClient(_app(tmp_path))
    assert _walk(c, tmp_path) == EXPECTED_EMPTY


def test_a_board_where_someone_lives_answers_as_before(tmp_path):
    """A board that updates with a resident: the first new ID waits for that resident's tap."""
    def before(c):
        r = c.post("/identity/new", json={"player": "older"})
        assert r.status_code == 200, r.text
    c = TestClient(_app(tmp_path))
    rows = dict(_walk(c, tmp_path, before=before))
    want = dict(EXPECTED_EMPTY)
    want["new_first"] = (409, "resident_approval")
    want["approve_first"] = (200, None)
    assert rows == want


def test_the_hosted_page_keeps_groups_and_the_model_on_an_open_board(tmp_path):
    """/settings/groups and /models/select reach the hosted page (the bridge allows them): on an open
    board they answer it as before."""
    c = TestClient(_app(tmp_path))
    hosted = {"x-dt-source": "hosted"}
    assert c.post("/settings/groups", json={"passphrase": "club night"}, headers=hosted).status_code == 200
    assert c.post("/models/select", json={"mode": "stable"}, headers=hosted).status_code == 200


def test_the_hosted_page_is_refused_on_an_open_board(tmp_path):
    """Every other gated route refuses a hosted request, even when the board has no PIN.
    The board screen and a LAN phone send no hosted marker and still get through."""
    c = TestClient(_app(tmp_path))
    hosted = {"x-dt-source": "hosted"}
    gated = (
        ("/backup/export", {"keys": True}),
        ("/calibrate", {}),
        ("/identity/archive/export", {"player": "tester", "passphrase": "long-enough-phrase"}),
        ("/feedback/mic/start", {}),
        ("/settings/groups/remove", {"hash": "0" * 64}),
    )
    for path, body in gated:
        r = c.post(path, json=body, headers=hosted)
        assert r.status_code == 403 and r.json()["code"] == "at_board", (path, r.text)
    for path, body in gated[:4]:
        r = c.post(path, json=body)
        assert r.status_code != 403 or r.json().get("code") != "at_board", (path, r.text)


def test_a_board_with_an_owner_and_an_admin_but_no_pin_answers_as_before(tmp_path):
    """Admins exist, nobody has a PIN: still open, residents' taps included."""
    def before(c):
        r = c.post("/identity/new", json={"player": "older"})
        assert r.status_code == 200, r.text
        c.post("/roster", json={"player": "helper"})
        helper = identity.load(str(tmp_path), "helper")
        assert helper is not None
        assert c.post("/api/admin/v1/admins/add", json={"npub": helper.npub}).status_code == 200
        assert len(c.get("/api/admin/v1/state").json()["admins"]) == 2
    c = TestClient(_app(tmp_path))
    rows = dict(_walk(c, tmp_path, before=before))
    want = dict(EXPECTED_EMPTY)
    want["new_first"] = (409, "resident_approval")
    want["approve_first"] = (200, None)
    assert rows == want
