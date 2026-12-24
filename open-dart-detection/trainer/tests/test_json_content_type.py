"""A cross-site form can POST text/plain, urlencoded, or multipart without a preflight.

application/json cannot. Every POST, PUT, PATCH, and DELETE on the trainer therefore
requires that content type, including a POST with an empty body. The archive import is
the one raw body: a form cannot set X-OCD-Player, so that header is the check instead.
"""
import re

from fastapi.routing import APIRoute

_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
_EXEMPT = "/identity/archive/import"

# Routes that must exist. The enumeration below covers the rest.
_NAMED = (
    "/api/admin/v1/claim",
    "/api/admin/v1/pin",
    "/identity/forget",
    "/caller/settings",
    "/backup",
    "/backup/export",
    "/backup/import",
    "/models/select",
    "/calibrate",
    "/calibrate/orientation",
    "/api/control/v1/unlink",
    "/game/abandon",
    "/visit/new",
    "/tournament/{tid}/cancel",
    "/tournament/{tid}/match/resume",
)


def _fill(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x", path)


def _mutating(app):
    found = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(set(route.methods or ()) & _MUTATING):
            found.append((method, route.path))
    return found


def test_every_state_changing_route_rejects_a_cross_site_body(mk_client):
    c = mk_client()
    routes = _mutating(c.app)
    paths = {path for _method, path in routes}
    missing = [path for path in _NAMED if path not in paths]
    assert not missing, missing
    exempt = []
    for method, path in routes:
        url = _fill(path)
        if path == _EXEMPT:
            exempt.append(path)
            assert c.request(method, url, content=b"", raw=True).status_code == 415
            assert c.request(
                method, url, content=b"x", headers={"Content-Type": "text/plain"}, raw=True,
            ).status_code == 415
            allowed = c.request(method, url, content=b"x", headers={
                "Content-Type": "application/octet-stream",
                "X-OCD-Player": "ann",
            }, raw=True)
            assert allowed.status_code != 415, allowed.text
            continue
        for ctype, body in (
            (None, b""),
            ("text/plain", b"x=1"),
            ("application/x-www-form-urlencoded", b"x=1"),
            ("multipart/form-data; boundary=x", b"x"),
        ):
            headers = {} if ctype is None else {"Content-Type": ctype}
            got = c.request(method, url, content=body, headers=headers, raw=True)
            assert got.status_code == 415, (method, path, ctype, got.status_code, got.text[:180])
        for ctype in ("application/json", "application/json; charset=utf-8"):
            got = c.request(method, url, content=b"{}", headers={"Content-Type": ctype}, raw=True)
            assert got.status_code != 415, (method, path, ctype, got.status_code, got.text[:180])
    assert exempt == [_EXEMPT]


def test_host_header_blocks_dns_rebinding_and_allows_local_hosts(mk_client, monkeypatch):
    c = mk_client()
    for bad_host in ("evil.example", "evil.example:8788", "8.8.8.8:8788", "attacker.co.uk:80"):
        got = c.get("/status", headers={"Host": bad_host})
        assert got.status_code == 400, (bad_host, got.status_code, got.text)
        post = c.post("/visit/new", json={}, headers={"Host": bad_host})
        assert post.status_code == 400, (bad_host, post.status_code, post.text)

    for good_host in (
        "127.0.0.1:8788", "[::1]:8788", "192.168.1.50:8788", "10.0.0.5:8788",
        "172.16.0.10:8788", "100.64.0.1:8788", "[fd00::1]:8788",
        "localhost:8788", "autodarts:8788", "board.local:8788", "darts.lan:8788",
        "darts.home.arpa:8788", "board.internal:8788",
    ):
        got = c.get("/status", headers={"Host": good_host})
        assert got.status_code == 200, (good_host, got.status_code, got.text)

    monkeypatch.setenv("DT_ALLOWED_HOSTS", "board.myclub.org, *.fritz.box")
    assert c.get("/status", headers={"Host": "board.myclub.org:8788"}).status_code == 200
    assert c.get("/status", headers={"Host": "dartpi.fritz.box:8788"}).status_code == 200
    assert c.get("/status", headers={"Host": "evil.example:8788"}).status_code == 400


def test_mutating_routes_reject_cross_origin_header(mk_client):
    c = mk_client()
    for bad_origin in (
        "http://evil.example",
        "https://evil.example",
        "http://192.168.1.50:8080",
        "null",
    ):
        got = c.post(
            "/visit/new", json={},
            headers={"Host": "192.168.1.50:8788", "Origin": bad_origin},
        )
        assert got.status_code == 403, (bad_origin, got.status_code, got.text)

    same = c.post(
        "/visit/new", json={},
        headers={"Host": "192.168.1.50:8788", "Origin": "http://192.168.1.50:8788"},
    )
    assert same.status_code != 403, same.text
    proxied = c.post(
        "/visit/new", json={},
        headers={"Host": "board.local", "Origin": "https://board.local"},
    )
    assert proxied.status_code != 403, proxied.text
