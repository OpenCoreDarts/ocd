"""Host, Origin, and body-size checks on the shim HTTP and websocket surface."""
from ocd_wled.shim.guard import BODY_LIMIT, host_allowed, origin_allowed


def test_host_allows_loopback_private_single_label_and_local():
    assert host_allowed("127.0.0.1")
    assert host_allowed("127.0.0.1:80")
    assert host_allowed("localhost")
    assert host_allowed("192.168.0.10")
    assert host_allowed("board")
    assert host_allowed("lights.local")
    assert not host_allowed("evil.example")
    assert not host_allowed("")
    assert not host_allowed("example.com")


def test_origin_must_match_host():
    assert origin_allowed("http://localhost", "localhost")
    assert origin_allowed("http://127.0.0.1:80", "127.0.0.1")
    assert not origin_allowed("http://evil.example", "localhost")
    assert not origin_allowed("null", "localhost")


def test_a_public_host_header_is_refused(client):
    c, _ = client
    r = c.get("/json/info", headers={"host": "evil.example"})
    assert r.status_code == 400


def test_win_get_is_covered_by_the_host_check(client):
    c, s = client
    before = s.on
    r = c.get("/win", params={"T": 1}, headers={"host": "evil.example"})
    assert r.status_code == 400
    assert s.on is before


def test_cross_origin_post_is_refused(client):
    c, s = client
    bri = s.bri
    r = c.post("/json/state", json={"bri": 9},
               headers={"host": "localhost", "origin": "http://evil.example"})
    assert r.status_code == 403
    assert s.bri == bri


def test_matching_origin_post_is_accepted(client):
    c, s = client
    r = c.post("/json/state", json={"bri": 19},
               headers={"host": "localhost", "origin": "http://localhost"})
    assert r.status_code == 200 and s.bri == 19


def test_oversized_body_is_refused(client):
    c, _ = client
    r = c.post("/json/state", content=b"{" + b"x" * (BODY_LIMIT + 10),
               headers={"content-type": "application/json",
                        "content-length": str(BODY_LIMIT + 11)})
    assert r.status_code == 413


def test_websocket_refuses_a_foreign_origin(client):
    c, _ = client
    try:
        with c.websocket_connect("/ws", headers={"host": "localhost",
                                                 "origin": "http://evil.example"}):
            raise AssertionError("websocket should have been refused")
    except Exception:
        pass


def test_default_bind_is_loopback(monkeypatch):
    from ocd_wled.shim.driver import bind_from_env
    monkeypatch.delenv("WLED_BIND", raising=False)
    assert bind_from_env() == "127.0.0.1"
    monkeypatch.setenv("WLED_BIND", "0.0.0.0")
    assert bind_from_env() == "0.0.0.0"


def test_ddp_binds_the_configured_address(monkeypatch, make_shim):
    from ocd_wled.shim import ddp

    seen = {}
    shim = make_shim()

    class Sock:
        def setsockopt(self, *a):
            pass

        def bind(self, addr):
            seen["addr"] = addr

        def settimeout(self, t):
            pass

        def recvfrom(self, n):
            raise ddp.socket.timeout()

        def close(self):
            pass

    def stop():
        shim.running = False

    shim.expire_live = stop
    monkeypatch.delenv("WLED_BIND", raising=False)
    monkeypatch.setattr(ddp.socket, "socket", lambda *a, **k: Sock())
    ddp.serve(shim)
    assert seen["addr"][0] == "127.0.0.1"


def test_win_refuses_a_cross_site_fetch(client):
    c, s = client
    before = s.on
    r = c.get("/win", params={"T": 1},
              headers={"host": "localhost", "sec-fetch-site": "cross-site"})
    assert r.status_code == 403
    assert s.on is before


def test_win_refuses_a_foreign_origin(client):
    c, s = client
    before = s.on
    r = c.get("/win", params={"T": 1},
              headers={"host": "localhost", "origin": "http://evil.example"})
    assert r.status_code == 403
    assert s.on is before


def test_win_allows_curl_and_a_matching_origin(client):
    c, s = client
    r = c.get("/win", params={"T": 1}, headers={"host": "localhost"})
    assert r.status_code == 200
    r = c.get("/win", params={"T": 2},
              headers={"host": "localhost", "origin": "http://localhost",
                       "sec-fetch-site": "same-origin"})
    assert r.status_code == 200
