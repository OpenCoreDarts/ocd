"""Switch responses cannot be framed by another page."""
import socket
import threading

from ocd_dartswitch import switch


def test_switch_http_responses_deny_framing():
    srv = switch.make_server(
        0, host="127.0.0.1",
        is_active=lambda u: u == "autodarts",
        fetch=lambda _u: None,
        which=lambda: None,
        page=b"<html>ok</html>",
    )
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        sock.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(1024)
            if not chunk:
                break
            data += chunk
        sock.close()
    finally:
        srv.shutdown()
        srv.server_close()
    head = data.split(b"\r\n\r\n", 1)[0].decode("latin1").lower()
    assert "x-frame-options: deny" in head
    assert "content-security-policy:" in head
    assert "frame-ancestors" in head
    assert "'none'" in head
