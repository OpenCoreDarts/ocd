"""PIN gate and address limits for copying from another board, and for the speaker user.

A board with an admin PIN must ask for that PIN before it fetches another board or runs the
speaker-user helper. The fetch address is a LAN board (a private IPv4 and a port), and a port
that is closed must not look different from a port that is open and is not this board.
"""
import base64
import json

import pytest
from fastapi.testclient import TestClient

from trainer import admins as adm
from trainer import identity
from trainer.server import create_app
from trainer.tests.test_caller_routes import _stub_pwd, _stub_run
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN = "2580"
CODE = "ABCDEFGHJKMN"
SALT = bytes(range(16))
SALT_B64 = base64.b64encode(SALT).decode()
LAN = "192.168.1.20:8788"
HOSTED = {"x-dt-source": "hosted"}
COPY = {"v": 1, "board": "other", "admins": {"owner": None, "admins": [], "lock_on_play": False},
        "groups": []}
UNREACHABLE = {"code": "unreachable", "detail": "The other board did not answer. Check the address."}


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id="board-a")


def _board(tmp_path, pin=True):
    c = TestClient(_app(tmp_path))
    c.post("/identity/new", json={"player": "tester"})
    owner = _npub_of(tmp_path, "tester")
    h = {}
    if pin:
        assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
        h = {"X-OCD-Admin": c.post(A + "/unlock", json={"npub": owner, "pin": PIN}).json()["token"]}
    seen = []

    def fetch(url, body=None):
        seen.append(url)
        if url.endswith("/copy/begin"):
            return 200, json.dumps({"v": 3, "salt": SALT_B64}).encode()
        return 200, adm.seal_copy(COPY, CODE, SALT)

    c.app.state.ctx.admin_copy_fetch = fetch
    return c, h, seen


def test_copy_from_on_a_pin_board_asks_before_it_fetches(tmp_path):
    c, h, seen = _board(tmp_path)
    r = c.post(A + "/copy/from", json={"address": LAN, "code": CODE})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin", r.text
    assert r.json()["action"] == "admin_copy"
    assert seen == []
    hosted = c.post(A + "/copy/from", json={"address": LAN, "code": CODE}, headers=HOSTED)
    assert hosted.status_code == 403 and hosted.json()["code"] == "at_board"
    assert seen == []
    ok = c.post(A + "/copy/from", json={"address": LAN, "code": CODE}, headers=h)
    assert ok.status_code == 200, ok.text
    assert seen == ["http://%s%s/copy/begin" % (LAN, A),
                    "http://%s%s/copy/%s" % (LAN, A, adm.copy_lookup_id(CODE, SALT))]


@pytest.mark.parametrize("address", [
    "8.8.8.8:8788",
    "1.1.1.1:80",
    "127.0.0.1:8788",
    "169.254.1.1:8788",
    "0.0.0.0:8788",
    "192.168.1.20",
    "192.168.001.20:8788",
    "localhost:8788",
    "board.local:8788",
    "[::1]:8788",
    "192.168.1.20:8788/x",
    "http://8.8.8.8:80",
    "192.168.1.20:0",
    "192.168.1.20:65536",
    "100.64.0.1:8788",
])
def test_copy_from_refuses_an_address_that_is_not_a_lan_board(tmp_path, address):
    c, _h, seen = _board(tmp_path, pin=False)
    r = c.post(A + "/copy/from", json={"address": address, "code": CODE})
    assert r.status_code == 422 and r.json()["code"] == "bad_address", (address, r.text)
    assert seen == []


@pytest.mark.parametrize("address", ["192.168.1.20:8788", "10.0.0.5:8788", "172.16.5.9:8788"])
def test_copy_from_still_fetches_a_lan_board(tmp_path, address):
    c, _h, seen = _board(tmp_path, pin=False)
    r = c.post(A + "/copy/from", json={"address": address, "code": CODE})
    assert r.status_code == 200, (address, r.text)
    assert seen == ["http://%s%s/copy/begin" % (address, A),
                    "http://%s%s/copy/%s" % (address, A, adm.copy_lookup_id(CODE, SALT))]


def test_copy_from_refuses_unencrypted_v1_downgrade(tmp_path):
    c, _h, _seen = _board(tmp_path, pin=False)

    def fetch(url, body=None):
        if url.endswith("/copy/begin"):
            return 200, json.dumps({"v": 3, "salt": SALT_B64}).encode()
        return 200, json.dumps(COPY).encode()

    c.app.state.ctx.admin_copy_fetch = fetch
    r = c.post(A + "/copy/from", json={"address": LAN, "code": CODE})
    assert r.status_code == 409 and r.json()["code"] == "update_both_boards"


def test_a_closed_port_and_a_port_that_is_not_a_board_look_the_same(tmp_path):
    c, _h, _seen = _board(tmp_path, pin=False)

    def ask(fetch):
        c.app.state.ctx.admin_copy_fetch = fetch
        r = c.post(A + "/copy/from", json={"address": LAN, "code": CODE})
        return r.status_code, r.json(), r.text

    def begun(lookup):
        def fetch(url, body=None):
            if url.endswith("/copy/begin"):
                return 200, json.dumps({"v": 3, "salt": SALT_B64}).encode()
            return lookup(url, body)
        return fetch

    def closed(_url, _body=None):
        raise OSError("connection refused")

    def html(_url, _body=None):
        return 500, b"<html>open</html>"

    def junk(_url, _body=None):
        return 200, b"not json"

    def huge(_url, _body=None):
        return 200, b"x" * (adm.COPY_MAX_BYTES + 1)

    answers = [ask(closed)] + [ask(begun(fn)) for fn in (html, junk, huge)]
    assert len({(status, json.dumps(body, sort_keys=True)) for status, body, _text in answers}) == 1
    status, body, text = answers[0]
    assert status == 502 and body == UNREACHABLE
    assert "connection refused" not in text and "html" not in text
    # the two answers the screen already shows stay distinct
    gone = ask(begun(lambda _url, _body=None: (404, b'{"code":"copy_gone"}')))
    assert gone[0] == 404 and gone[1]["code"] == "copy_gone"
    slow = ask(begun(lambda _url, _body=None: (429, b'{"code":"slow_down"}')))
    assert slow[0] == 429 and slow[1]["code"] == "slow_down"


def test_pi_user_on_a_pin_board_asks_before_sudo(tmp_path, monkeypatch):
    calls = _stub_run(monkeypatch)
    _stub_pwd(monkeypatch)
    c, h, _seen = _board(tmp_path)
    r = c.post("/caller/settings", json={"pi_user": "alice"})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin", r.text
    assert r.json()["action"] == "caller_pi_user"
    assert calls == []
    assert c.get("/caller/settings").json()["pi_user"] == ""
    hosted = c.post("/caller/settings", json={"pi_user": "alice"}, headers=HOSTED)
    assert hosted.status_code == 403 and hosted.json()["code"] == "at_board"
    assert calls == []
    ok = c.post("/caller/settings", json={"pi_user": "alice"}, headers=h)
    assert ok.status_code == 200 and ok.json()["pi_user"] == "alice", ok.text
    assert calls == [["sudo", "-n", "/usr/lib/ocd-core/caller-user", "enable", "alice"]]


def test_an_empty_pi_user_on_a_pin_board_still_asks(tmp_path, monkeypatch):
    calls = _stub_run(monkeypatch)
    _stub_pwd(monkeypatch)
    c, h, _seen = _board(tmp_path)
    r = c.post("/caller/settings", json={"pi_user": ""})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    assert calls == []
    assert c.get("/caller/settings").json()["pi_user"] == ""
    ok = c.post("/caller/settings", json={"pi_user": ""}, headers=h)
    assert ok.status_code == 200 and calls == []
    assert c.get("/caller/settings").json()["pi_user"] == ""


def test_a_caller_patch_without_pi_user_stays_open_on_a_pin_board(tmp_path, monkeypatch):
    calls = _stub_run(monkeypatch)
    _stub_pwd(monkeypatch)
    c, _h, _seen = _board(tmp_path)
    r = c.post("/caller/settings", json={"mode": "tablet"})
    assert r.status_code == 200 and calls == []
    assert c.get("/caller/settings").json()["mode"] == "tablet"


def test_fetch_copy_refuses_http_redirects_to_prevent_ssrf():
    """A malicious LAN server returning 302 to loopback/metadata/public URLs must not be followed."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    target_hits: list[str] = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            target_hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"secret":true}')

        def log_message(self, format: str, *args: object) -> None:
            pass

    target = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    target_port = target.server_address[1]

    class Redirector(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:%d/secret" % target_port)
            self.end_headers()

        do_GET = do_POST

        def log_message(self, format: str, *args: object) -> None:
            pass

    redir = ThreadingHTTPServer(("127.0.0.1", 0), Redirector)
    redir_port = redir.server_address[1]
    t1 = threading.Thread(target=target.serve_forever, daemon=True)
    t2 = threading.Thread(target=redir.serve_forever, daemon=True)
    t1.start()
    t2.start()
    try:
        status, _raw = adm.fetch_copy("http://127.0.0.1:%d/api/admin/v1/copy/ABCDEFGH" % redir_port)
        assert status == 302
        assert target_hits == []
    finally:
        redir.shutdown()
        target.shutdown()
        redir.server_close()
        target.server_close()
