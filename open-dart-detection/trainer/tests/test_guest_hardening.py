"""Guest pass hardening.

M7: the visitor-signed name is held to the guest page's own limits — 24 characters (the field's
maxlength), printable characters only — when a pass ARRIVES, with a 400 that says what to fix.
Passes already confirmed on a board were read back without that check and keep working.
M10: /guest/answer-scan caps the request before decoding anything, and runs the decode in a worker
thread, never on the event loop.
"""
import asyncio
import base64
import json

import pytest

from trainer import guest as guest_mod
from trainer import identity
from trainer.guest import GuestStore
from trainer.routes import guest as guest_routes
from trainer.tests.test_guest_endpoints import RIG, _open, board, phone  # noqa: F401 — `board` is a fixture

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


# ── M7 ─────────────────────────────────────────────────────────────────────────────────────
def test_a_name_of_24_characters_arrives(board):  # noqa: F811
    c, _ = board
    o, ch = _open(c)
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name="Ä" * 24)})
    assert r.status_code == 200, r.text
    assert c.get("/guest/pending").json()["name"] == "Ä" * 24


@pytest.mark.parametrize("name, code", [
    ("x" * 25, "name_too_long"),
    ("So‮ren", "name_chars"),        # a bidi override would turn the name round on the board
    ("Sö\nren", "name_chars"),
    ("Sö​ren", "name_chars"),        # a zero-width space: two names that look the same
])
def test_a_name_past_the_limits_is_a_400_that_says_why(board, name, code):  # noqa: F811
    c, _ = board
    o, ch = _open(c)
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name=name)})
    assert r.status_code == 400
    assert r.json()["code"] == code and r.json()["detail"] == guest_routes._DONE[code]
    assert c.get("/guest/pending").json()["state"] == "waiting"      # nothing arrived


def test_the_return_path_says_the_same_in_the_visitors_words(board):  # noqa: F811
    c, _ = board
    o, ch = _open(c)
    evt = json.dumps(phone(ch, name="x" * 30))
    r = c.get("/g/%s/r/%s" % (o["nonce"], evt), follow_redirects=False)
    assert r.headers["location"].endswith("/done/name_too_long")
    assert "24 characters at most" in c.get(r.headers["location"]).text


def test_a_refused_name_counts_toward_the_three_tries(tmp_path):
    s = GuestStore(str(tmp_path), RIG)
    ch = s.open_challenge(1_790_000_000.0)
    from trainer import guest_pass as gp
    for _ in range(3):
        with pytest.raises(gp.PassError, match="name_too_long"):
            s.offer(ch.nonce, phone(ch.public(), name="x" * 40, now=1_790_000_000), 1_790_000_000.0)
    assert s.challenge(ch.nonce, 1_790_000_000.0) is None      # three refusals end the slot


def test_a_pass_confirmed_before_the_limits_still_works_after_a_restart(tmp_path, monkeypatch):
    long_name = "Jöhn von der breiten Wiesen"          # 27 characters, with an umlaut
    monkeypatch.setattr(guest_mod, "NAME_MAX", 64)
    s = GuestStore(str(tmp_path), RIG)
    ch = s.open_challenge(1_790_000_000.0)
    s.offer(ch.nonce, phone(ch.public(), name=long_name, now=1_790_000_000), 1_790_000_000.0)
    e = s.confirm(ch.nonce, None, 1_790_000_000.0)
    monkeypatch.setattr(guest_mod, "NAME_MAX", 24)
    again = GuestStore(str(tmp_path), RIG)
    again.load_all()
    a = again.active(long_name, now=1_790_000_100.0)
    assert a is not None and a.grant_id == e.grant_id


# ── M10 ────────────────────────────────────────────────────────────────────────────────────
def test_a_body_over_the_cap_is_refused_before_anything_is_decoded(board, monkeypatch):  # noqa: F811
    c, _ = board
    o, _ch = _open(c)
    monkeypatch.setattr(guest_routes, "_qr_text", lambda b64: pytest.fail("decoded an oversized photo"))
    big = "A" * (guest_routes._SCAN_BODY_MAX + 1)
    r = c.post("/guest/answer-scan", content=json.dumps({"nonce": o["nonce"], "image_b64": big}),
               headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and r.json()["code"] == "too_large"


def test_a_photo_over_the_cap_inside_a_small_body_is_refused_too(board, monkeypatch):  # noqa: F811
    c, _ = board
    o, _ch = _open(c)
    monkeypatch.setattr(guest_routes, "_qr_text", lambda b64: pytest.fail("decoded an oversized photo"))
    monkeypatch.setattr(guest_routes, "_SCAN_B64_MAX", 100)
    r = c.post("/guest/answer-scan", json={"nonce": o["nonce"], "image_b64": "A" * 101})
    assert r.status_code == 413


def test_a_lying_content_length_is_refused_without_reading_the_body():
    class _Req:
        headers = {"content-length": str(guest_routes._SCAN_BODY_MAX + 1)}

        async def stream(self):                  # pragma: no cover — must never be read
            raise AssertionError("read the body of a request already too large")
            yield b""

    assert asyncio.run(guest_routes._body_within(_Req(), guest_routes._SCAN_BODY_MAX)) is None


def test_a_body_that_runs_past_the_cap_stops_being_read():
    seen = []

    class _Req:
        headers = {}

        async def stream(self):
            for _ in range(10):
                seen.append(1)
                yield b"x" * 60

    assert asyncio.run(guest_routes._body_within(_Req(), 100)) is None
    assert len(seen) == 2


def test_the_decode_runs_off_the_event_loop(board, monkeypatch):  # noqa: F811
    c, _ = board
    o, _ch = _open(c)
    where = {}

    def fake_qr(b64):
        try:
            asyncio.get_running_loop()
            where["loop"] = True
        except RuntimeError:
            where["loop"] = False
        return None

    monkeypatch.setattr(guest_routes, "_qr_text", fake_qr)
    r = c.post("/guest/answer-scan", json={"nonce": o["nonce"], "image_b64": base64.b64encode(b"x").decode()})
    assert r.status_code == 422 and r.json()["code"] == "no_code"
    assert where == {"loop": False}


def test_a_body_that_is_not_a_json_object_is_a_400(board):  # noqa: F811
    c, _ = board
    r = c.post("/guest/answer-scan", content=b"[1, 2]", headers={"Content-Type": "application/json"})
    assert r.status_code == 400
