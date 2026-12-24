"""The board's control link.

One controller at a time. An unlinked board can be linked by anyone on the LAN; a linked one only by
its controller (a hand-over) or after an Unlink, which a LAN call without a token may do:
the same trust as the rest of the board, a guard against accidents, not against a determined guest.
"""
import json
import os
import threading

import pytest

from trainer.control.link import Linked, LinkStore


def test_an_unlinked_board_links_and_a_linked_one_refuses(tmp_path):
    s = LinkStore(str(tmp_path))
    tok = s.link("Club app", "club", presented=None)
    assert tok and s.state()["linked"] and s.state()["controller_name"] == "Club app"
    with pytest.raises(Linked):
        s.link("Guest app", "guest", presented=None)
    with pytest.raises(Linked):
        s.link("Guest app", "guest", presented="wrong")


def test_a_hand_over_needs_the_current_token_and_retires_it(tmp_path):
    s = LinkStore(str(tmp_path))
    old = s.link("A", "a", presented=None)
    new = s.link("B", "b", presented=old)
    assert new != old and s.check(new) and not s.check(old)
    assert s.state()["controller_name"] == "B"


def test_unlink_without_a_token_is_accepted_and_so_is_one_with_it(tmp_path):
    s = LinkStore(str(tmp_path))
    s.link("A", "a", presented=None)
    assert s.unlink(None, at_board=True) and not s.state()["linked"]
    tok = s.link("A", "a", presented=None)
    assert s.unlink(tok, at_board=False) and not s.state()["linked"]


def test_two_links_at_once_give_one_token_and_one_refusal(tmp_path):
    s = LinkStore(str(tmp_path))
    results, start = [], threading.Barrier(2)

    def go(name):
        start.wait()
        try:
            results.append(s.link(name, "x", presented=None))
        except Linked:
            results.append(None)
    ts = [threading.Thread(target=go, args=(n,)) for n in ("A", "B")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(r is None for r in results) == [False, True]


def test_only_a_hash_is_stored_and_the_file_is_private(tmp_path):
    s = LinkStore(str(tmp_path))
    tok = s.link("A", "a", presented=None)
    path = os.path.join(str(tmp_path), "control_link.json")
    raw = open(path).read()
    assert tok not in raw and json.loads(raw)["token_sha256"]
    assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    assert LinkStore(str(tmp_path)).check(tok), "survives a restart"


def test_changes_are_announced_to_listeners(tmp_path):
    s = LinkStore(str(tmp_path))
    seen = []
    s.on_change(lambda st: seen.append(st["linked"]))
    s.link("A", "a", presented=None)
    s.unlink(None, at_board=True)
    assert seen == [True, False]


def test_migrate_links_an_unlinked_board_and_leaves_a_linked_one(tmp_path):
    s = LinkStore(str(tmp_path))
    assert s.migrate("A", "a") and s.state()["linked"]
    assert s.migrate("B", "b") is None and s.state()["controller_name"] == "A"


# --- the routes --------------------------------------------------------------------------------

def test_hello_names_the_board_and_never_a_token(mk_client):
    c = mk_client()
    h = c.get("/api/control/v1/hello").json()
    assert h["api"] == 1 and h["linked"] is False and "rig_id" in h
    tok = c.post("/api/control/v1/link", json={"controller_name": "A", "controller_kind": "a"}).json()["token"]
    h = c.get("/api/control/v1/hello").json()
    assert h["linked"] is True and h["controller_name"] == "A"
    assert tok not in json.dumps(h) and not any("token" in k for k in h)


def test_link_routes_follow_the_consent_rule(mk_client):
    c = mk_client()
    r = c.post("/api/control/v1/link", json={"controller_name": "A", "controller_kind": "a"})
    assert r.status_code == 200
    r2 = c.post("/api/control/v1/link", json={"controller_name": "B", "controller_kind": "b"})
    assert r2.status_code == 409 and r2.json()["detail"] == "linked"
    assert c.post("/api/control/v1/unlink").status_code == 200        # the board's Settings, no token
    assert c.get("/api/control/v1/hello").json()["linked"] is False


def test_other_control_routes_need_the_token(mk_client):
    c = mk_client()
    assert c.get("/api/control/v1/whoami").status_code == 401
    tok = c.post("/api/control/v1/link", json={"controller_name": "A", "controller_kind": "a"}).json()["token"]
    assert c.get("/api/control/v1/whoami", headers={"Authorization": "Bearer " + tok}).status_code == 200
    assert c.get("/api/control/v1/whoami", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_unlink_without_token_needs_admin_pin_on_pin_board(tmp_path):
    from fastapi.testclient import TestClient
    from trainer import identity
    from trainer.server import create_app
    from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
    from trainer.tests.test_identity_endpoints import _frames

    if not identity.AVAILABLE:
        pytest.skip("crypto libraries not installed")
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_ClaimSub(), telemetry_start=False, rig_id="board-a"))
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200
    assert c.post("/api/control/v1/link", json={"controller_name": "A", "controller_kind": "a"}).status_code == 200

    # Untokened LAN unlink on a PIN-protected board asks for an admin PIN.
    r = c.post("/api/control/v1/unlink", json={})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    assert r.json()["action"] == "control_unlink"
    assert c.get("/api/control/v1/hello").json()["linked"] is True

    # Hosted page is refused outright.
    rh = c.post("/api/control/v1/unlink", json={}, headers={"x-dt-source": "hosted"})
    assert rh.status_code == 403 and rh.json()["code"] == "at_board"
    assert c.get("/api/control/v1/hello").json()["linked"] is True

    # A wrong bearer token cannot bypass the PIN gate or unlink.
    rw = c.post("/api/control/v1/unlink", json={}, headers={"Authorization": "Bearer wrong"})
    assert rw.status_code == 200 and rw.json()["unlinked"] is False
    assert c.get("/api/control/v1/hello").json()["linked"] is True

    # A live admin token unlinks at the board.
    admin_tok = c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]
    ok = c.post("/api/control/v1/unlink", json={}, headers={"X-OCD-Admin": admin_tok})
    assert ok.status_code == 200 and ok.json()["unlinked"] is True
    assert c.get("/api/control/v1/hello").json()["linked"] is False

    # Re-link: the controller itself can still unlink with its own bearer token without a PIN.
    tok2 = c.post("/api/control/v1/link", json={"controller_name": "A", "controller_kind": "a"}).json()["token"]
    self_unlink = c.post("/api/control/v1/unlink", json={}, headers={"Authorization": "Bearer " + tok2})
    assert self_unlink.status_code == 200 and self_unlink.json()["unlinked"] is True
    assert c.get("/api/control/v1/hello").json()["linked"] is False


def test_api_docs_disabled_by_default(mk_client):
    c = mk_client()
    assert c.get("/docs").status_code == 404
    assert c.get("/redoc").status_code == 404
    assert c.get("/openapi.json").status_code == 404
