"""Copy admins and settings to another board.

Two boards in one test: the target's fetch is pointed at the source's test client."""
import base64
import json

import pytest
from fastapi.testclient import TestClient

from trainer import admins as adm
from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN, PIN2 = "2580", "13579"
LAN = "192.168.1.20:8788"
CODE12 = "ABCD2345EFGH"
WRONG12 = "ZZZZ22222222"


def _app(out, rig):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id=rig)


def _tok(c, npub, pin):
    return {"X-OCD-Admin": c.post(A + "/unlock", json={"npub": npub, "pin": pin}).json()["token"]}


def _begin(src):
    r = src.post(A + "/copy/begin", json={})
    assert r.status_code == 200, r.text
    return r.json()


def _lookup(src, code):
    began = _begin(src)
    salt = base64.b64decode(began["salt"])
    return adm.copy_lookup_id(code, salt), {"v": adm.COPY_PROTOCOL, "salt": began["salt"]}


@pytest.fixture
def boards(tmp_path, monkeypatch):
    """The club's first board (player "tester" owns it, "tester2" is an admin, both with PINs, a group, Lock on
    Play on) and a fresh second board whose fetches reach the first."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    src = TestClient(_app(tmp_path / "a", "club-1"))
    src.post("/identity/new", json={"player": "tester"})
    owner = _npub_of(tmp_path / "a", "tester")
    src.post(A + "/pin", json={"npub": owner, "pin": PIN})
    h = _tok(src, owner, PIN)
    r = src.post("/identity/new", json={"player": "tester2"}, headers=h)
    assert r.status_code == 200, r.text
    second = _npub_of(tmp_path / "a", "tester2")
    src.post(A + "/admins/add", json={"npub": second}, headers=h)
    src.post(A + "/pin", json={"npub": second, "pin": PIN2}, headers=h)
    src.post(A + "/lock_on_play", json={"on": True}, headers=h)
    assert src.post("/settings/groups", json={"passphrase": "club night", "name": "Club"}, headers=h).status_code == 200
    dst = TestClient(_app(tmp_path / "b", "club-2"))
    seen = []

    def fetch(url, body=None):
        seen.append(url)
        path = url.split("://", 1)[1].split("/", 1)[1]
        payload = json.loads(body) if body else {}
        r = src.post("/" + path, json=payload)
        return r.status_code, r.content
    dst.app.state.ctx.admin_copy_fetch = fetch
    return src, dst, owner, second, h, seen


def _code(src, h):
    r = src.post(A + "/copy", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_source_makes_a_one_time_code_with_a_qr(boards):
    src, _dst, _owner, _second, h, _seen = boards
    c = _code(src, h)
    assert len(c["code"]) == 12 and set(c["code"]) <= set(adm.COPY_ALPHABET)
    assert c["expires_s"] == 600
    assert c["url"].endswith("/api/admin/v1/copy/" + c["code"]) and c["qr_png"]
    page = src.get(A + "/copy/" + c["code"])
    assert page.status_code == 200
    assert c["code"] in page.text
    assert "salt" not in page.text and "hash" not in page.text
    r = src.post(A + "/copy")
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"


def test_each_copy_gets_its_own_salt(boards):
    src, _dst, _owner, _second, h, _seen = boards
    first = _code(src, h)
    salt1 = _begin(src)["salt"]
    second = _code(src, h)
    salt2 = _begin(src)["salt"]
    assert salt1 and salt2 and salt1 != salt2
    assert adm.copy_lookup_id(first["code"], base64.b64decode(salt1)) != adm.copy_lookup_id(
        first["code"], base64.b64decode(salt2))
    assert second["code"] != first["code"] or salt1 != salt2


def test_copy_shows_what_will_change_then_applies_it(boards):
    src, dst, owner, second, h, seen = boards
    c = _code(src, h)
    r = dst.post(A + "/copy/from", json={"address": LAN, "code": c["code"]})
    assert r.status_code == 200, r.text
    p = r.json()
    assert seen[0] == "http://%s/api/admin/v1/copy/begin" % LAN
    lookup = seen[1].rsplit("/", 1)[1]
    assert len(lookup) == 32 and c["code"] not in seen[1]
    assert p["words"] == "Owner: tester · Admins: tester, tester2 · Lock on Play: on · Groups: Club · Model: stable"
    assert "salt" not in r.text and "hash" not in json.dumps(p["preview"])
    # nothing changed yet
    assert dst.get(A + "/state").json()["owner"] is None
    r = dst.post(A + "/copy/apply", json={"preview_id": p["preview_id"]})
    assert r.status_code == 200, r.text
    s = dst.get(A + "/state").json()
    assert s["owner"]["npub"] == owner and s["owner"]["how"] == "copied"
    assert [(a["name"], a["has_pin"]) for a in s["admins"]] == [("tester", True), ("tester2", True)]
    assert s["lock_on_play"] is True and s["copied_from"]["board"] == "club-1"
    # the same PIN works on the second board
    assert dst.post(A + "/unlock", json={"npub": second, "pin": PIN2}).status_code == 200
    assert [g["name"] for g in dst.get("/settings/groups").json()["groups"]] == ["Club"]
    assert dst.get("/settings/groups").json()["groups"][0]["hash"] == src.get("/settings/groups").json()["groups"][0]["hash"]


def test_what_is_not_copied(boards, tmp_path):
    src, dst, _owner, _second, h, _seen = boards
    c = _code(src, h)
    lookup, body = _lookup(src, c["code"])
    # GET is refused (prevents cross-origin <img> / no-cors GET DoS of the retry budget).
    assert src.get(A + "/copy/" + lookup).status_code == 405
    # Raw code is rejected on the wire; only the scrypt lookup token works.
    assert src.post(A + "/copy/" + c["code"], json=body).status_code == 404
    c = _code(src, h)
    lookup, body = _lookup(src, c["code"])
    wire = src.post(A + "/copy/" + lookup, json=body)
    assert wire.status_code == 200
    env = wire.json()
    assert env["v"] == 3 and env["enc"] == "scrypt-aes256gcm"
    assert env["salt"] == body["salt"]
    # Passive Wi-Fi sniffer sees only ciphertext, never PIN verifiers, admin npubs, or group names.
    for secret in ("tester", "npub1", "Club", "lock_on_play", '"hash"'):
        assert secret not in wire.text, secret
    assert adm.open_copy(wire.content, WRONG12) is None
    raw = adm.open_copy(wire.content, c["code"])
    assert raw is not None
    text = json.dumps(raw)
    for absent in ("nsec", "words", "pair_token", "backup", "calibration", "players", "token"):
        assert absent not in text, absent
    assert identity.load(str(tmp_path / "b"), "tester") is None


def test_copy_carries_the_photo_switch(boards):
    src, dst, _owner, _second, h, _seen = boards
    off = src.post("/settings/photos", json={"send_dart_photos": False}, headers=h)
    assert off.status_code == 200, off.text
    c = _code(src, h)
    r = dst.post(A + "/copy/from", json={"address": LAN, "code": c["code"]})
    assert r.status_code == 200, r.text
    applied = dst.post(A + "/copy/apply", json={"preview_id": r.json()["preview_id"]})
    assert applied.status_code == 200, applied.text
    assert dst.get("/settings/photos").json()["send_dart_photos"] is False
    assert "Dart photos: off" in r.json()["words"]


def test_copy_never_turns_sending_back_on(boards):
    src, dst, _owner, _second, h, _seen = boards
    off = dst.post("/settings/photos", json={"send_dart_photos": False})
    assert off.status_code == 200, off.text
    c = _code(src, h)
    r = dst.post(A + "/copy/from", json={"address": LAN, "code": c["code"]})
    assert r.status_code == 200, r.text
    assert "Dart photos" not in r.json()["words"]
    applied = dst.post(A + "/copy/apply", json={"preview_id": r.json()["preview_id"]})
    assert applied.status_code == 200, applied.text
    assert dst.get("/settings/photos").json()["send_dart_photos"] is False


def test_a_code_is_used_once_and_expires(boards, monkeypatch):
    src, dst, _owner, _second, h, _seen = boards
    c = _code(src, h)
    lookup, body = _lookup(src, c["code"])
    assert src.post(A + "/copy/" + lookup, json=body).status_code == 200
    assert src.post(A + "/copy/" + lookup, json=body).status_code == 404
    c2 = _code(src, h)
    lookup2, body2 = _lookup(src, c2["code"])
    clock = src.app.state.ctx.admins.clock
    monkeypatch.setattr(src.app.state.ctx.admins, "clock", lambda: clock() + 601)
    assert src.post(A + "/copy/" + lookup2, json=body2).status_code == 404
    r = dst.post(A + "/copy/from", json={"address": LAN, "code": c2["code"]})
    assert r.status_code == 404 and r.json()["code"] == "copy_gone"


def test_five_wrong_codes_a_minute_then_429(boards):
    src, _dst, _owner, _second, h, _seen = boards
    c = _code(src, h)
    lookup, body = _lookup(src, c["code"])
    wrong = {"v": 3, "salt": body["salt"]}
    # Cross-origin POSTs are rejected by JsonBodyGuard BEFORE counting toward the 5-wrong budget.
    for _ in range(10):
        r = src.post(A + "/copy/" + ("0" * 32), json=wrong,
                     headers={"Host": "192.168.1.20:8788", "Origin": "https://evil.example"})
        assert r.status_code == 403
    for _ in range(5):
        assert src.post(A + "/copy/" + ("0" * 32), json=wrong).status_code == 404
    assert src.post(A + "/copy/" + ("0" * 32), json=wrong).status_code == 429
    assert src.post(A + "/copy/" + lookup, json=body).status_code == 429


def test_an_old_copy_code_asks_to_update_both_boards(boards):
    src, dst, _owner, _second, h, _seen = boards
    _code(src, h)
    r = dst.post(A + "/copy/from", json={"address": LAN, "code": "ABCDEFGH"})
    assert r.status_code == 409 and r.json()["code"] == "update_both_boards"
    assert r.json()["detail"] == "Update both boards."
    old = src.post(A + "/copy/" + ("0" * 32), json={})
    assert old.status_code == 409 and old.json()["code"] == "update_both_boards"


def test_a_board_on_the_old_copy_protocol_is_refused(boards):
    _src, dst, *_ = boards

    def old_board(url, body=None):
        if url.endswith("/copy/begin"):
            return 404, b'{"detail":"Not Found"}'
        return 200, b"{}"

    dst.app.state.ctx.admin_copy_fetch = old_board
    r = dst.post(A + "/copy/from", json={"address": LAN, "code": CODE12})
    assert r.status_code == 409 and r.json()["detail"] == "Update both boards."


def test_compromised_peer_copy_cannot_brick_pin_auth_or_500(boards):
    _src, dst, owner, _second, _h, _seen = boards
    salt = base64.b64encode(b"0" * 16).decode()
    hsh = base64.b64encode(b"1" * 32).decode()
    xfer = b"2" * 16
    xfer_b64 = base64.b64encode(xfer).decode()
    # Non-power-of-two n and OpenSSL-maxmem-exceeding (n=16384, r=16) must both be rejected.
    assert adm.clean_verifier({"alg": "scrypt", "n": 1025, "r": 8, "p": 1, "salt": salt, "hash": hsh}) is None
    assert adm.clean_verifier({"alg": "scrypt", "n": 16384, "r": 16, "p": 1, "salt": salt, "hash": hsh}) is None
    # Non-integer set_ts must not raise ValueError.
    good = adm.clean_verifier({"alg": "scrypt", "n": 16384, "r": 8, "p": 1, "salt": salt, "hash": hsh,
                               "set_ts": "not-an-int"})
    assert good is not None and good["set_ts"] == 0

    def peer(blob):
        def fetch(url, body=None):
            if url.endswith("/copy/begin"):
                return 200, json.dumps({"v": 3, "salt": xfer_b64}).encode()
            return 200, blob
        return fetch

    for bad_pin in (
        {"alg": "scrypt", "n": 1025, "r": 8, "p": 1, "salt": salt, "hash": hsh},
        {"alg": "scrypt", "n": 16384, "r": 16, "p": 1, "salt": salt, "hash": hsh},
    ):
        bad_payload = {
            "v": 1, "board": "evil-peer",
            "admins": {"owner": {"npub": owner}, "lock_on_play": False,
                       "admins": [{"npub": owner, "name": "tester", "since": "not-an-int", "pin": bad_pin}]},
            "groups": [], "model": None,
        }
        blob = adm.seal_copy(bad_payload, CODE12, xfer)
        dst.app.state.ctx.admin_copy_fetch = peer(blob)
        r = dst.post(A + "/copy/from", json={"address": LAN, "code": CODE12})
        assert r.status_code == 502 and r.json()["code"] == "unreachable"

    # Valid pin + non-integer since string -> succeeds cleanly (no HTTP 500)
    ok_payload = {
        "v": 1, "board": "peer",
        "admins": {"owner": {"npub": owner}, "lock_on_play": False,
                   "admins": [{"npub": owner, "name": "tester", "since": "bad-int", "pin": good}]},
        "groups": [], "model": None,
    }
    blob = adm.seal_copy(ok_payload, CODE12, xfer)
    dst.app.state.ctx.admin_copy_fetch = peer(blob)
    r = dst.post(A + "/copy/from", json={"address": LAN, "code": CODE12})
    assert r.status_code == 200


def test_a_protected_target_asks_for_its_own_admins_pin(boards, tmp_path):
    src, dst, _owner, _second, h, _seen = boards
    dst.post("/identity/new", json={"player": "local"})
    me = _npub_of(tmp_path / "b", "local")
    dst.post(A + "/pin", json={"npub": me, "pin": "4711"})
    c = _code(src, h)
    p = dst.post(A + "/copy/from", json={"address": LAN, "code": c["code"]},
                 headers=_tok(dst, me, "4711")).json()
    r = dst.post(A + "/copy/apply", json={"preview_id": p["preview_id"]})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    r = dst.post(A + "/copy/apply", json={"preview_id": p["preview_id"]}, headers=_tok(dst, me, "4711"))
    assert r.status_code == 200
    assert dst.get(A + "/state").json()["owner"]["how"] == "copied"


def test_a_bad_address_or_code_is_refused_plainly(boards):
    _src, dst, *_ = boards
    for body in ({"address": "", "code": CODE12}, {"address": "10.0.0.5:8788/x", "code": CODE12},
                 {"address": "10.0.0.5:8788", "code": "abc"}):
        r = dst.post(A + "/copy/from", json=body)
        assert r.status_code == 422, body


def test_copy_from_refuses_a_unicode_digit_in_the_address(boards):
    """A superscript digit is not an ASCII port or octet, so the address is refused as 4xx."""
    _src, dst, *_ = boards
    r = dst.post(A + "/copy/from", json={"address": "10.0.0.²:8788", "code": CODE12})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "bad_address"


def test_a_new_copy_code_ends_the_one_before_it():
    now = [100.0]
    codes = adm.CopyCodes(lambda: now[0])
    first = codes.make()
    second = codes.make()
    assert len(codes._codes) == 1
    salt = codes.live_salt()
    assert salt is not None
    assert codes.take(adm.copy_lookup_id(first, salt), salt=salt)[0] == "gone"
    assert codes.take(adm.copy_lookup_id(second, salt), salt=salt)[0] == "ok"


def test_the_first_of_two_copy_codes_is_gone_on_the_other_board(boards):
    src, dst, _owner, _second, h, _seen = boards
    first = _code(src, h)
    second = _code(src, h)
    r = dst.post(A + "/copy/from", json={"address": LAN, "code": first["code"]})
    assert r.status_code == 404 and r.json()["code"] == "copy_gone"
    r = dst.post(A + "/copy/from", json={"address": LAN, "code": second["code"]})
    assert r.status_code == 200, r.text


def test_the_copy_address_falls_back_from_an_ipv6_host(boards, monkeypatch):
    src, _dst, _owner, _second, h, _seen = boards
    monkeypatch.setattr("trainer.routes.guest.lan_ipv4", lambda: "192.168.1.20")
    r = src.post(A + "/copy", headers={**h, "Host": "[fd00::1]:8788"})
    assert r.status_code == 200, r.text
    assert r.json()["address"] == "192.168.1.20:8788"
    assert r.json()["url"].startswith("http://192.168.1.20:8788/")
    assert r.json()["qr_png"]


def test_the_copy_address_falls_back_from_a_board_name(boards, monkeypatch):
    src, _dst, _owner, _second, h, _seen = boards
    monkeypatch.setattr("trainer.routes.guest.lan_ipv4", lambda: "192.168.1.20")
    r = src.post(A + "/copy", headers={**h, "Host": "board.local:8788"})
    assert r.status_code == 200, r.text
    assert r.json()["address"] == "192.168.1.20:8788"
    assert r.json()["url"].startswith("http://192.168.1.20:8788/")


def test_the_copy_address_keeps_a_private_ipv4_host(boards):
    src, _dst, _owner, _second, h, _seen = boards
    r = src.post(A + "/copy", headers={**h, "Host": "192.168.1.20:8788"})
    assert r.status_code == 200, r.text
    assert r.json()["address"] == "192.168.1.20:8788"
    assert r.json()["url"].startswith("http://192.168.1.20:8788/")


def test_the_copy_address_keeps_the_host_when_the_board_has_no_lan_ipv4(boards, monkeypatch):
    src, _dst, _owner, _second, h, _seen = boards
    monkeypatch.setattr("trainer.routes.guest.lan_ipv4", lambda: None)
    r = src.post(A + "/copy", headers={**h, "Host": "board.local:8788"})
    assert r.status_code == 200, r.text
    assert r.json()["address"] == "board.local:8788"


def test_the_copy_address_from_one_board_is_accepted_by_the_other(boards, monkeypatch):
    src, dst, _owner, _second, h, _seen = boards
    monkeypatch.setattr("trainer.routes.guest.lan_ipv4", lambda: "192.168.1.20")
    made = src.post(A + "/copy", headers={**h, "Host": "[fd00::1]:8788"}).json()
    r = dst.post(A + "/copy/from", json={"address": made["address"], "code": made["code"]})
    assert r.status_code != 422 or r.json().get("code") != "bad_address"
    assert r.status_code == 200, r.text


def test_a_copy_with_a_repeated_admin_npub_is_refused(boards, tmp_path):
    _src, dst, owner, _second, _h, _seen = boards
    before_path = tmp_path / "b" / "admins.json"
    before = before_path.read_text() if before_path.exists() else None
    xfer = b"2" * 16
    xfer_b64 = base64.b64encode(xfer).decode()
    payload = {
        "v": 1, "board": "peer",
        "admins": {"owner": {"npub": owner}, "lock_on_play": False,
                   "admins": [{"npub": owner, "name": "tester", "since": 1, "pin": None},
                              {"npub": owner, "name": "again", "since": 2, "pin": None}]},
        "groups": [], "model": None,
    }
    blob = adm.seal_copy(payload, CODE12, xfer)

    def fetch(url, body=None):
        if url.endswith("/copy/begin"):
            return 200, json.dumps({"v": 3, "salt": xfer_b64}).encode()
        return 200, blob

    dst.app.state.ctx.admin_copy_fetch = fetch
    r = dst.post(A + "/copy/from", json={"address": LAN, "code": CODE12})
    assert r.status_code == 502 and r.json()["code"] == "unreachable"
    after = before_path.read_text() if before_path.exists() else None
    assert after == before


def test_the_model_channel_is_skipped_where_dt_model_pin_locks_it(boards, monkeypatch):
    src, dst, _owner, _second, h, _seen = boards
    monkeypatch.setenv("DT_MODEL_PIN", "1")
    c = _code(src, h)
    p = dst.post(A + "/copy/from", json={"address": LAN, "code": c["code"]}).json()
    assert "Model: locked on this board" in p["words"]
    assert dst.post(A + "/copy/apply", json={"preview_id": p["preview_id"]}).status_code == 200
