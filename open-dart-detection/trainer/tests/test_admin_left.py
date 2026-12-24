"""An ID that leaves the board must not leave a PIN behind."""
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from trainer import guest_pass as gp
from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_guest_board_made_name import _elog
from trainer.tests.test_household import _end_event, _key, _open_household, member_phone
from trainer.tests.test_identity_endpoints import _frames
from trainer.tests.test_one_id_one_name import _guest_arrives
from trainer.tests.test_pass_ends import _player_end

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN, PIN2 = "2580", "13579"
RIG = "seat-n1"


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id=RIG)


def _approve(c, r):
    if r.status_code == 409 and r.json().get("code") == "resident_approval":
        b = r.json()
        r = c.post("/identity/approve", json={"pending_id": b["pending_id"], "approver": b["residents"][0]["npub"]})
    assert r.status_code == 200, r.text
    return r


def _tok(c, npub, pin):
    r = c.post(A + "/unlock", json={"npub": npub, "pin": pin})
    assert r.status_code == 200, r.text
    return {"X-OCD-Admin": r.json()["token"]}


def _home(c, name, seed, approver):
    o, ch = _open_household(c)
    parent = _key(seed)
    evt = member_phone(ch, name, parent)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": evt}).status_code == 200
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                  "approver": approver})
    assert r.status_code == 200, r.text
    view = r.json()
    view["event"] = evt
    view["parent"] = parent
    return view


def _consent_home(c, name, seed, approver):
    o, ch = _open_household(c)
    parent = _key(seed)
    stamp = int(time.time())
    body = {"kind": gp.KIND_PASS, "created_at": stamp - 5,
            "content": "ocd-consent:v1:" + ch["rig_pk"],
            "tags": gp.build_tags(ch["grant_id"], ch["guest_pk"], ch["rig_id"], None, name, ch["nonce"])}
    evt = identity.sign_event(parent, body)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": evt}).status_code == 200
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                  "approver": approver})
    assert r.status_code == 200, r.text
    view = r.json()
    view["event"] = evt
    view["parent"] = parent
    return view


def _owner_only_pin_via_pass(c, out):
    """Ann holds a key and the first PIN; Bob lives here on a household pass and is made owner."""
    ann = _approve(c, c.post("/identity/new", json={"player": "Ann"})).json()["npub"]
    bob = _home(c, "Bob", "bob", ann)
    assert c.post(A + "/pin", json={"npub": ann, "pin": PIN}).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post(A + "/admins/add", json={"npub": bob["npub"]}, headers=h).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post(A + "/pin", json={"npub": bob["npub"], "pin": PIN2}, headers=h).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post(A + "/owner", json={"npub": bob["npub"]}, headers=h).status_code == 200
    h = _tok(c, bob["npub"], PIN2)
    assert c.post("/identity/forget", json={"player": "Ann"}, headers=h).status_code == 200
    # Ann left: her PIN is gone, Bob is owner with the only PIN
    s = c.get(A + "/state").json()
    assert s["owner"]["npub"] == bob["npub"]
    assert s["protected"] is True
    return bob


@pytest.mark.parametrize("kind", ["1703", "signed"])
def test_the_owner_with_the_only_pin_ending_from_the_phone_opens_the_board(tmp_path, kind):
    c = TestClient(_app(tmp_path))
    if kind == "1703":
        bob_view = _consent_owner(c, tmp_path)
        end = _player_end(bob_view["parent"], bob_view["event"]["id"], int(time.time()))
    else:
        bob_view = _owner_only_pin_via_pass(c, tmp_path)
        end = _end_event(bob_view["parent"], bob_view["grant_id"])
    r = c.post("/api/guest/v1/end", json={"event": end})
    assert r.status_code == 200, r.text
    s = c.get(A + "/state").json()
    assert s["protected"] is False
    assert s["owner"] is None
    assert s["admins"] == []


def _consent_owner(c, out):
    ann = _approve(c, c.post("/identity/new", json={"player": "Ann"})).json()["npub"]
    bob = _consent_home(c, "Bob", "bob", ann)
    assert c.post(A + "/pin", json={"npub": ann, "pin": PIN}).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post(A + "/admins/add", json={"npub": bob["npub"]}, headers=h).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post(A + "/pin", json={"npub": bob["npub"], "pin": PIN2}, headers=h).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post(A + "/owner", json={"npub": bob["npub"]}, headers=h).status_code == 200
    h = _tok(c, bob["npub"], PIN2)
    assert c.post("/identity/forget", json={"player": "Ann"}, headers=h).status_code == 200
    return bob


def test_a_refused_pass_end_leaves_the_pin(tmp_path):
    c = TestClient(_app(tmp_path))
    bob = _owner_only_pin_via_pass(c, tmp_path)
    stranger = _end_event(_key("sam"), bob["grant_id"])
    r = c.post("/api/guest/v1/end", json={"event": stranger})
    assert r.status_code == 403 and r.json()["code"] == "wrong_signer"
    s = c.get(A + "/state").json()
    assert s["protected"] is True
    assert s["owner"]["npub"] == bob["npub"]
    assert c.post(A + "/unlock", json={"npub": bob["npub"], "pin": PIN2}).status_code == 200


def test_owner_hands_over_then_leaves_and_the_board_opens(tmp_path):
    c = TestClient(_app(tmp_path))
    ann = _approve(c, c.post("/identity/new", json={"player": "Ann"})).json()["npub"]
    bob = _approve(c, c.post("/identity/new", json={"player": "Bob"})).json()["npub"]
    assert c.post(A + "/pin", json={"npub": ann, "pin": PIN}).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post(A + "/admins/add", json={"npub": bob}, headers=h).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post(A + "/owner", json={"npub": bob}, headers=h).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post("/identity/forget", json={"player": "Ann"}, headers=h).status_code == 200
    s = c.get(A + "/state").json()
    assert s["protected"] is False
    assert s["owner"]["npub"] == bob
    assert [a["npub"] for a in s["admins"]] == [bob]
    assert s["admins"][0]["has_pin"] is False


def test_a_co_admin_leaving_drops_only_their_pin(tmp_path):
    c = TestClient(_app(tmp_path))
    ann = _approve(c, c.post("/identity/new", json={"player": "Ann"})).json()["npub"]
    bob = _approve(c, c.post("/identity/new", json={"player": "Bob"})).json()["npub"]
    assert c.post(A + "/pin", json={"npub": ann, "pin": PIN}).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post(A + "/admins/add", json={"npub": bob}, headers=h).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post(A + "/pin", json={"npub": bob, "pin": PIN2}, headers=h).status_code == 200
    h = _tok(c, ann, PIN)
    assert c.post("/identity/forget", json={"player": "Bob"}, headers=h).status_code == 200
    assert c.post(A + "/unlock", json={"npub": bob, "pin": PIN2}).status_code != 200
    assert c.post(A + "/unlock", json={"npub": ann, "pin": PIN}).status_code == 200
    s = c.get(A + "/state").json()
    assert s["owner"]["npub"] == ann
    assert s["protected"] is True
    assert [a["npub"] for a in s["admins"]] == [ann]


def _retired_npubs(out):
    folder = os.path.join(str(out), "identities", "retired")
    if not os.path.isdir(folder):
        return []
    found = []
    for name in os.listdir(folder):
        if not name.endswith(".nsec"):
            continue
        ident = identity.load_file(os.path.join(folder, name))
        if ident is not None:
            found.append(ident.npub)
    return found


def _board_made_owner(c, out, name="Ann"):
    assert c.post("/roster", json={"player": name}).status_code == 200
    old = _npub_of(out, name)
    assert c.post(A + "/claim", json={"npub": old}).status_code == 200
    assert c.post(A + "/pin", json={"npub": old, "pin": PIN}).status_code == 200
    return old


def _assert_old_admin_gone(c, out, old, pin=PIN):
    stored = json.loads(open(os.path.join(str(out), "admins.json")).read())
    assert all(a["npub"] != old for a in stored["admins"])
    assert stored.get("owner") is None or stored["owner"]["npub"] != old
    s = c.get(A + "/state").json()
    assert all(a["npub"] != old for a in s["admins"])
    assert s["owner"] is None or s["owner"]["npub"] != old
    assert c.post(A + "/unlock", json={"npub": old, "pin": pin}).status_code != 200
    assert old in _retired_npubs(out)


def test_a_board_made_owner_who_imports_their_own_words_loses_the_pin(tmp_path):
    c = TestClient(_app(tmp_path))
    old = _board_made_owner(c, tmp_path)
    h = _tok(c, old, PIN)
    words, ident = identity.generate()
    r = c.post("/identity/import", json={"player": "Ann", "words": words}, headers=h)
    assert r.status_code == 200, r.text
    _assert_old_admin_gone(c, tmp_path, old)
    s = c.get(A + "/state").json()
    assert s["protected"] is False
    assert s["owner"]["npub"] == ident.npub
    row = next(a for a in s["admins"] if a["npub"] == ident.npub)
    assert row["owner"] is True and row["has_pin"] is False


def test_a_board_made_owner_swap_hands_over_to_the_other_admin_with_a_pin(tmp_path):
    c = TestClient(_app(tmp_path))
    old = _board_made_owner(c, tmp_path)
    assert c.post("/roster", json={"player": "Bob"}, headers=_tok(c, old, PIN)).status_code == 200
    bob = _npub_of(tmp_path, "Bob")
    h = _tok(c, old, PIN)
    assert c.post(A + "/admins/add", json={"npub": bob}, headers=h).status_code == 200
    h = _tok(c, old, PIN)
    assert c.post(A + "/pin", json={"npub": bob, "pin": PIN2}, headers=h).status_code == 200
    words, ident = identity.generate()
    r = c.post("/identity/import", json={"player": "Ann", "words": words}, headers=_tok(c, old, PIN))
    assert r.status_code == 200, r.text
    _assert_old_admin_gone(c, tmp_path, old)
    s = c.get(A + "/state").json()
    assert s["owner"]["npub"] == bob
    assert s["protected"] is True
    assert ident.npub not in [a["npub"] for a in s["admins"]]
    assert c.post(A + "/unlock", json={"npub": bob, "pin": PIN2}).status_code == 200


def test_a_board_made_owner_who_imports_their_own_raw_key_loses_the_pin(tmp_path):
    c = TestClient(_app(tmp_path))
    old = _board_made_owner(c, tmp_path)
    _words, ident = identity.generate()
    r = c.post("/identity/import", json={"player": "Ann", "words": ident.nsec, "confirm_own_board": True},
               headers=_tok(c, old, PIN))
    assert r.status_code == 200, r.text
    _assert_old_admin_gone(c, tmp_path, old)
    s = c.get(A + "/state").json()
    assert s["protected"] is False
    assert s["owner"]["npub"] == ident.npub
    row = next(a for a in s["admins"] if a["npub"] == ident.npub)
    assert row["has_pin"] is False


def test_a_guest_same_person_on_a_board_made_owner_opens_the_board(tmp_path):
    c = TestClient(_app(tmp_path))
    old = _board_made_owner(c, tmp_path)
    o = _guest_arrives(c, "Ann", _key("visitor-ann"))
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"], "merge": True},
               headers=_tok(c, old, PIN))
    assert r.status_code == 200, r.text
    _assert_old_admin_gone(c, tmp_path, old)
    s = c.get(A + "/state").json()
    assert s["protected"] is False
    assert s["owner"] is None
    assert s["admins"] == []


def test_household_same_person_on_a_board_made_owner_drops_the_old_row(tmp_path):
    c = TestClient(_app(tmp_path))
    old = _board_made_owner(c, tmp_path)
    h = _tok(c, old, PIN)
    r = c.post("/identity/new", json={"player": "Bob"}, headers=h)
    assert r.status_code == 200, r.text
    o, ch = _open_household(c)
    parent = _key("member-ann")
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"],
                                                 "event": member_phone(ch, "Ann", parent)}).status_code == 200
    r = c.post("/guest/household/approve",
               json={"nonce": o["nonce"], "host_key": o["host_key"], "merge": True},
               headers=_tok(c, old, PIN))
    assert r.status_code == 200, r.text
    _assert_old_admin_gone(c, tmp_path, old)


def test_a_board_made_name_that_is_not_an_admin_leaves_the_admin_store_alone(tmp_path):
    c = TestClient(_app(tmp_path))
    owner = _approve(c, c.post("/identity/new", json={"player": "Ann"})).json()["npub"]
    assert c.post("/roster", json={"player": "Bob"}).status_code == 200
    old = _npub_of(tmp_path, "Bob")
    path = os.path.join(str(tmp_path), "admins.json")
    before = open(path, "rb").read()
    words, _ident = identity.generate()
    r = _approve(c, c.post("/identity/import", json={"player": "Bob", "words": words}))
    assert r.status_code == 200, r.text
    assert open(path, "rb").read() == before
    kinds = [e.get("type") or e.get("ev") for e in _elog(c)]
    assert "admin_left" not in kinds
    assert "admin_owner_left" not in kinds
    assert _npub_of(tmp_path, "Ann") == owner
    assert old in _retired_npubs(tmp_path)
