"""Guest slots on the board: the board opens a challenge, a visitor's phone
signs a pass for it, the host confirms — nothing is filled before that — and the pass is held on
disk until it ends. The guest key is made here and never leaves the board."""
import base64
import hashlib
import io
import json
import os
import stat

import pytest
from fastapi.testclient import TestClient

from trainer import guest_pass as gp
from trainer import identity
from trainer.guest import GuestStore
from trainer.server import create_app
from trainer.tests.test_identity_endpoints import _CentralStub, _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"


def _parent(seed="visitor"):
    return identity.Identity(hashlib.sha256(seed.encode()).digest())


def phone(challenge: dict, name="Jöhn", hours=3, parent=None, rig=None, now=None):
    """What the visitor's phone does: sign the pass for the board's challenge."""
    import time
    parent = parent or _parent()
    now = int(now if now is not None else time.time())
    evt = {"kind": gp.KIND_PASS, "created_at": now - 5, "content": "",
           "tags": gp.build_tags(challenge["grant_id"], challenge["guest_pk"], rig or challenge["rig_id"],
                                 now + hours * 3600, name, challenge["nonce"])}
    return identity.sign_event(parent, evt)


@pytest.fixture
def board(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_CentralStub(),
                     telemetry_start=False, rig_id=RIG)
    return TestClient(app), tmp_path


def _open(c):
    r = c.post("/guest/open")
    assert r.status_code == 200, r.text
    o = r.json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    return o, ch


def test_open_gives_digits_and_a_lan_url_and_no_secret(board):
    from trainer.ocd_verify import check_digits_v2
    c, _ = board
    o, ch = _open(c)
    v1 = gp.check_digits(ch["guest_pk"], ch["nonce"], ch["rig_id"], ch["grant_id"])
    v2 = check_digits_v2(ch["guest_pk"], ch["nonce"], ch["rig_id"], ch["grant_id"], ch["rig_pk"])
    assert o["digits"] == v2 and o["digits_v1"] == v1 and o["digits_v2"] == v2
    assert ch["digits"] == v2 and ch["digits_v1"] == v1
    assert o["routes"]["lan_url"].endswith("/g/%s" % o["nonce"]) and o["routes"]["internet_url"] is None
    assert ch["rig_id"] == RIG and ch["expires_s"] <= 120 and len(ch["rig_pk"]) == 64
    for body in (json.dumps(o), json.dumps(ch)):
        assert "guest_sk" not in body and "nsec" not in body


def test_a_valid_answer_arrives_but_fills_nothing(board):
    c, _ = board
    o, ch = _open(c)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch)}).json() == {"ok": True}
    p = c.get("/guest/pending").json()
    assert p["state"] == "arrived" and p["name"] == "Jöhn" and p["npub_short"].startswith("npub1")
    assert c.get("/guest/list").json()["guests"] == []


def test_confirm_makes_a_guest(board):
    c, out = board
    o, ch = _open(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch)})
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"]})
    assert r.status_code == 200, r.text
    (g,) = c.get("/guest/list").json()["guests"]
    assert g["display"] == "Jöhn" and g["npub"] == _parent().npub and "guest_sk" not in g
    path = out / "guests" / ("%s.json" % ch["grant_id"])
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert GuestStore(str(out), RIG).active("jöhn") is not None


def test_a_second_answer_does_not_replace_the_first(board):
    c, _ = board
    o, ch = _open(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name="First")})
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name="Second", parent=_parent("b"))})
    assert r.status_code == 422 and r.json()["code"] == "already_answered"
    assert c.get("/guest/pending").json()["name"] == "First"


def test_three_refused_answers_kill_the_challenge(board):
    c, _ = board
    o, ch = _open(c)
    for _ in range(3):
        r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, rig="seat-n2")})
        assert r.status_code == 422
    assert c.get("/api/guest/v1/challenge/%s" % o["nonce"]).status_code == 404
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch)}).status_code == 422


def test_a_challenge_dies_after_120_s(tmp_path):
    s = GuestStore(str(tmp_path), RIG)
    ch = s.open_challenge(1000.0)
    assert s.challenge(ch.nonce, 1119.0) is not None
    assert s.challenge(ch.nonce, 1121.0) is None
    with pytest.raises(gp.PassError) as e:
        s.offer(ch.nonce, phone(ch.public(), now=1121), 1121.0)
    assert e.value.code == "unknown_challenge"


def test_a_pass_for_another_board_is_refused(board):
    c, _ = board
    o, ch = _open(c)
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, rig="seat-n2")})
    assert r.status_code == 422 and r.json() == {"detail": "wrong_venue", "code": "wrong_venue"}


def test_the_guest_survives_a_restart(tmp_path):
    s = GuestStore(str(tmp_path), RIG)
    ch = s.open_challenge(1_790_000_000.0)
    s.offer(ch.nonce, phone(ch.public(), now=1_790_000_000), 1_790_000_000.0)
    e = s.confirm(ch.nonce, None, 1_790_000_000.0)
    again = GuestStore(str(tmp_path), RIG)
    again.load_all()
    a = again.active("Jöhn", now=1_790_000_100.0)
    assert a is not None and a.exp == e.exp


def test_ending_removes_the_key_and_keeps_the_record(board):
    c, out = board
    o, ch = _open(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch)})
    c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"]})
    assert c.post("/guest/end", json={"grant_id": ch["grant_id"]}).status_code == 200
    rec = json.loads((out / "guests" / ("%s.json" % ch["grant_id"])).read_text())
    assert rec.get("guest_sk") is None and rec["ended_ts"] is not None and rec["event"]["id"]
    assert c.get("/guest/list").json()["guests"][0]["locked"] is True


def test_answer_scan_reads_the_reply_code(board):
    import cv2
    import numpy as np
    segno = pytest.importorskip("segno")
    c, _ = board
    o, ch = _open(c)
    evt = phone(ch)
    reply = json.dumps({"pubkey": evt["pubkey"], "created_at": evt["created_at"],
                        "exp": int(evt["tags"][3][1]), "name": "Jöhn", "sig": evt["sig"]}, separators=(",", ":"))
    buf = io.BytesIO()
    segno.make(reply).save(buf, kind="png", scale=6, border=4)
    png = cv2.imdecode(np.frombuffer(buf.getvalue(), np.uint8), cv2.IMREAD_COLOR)
    assert png is not None
    ok, jpg = cv2.imencode(".jpg", png)
    r = c.post("/guest/answer-scan", json={"nonce": o["nonce"], "image_b64": base64.b64encode(jpg.tobytes()).decode()})
    assert r.status_code == 200, r.text
    assert c.get("/guest/pending").json()["state"] == "arrived"


def test_nothing_secret_in_the_decision_log(board):
    c, out = board
    o, ch = _open(c)
    evt = phone(ch)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": evt})
    c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"]})
    sk = json.loads((out / "guests" / ("%s.json" % ch["grant_id"])).read_text())["guest_sk"]
    logs = "".join(p.read_text() for p in out.rglob("*.jsonl"))
    assert "guest_confirmed" in logs or "guest_open" in logs
    assert sk not in logs and evt["sig"] not in logs


def test_a_two_letter_signed_name_needs_a_board_name(board):
    c, _ = board
    o, ch = _open(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name="Al")})
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"]})
    assert r.status_code == 422 and r.json()["code"] == "bad_name"
    assert c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "display_name": "Al B"}).status_code == 200


def test_the_lan_url_keeps_an_ipv6_host(board):
    c, _ = board
    o = c.post("/guest/open", headers={"Host": "[fd00::1]:8788"}).json()
    assert o["routes"]["lan_url"].startswith("http://[fd00::1]:8788/g/")


def test_the_lan_url_is_never_loopback(board, monkeypatch):
    import trainer.routes.guest as rg
    monkeypatch.setattr(rg, "lan_ipv4", lambda: "192.0.2.10")
    c, _ = board
    o = c.post("/guest/open", headers={"Host": "localhost:8788"}).json()
    assert o["routes"]["lan_url"].startswith("http://192.0.2.10:8788/g/")
    o = c.post("/guest/open", headers={"Host": "board.local:8788"}).json()
    assert o["routes"]["lan_url"].startswith("http://board.local:8788/g/")


def test_open_brings_a_qr_of_the_lan_url(board):
    pytest.importorskip("segno")
    c, _ = board
    o = c.post("/guest/open").json()
    assert o["qr_png"].startswith("data:image/png;base64,")


def test_the_decision_log_carries_no_pass_data(board):
    """Telemetry ships the decision log to central and feedback attaches its tail —
    so no guest row may name the visitor's npub, the grant or the pass's end."""
    c, out = board
    o, ch = _open(c)
    evt = phone(ch)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": evt})
    c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"]})
    c.post("/guest/end", json={"grant_id": ch["grant_id"]})
    exp = [t for t in evt["tags"] if t[0] == "expiration"][0][1]
    logs = "".join(p.read_text() for p in out.rglob("*.jsonl"))
    assert "guest_confirmed" in logs
    for secret in (_parent().npub, ch["grant_id"], ch["guest_pk"], exp):
        assert secret not in logs, secret


def test_only_the_screen_that_opened_the_slot_can_say_yes(board):
    """The phone knows the nonce (it is in the QR), so it could confirm
    itself. Confirm and cancel need the host key, which only /guest/open's caller gets."""
    c, _ = board
    o, ch = _open(c)
    assert "host_key" not in json.dumps(ch)                       # the phone's view has none
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch)})
    r = c.post("/guest/confirm", json={"nonce": o["nonce"]})                # the phone's own try
    assert r.status_code == 403 and c.get("/guest/list").json()["guests"] == []
    assert c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": "x" * 32}).status_code == 403
    assert c.post("/guest/cancel", json={"nonce": o["nonce"]}).status_code == 403
    assert c.get("/guest/pending").json()["state"] == "arrived"
    assert c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"]}).status_code == 200


def test_accept_refuses_a_malformed_or_non_object_body(board):
    c, _ = board
    bad = c.post("/api/guest/v1/accept", content=b"{", headers={"Content-Type": "application/json"})
    listed = c.post("/api/guest/v1/accept", json=[])
    ended = c.post("/api/guest/v1/end", content=b"{", headers={"Content-Type": "application/json"})
    assert bad.status_code != 500
    assert listed.status_code != 500
    assert bad.status_code == ended.status_code
    assert listed.status_code == ended.status_code
    assert bad.json().get("code")
    assert listed.json().get("code")
    assert ended.json().get("code")


@pytest.mark.parametrize("path", [
    "/guest/end",
    "/guest/confirm",
    "/guest/cancel",
    "/guest/household/approve",
])
def test_a_non_object_guest_body_is_refused(board, path):
    c, _ = board
    r = c.post(path, json=[])
    assert r.status_code == 400
    assert r.json()["detail"] == "expected a JSON object"
