"""A phone asks what became of its pass: `GET /api/guest/v1/pass/<grant_id>`.

The app listed a household pass as soon as the board said
it ARRIVED, even when the resident then tapped "Not them". The app now asks the board, read-only:
`{"state": "waiting" | "live" | "ended" | "unknown"}` — waiting = arrived, not yet confirmed by the
host or a resident. Nothing else: no npub, no name, no time. LAN only, like every /api/guest route.
"""
import pytest

from trainer import identity
from trainer.tests.test_guest_endpoints import _open, board, phone  # noqa: F401  (fixture)
from trainer.tests.test_household import _resident, member_phone

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _state(c, grant_id):
    r = c.get("/api/guest/v1/pass/%s" % grant_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"state"}, body                 # nothing else leaves the board
    return body["state"]


def test_a_guest_pass_goes_waiting_live_ended(board):  # noqa: F811
    c, _ = board
    o, ch = _open(c)
    assert _state(c, ch["grant_id"]) == "unknown"        # nothing arrived for it yet
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch)})
    assert _state(c, ch["grant_id"]) == "waiting"
    c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"]})
    assert _state(c, ch["grant_id"]) == "live"
    c.post("/guest/end", json={"grant_id": ch["grant_id"]})
    assert _state(c, ch["grant_id"]) == "ended"


def test_not_them_leaves_the_pass_unknown(board):  # noqa: F811
    c, _ = board
    o, ch = _open(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch)})
    c.post("/guest/cancel", json={"nonce": o["nonce"], "host_key": o["host_key"]})
    assert _state(c, ch["grant_id"]) == "unknown"


def test_a_household_pass_is_waiting_until_a_resident_taps(board):  # noqa: F811
    c, _ = board
    _resident(c)
    o = c.post("/guest/open", json={"household": True}).json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": member_phone(ch)})
    assert _state(c, ch["grant_id"]) == "waiting"
    resident = c.get("/guest/pending").json()["residents"][0]["npub"]
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"], "approver": resident})
    assert r.status_code == 200, r.text
    assert _state(c, ch["grant_id"]) == "live"


def test_an_expired_guest_pass_is_ended(board, monkeypatch):  # noqa: F811
    c, _ = board
    o, ch = _open(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, hours=1)})
    c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"]})
    import time
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 2 * 3600)
    assert _state(c, ch["grant_id"]) == "ended"


@pytest.mark.parametrize("gid", ["0" * 32, "not-hex", "x" * 200])
def test_anything_else_is_unknown(board, gid):  # noqa: F811
    c, _ = board
    assert _state(c, gid) == "unknown"
