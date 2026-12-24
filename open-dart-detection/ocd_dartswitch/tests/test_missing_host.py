"""A request without a Host header is refused on the switch port.
Unit tests that call route() with no header map keep working.
"""
import socket
import threading

from ocd_dartswitch import switch


def test_route_without_a_header_map_still_answers():
    code, _ctype, _out = switch.route(
        "GET", "/api/mode", b"",
        {"is_active": lambda u: u == "autodarts", "fetch": lambda _u: None, "which": lambda: None},
    )
    assert code == 200


def test_a_header_map_without_host_is_refused():
    code, _ctype, out = switch.route(
        "GET", "/api/mode", b"",
        {"is_active": lambda u: u == "autodarts", "fetch": lambda _u: None, "which": lambda: None},
        headers={"origin": "http://dartboard.local"},
    )
    assert code == 400
    assert b"Host" in out


def test_the_http_path_refuses_a_request_without_host():
    srv = switch.make_server(
        0, host="127.0.0.1",
        is_active=lambda u: u == "autodarts",
        fetch=lambda _u: None,
        which=lambda: None,
        page=b"ok",
    )
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        sock.sendall(b"GET /api/mode HTTP/1.1\r\n\r\n")
        data = sock.recv(1024)
        sock.close()
        assert b"400" in data.split(b"\r\n", 1)[0]
    finally:
        srv.shutdown()
        srv.server_close()
