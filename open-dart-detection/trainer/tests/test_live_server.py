"""The real server the browser tests run against (conftest._serve)."""
import socket
import time

import httpx

from trainer.server import create_app
from trainer.tests import conftest as c


def _app(tmp_path):
    return create_app(str(tmp_path), capture_fn=c._blank_frames, ts_fn=lambda: "1",
                      monitor=c.StubMonitor(), telemetry_start=False)


def test_an_open_event_stream_does_not_hold_the_shutdown(tmp_path):
    """A page that closes after its server still holds /events: that must not cost seconds."""
    gen = c._serve(_app(tmp_path))
    url = next(gen)
    with httpx.Client(timeout=10) as client, client.stream("GET", url + "/events") as r:
        assert r.status_code == 200
        started = time.monotonic()
        for _ in gen:
            pass
        took = time.monotonic() - started
    assert took < 2, "the shutdown took %.1f s" % took


def test_a_port_taken_by_another_worker_is_not_the_end(tmp_path, monkeypatch):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        free = c._free_port()
        ports = iter([other.getsockname()[1], free])
        monkeypatch.setattr(c, "_free_port", lambda: next(ports))
        gen = c._serve(_app(tmp_path))
        url = next(gen)
        try:
            assert url.endswith(":%d" % free)
            assert httpx.get(url + "/status").status_code == 200
        finally:
            for _ in gen:
                pass
