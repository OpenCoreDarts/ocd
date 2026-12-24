"""Wire-format parsing for the trainer's SSE stream: id/data/heartbeat lines,
sticky last-id (bus_reset has no id: line and must not clear it)."""
from ocd_wled.sse import parse_sse


def _feed(text):
    return list(parse_sse(iter(text.encode().splitlines(keepends=True))))


def test_parses_id_and_envelope():
    out = _feed('id: abc-1\ndata: {"id": 1, "type": "throw", "data": {}}\n\n')
    assert len(out) == 1
    env, sse_id = out[0]
    assert env["type"] == "throw" and sse_id == "abc-1"


def test_heartbeats_are_skipped():
    assert _feed(": hb\n\n: hb\n\n") == []


def test_bus_reset_without_id_keeps_previous_id():
    out = _feed('id: abc-7\ndata: {"type": "a", "data": {}}\n\n'
                'data: {"type": "bus_reset", "data": {"reason": "restart"}}\n\n')
    assert out[0][1] == "abc-7"
    assert out[1][0]["type"] == "bus_reset" and out[1][1] == "abc-7"


def test_garbage_data_is_dropped_not_fatal():
    out = _feed('data: {not json}\n\n'
                'id: abc-2\ndata: {"type": "b", "data": {}}\n\n')
    assert len(out) == 1 and out[0][0]["type"] == "b"


def test_stream_propagates_idle_timeout(monkeypatch):
    """Half-open stream after trainer restart: readline idle → reconnect (not hang forever)."""
    import socket
    from ocd_wled import sse as sse_mod

    class _FakeResp:
        def __init__(self):
            self.fp = type("FP", (), {"raw": type("R", (), {"settimeout": lambda *a, **k: None})()})()
            self.n = 0

        def readline(self):
            self.n += 1
            if self.n == 1:
                return b": hb\n"
            raise socket.timeout("idle")

        def close(self):
            pass

    monkeypatch.setattr(sse_mod.urllib.request, "urlopen", lambda *a, **k: _FakeResp())
    gen = sse_mod.stream("http://localhost:8788", read_timeout=1.0)
    try:
        next(gen)
        assert False, "expected TimeoutError"
    except TimeoutError as e:
        assert "idle" in str(e).lower() or "SSE" in str(e)
