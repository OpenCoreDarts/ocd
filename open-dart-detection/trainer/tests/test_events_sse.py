"""GET /events (SSE) + /events/recent: replay, live-tail, and bus_reset,
heartbeat, and the 503 subscriber cap. Read-only — consuming this can never eat a dart.

Streaming tests need a real uvicorn: Starlette TestClient (and httpx ASGITransport)
buffer the full body until more_body=False, so an infinite SSE gen never returns
from stream() — disconnect is only sent after the response completes.
"""
import json
import socket
import threading
import time
from typing import Any

import httpx
import pytest
import uvicorn

import trainer.routes.events as events_routes
from trainer.events import MAX_SUBSCRIBERS


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(autouse=True)
def _fast_heartbeat(monkeypatch):
    """Disconnect only releases the slot at the next yield — don't wait 15s per test."""
    monkeypatch.setattr(events_routes, "_HEARTBEAT_S", 0.05)


class _Live(httpx.Client):
    app: Any = None         # the app behind the server, for the test's hooks


@pytest.fixture
def mk_client(mk_app):
    """httpx against a real uvicorn — TestClient cannot stream infinite SSE."""
    app = mk_app()
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("uvicorn did not start")
    with _Live(base_url="http://127.0.0.1:%d" % port, timeout=30.0) as cl:
        cl.app = app
        yield cl
    server.should_exit = True
    thread.join(timeout=5)


def _bus(cl):
    return cl.app.state.test_hooks["events"]


def _read_data_events(cl, n, headers=None):
    """Collect n `data:` payloads from the SSE stream, then close it."""
    got = []
    with cl.stream("GET", "/events", headers=headers or {}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line.startswith("data:"):
                got.append(json.loads(line[5:]))
                if len(got) >= n:
                    break
    return got


def test_recent_returns_epoch_and_buffer(mk_client):
    cl = mk_client
    _bus(cl).publish("game_start", {"mode": "count_up"})
    r = cl.get("/events/recent").json()
    assert r["epoch"] and len(r["events"]) == 1
    assert r["events"][0]["type"] == "game_start"


def test_replay_from_last_event_id(mk_client):
    cl = mk_client
    bus = _bus(cl)
    for t in ("a", "b", "c"):
        bus.publish(t, {})
    got = _read_data_events(cl, 2, headers={"Last-Event-ID": "%s-1" % bus.epoch})
    assert [e["type"] for e in got] == ["b", "c"]


def test_first_connect_does_not_replay_history(mk_client):
    """No Last-Event-ID -> live-tail only: pre-connect events must NOT arrive."""
    cl = mk_client
    bus = _bus(cl)
    bus.publish("old", {})
    threading.Timer(0.2, lambda: bus.publish("fresh", {})).start()
    got = _read_data_events(cl, 1)
    assert got[0]["type"] == "fresh"


def test_stale_id_gets_bus_reset_then_live(mk_client):
    cl = mk_client
    bus = _bus(cl)
    bus.publish("a", {})
    got = _read_data_events(cl, 1, headers={"Last-Event-ID": "%s-999" % bus.epoch})
    assert got[0]["type"] == "bus_reset" and got[0]["data"]["reason"] == "stale_id"


def test_foreign_epoch_gets_bus_reset_restart(mk_client):
    cl = mk_client
    _bus(cl).publish("a", {})
    got = _read_data_events(cl, 1, headers={"Last-Event-ID": "deadbeef-3"})
    assert got[0]["type"] == "bus_reset" and got[0]["data"]["reason"] == "restart"


def test_heartbeat_comment_flows_when_idle(mk_client, monkeypatch):
    monkeypatch.setattr(events_routes, "_HEARTBEAT_S", 0.05)
    cl = mk_client
    with cl.stream("GET", "/events") as r:
        for line in r.iter_lines():
            if line.startswith(":"):
                break                                   # saw a heartbeat — done
        else:
            raise AssertionError("no heartbeat")


def test_ninth_subscriber_is_503(mk_client):
    cl = mk_client
    bus = _bus(cl)
    assert all(bus.try_subscribe("127.0.0.1") for _ in range(MAX_SUBSCRIBERS))
    r = cl.get("/events")
    assert r.status_code == 503


def test_subscriber_slot_released_after_stream_closes(mk_client):
    cl = mk_client
    bus = _bus(cl)
    bus.publish("a", {})
    _read_data_events(cl, 1, headers={"Last-Event-ID": "%s-0" % bus.epoch})
    # Slot frees in gen()'s finally at the next yield (≤ one heartbeat after disconnect).
    for _ in range(40):
        if bus.subscribers == 0:
            break
        time.sleep(0.05)
    assert bus.subscribers == 0


def test_dropped_streams_do_not_hold_the_default_executor(mk_app, monkeypatch):
    """A stream that waits on the bus must not occupy a default-executor thread.

    The Pi pool has 8 threads. This test uses 2. Opening and dropping more streams
    than that pool has, then a PIN check (asyncio.to_thread), must return promptly.
    Events still arrive in order, and an idle stream still sends a heartbeat.
    """
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(events_routes, "_HEARTBEAT_S", 8.0)
    app = mk_app()

    @app.on_event("startup")
    async def _small_pool():
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=2))

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("uvicorn did not start")
    try:
        with httpx.Client(base_url="http://127.0.0.1:%d" % port, timeout=30.0) as cl:
            bus = app.state.test_hooks["events"]
            streams = []
            for _ in range(4):
                streams.append(cl.stream("GET", "/events"))
                streams[-1].__enter__()
            for s in streams:
                s.__exit__(None, None, None)
            for _ in range(40):
                if bus.subscribers == 0:
                    break
                time.sleep(0.05)
            assert bus.subscribers == 0
            t0 = time.monotonic()
            r = cl.post("/api/admin/v1/unlock",
                        json={"npub": "npub1" + "q" * 58, "pin": "0000"},
                        headers={"Content-Type": "application/json"})
            elapsed = time.monotonic() - t0
            assert r.status_code in (200, 403, 409)
            assert elapsed < 2.0, "PIN check waited %.1fs on a blocked pool" % elapsed

            bus.publish("one", {})
            bus.publish("two", {})
            got = []
            with cl.stream("GET", "/events",
                           headers={"Last-Event-ID": "%s-0" % bus.epoch}) as resp:
                assert resp.status_code == 200
                for line in resp.iter_lines():
                    if line.startswith("data:"):
                        got.append(json.loads(line[5:]))
                        if len(got) >= 2:
                            break
            assert [e["type"] for e in got] == ["one", "two"]

            monkeypatch.setattr(events_routes, "_HEARTBEAT_S", 0.05)
            with cl.stream("GET", "/events") as resp:
                for line in resp.iter_lines():
                    if line.startswith(":"):
                        break
                else:
                    raise AssertionError("no heartbeat")
    finally:
        server.should_exit = True
        thread.join(timeout=5)
