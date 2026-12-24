"""GET /events (SSE live-tail with Last-Event-ID replay) + GET /events/recent (the
ring as JSON, for curl debugging and tests) — the trainer event bus's HTTP face.
Read-only and non-destructive: unlike /poll, consuming this can never eat a dart.
Contract: docs/EVENTS_API.md. Route is /events, NOT /v1/events — trainer-local HTTP
is unversioned (/status, /poll, ...); the contract version rides in the payload."""
import asyncio
import json
import time

from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse

_HEARTBEAT_S = 15.0     # SSE comment cadence; consumers treat >4x silence as dead


def mount(app, ctx, pipe):
    bus = ctx.events

    @app.get("/events/recent")
    def events_recent():
        epoch, events = bus.snapshot()
        return JSONResponse({"epoch": epoch, "events": events})

    @app.get("/events")
    async def events_stream(request: Request):
        host = request.client.host if request.client is not None else ""
        if not bus.try_subscribe(host):
            print("[trainer] /events subscriber cap reached — refusing", flush=True)
            return JSONResponse({"detail": "subscriber cap reached"}, status_code=503)

        replay, reason, tail_from = bus.since(request.headers.get("last-event-id"))

        def _fmt(ev):
            return "id: %s-%d\ndata: %s\n\n" % (bus.epoch, ev["id"],
                                                json.dumps(ev, default=str))

        async def gen():
            # Async generator: uvicorn cancels it on client disconnect so the
            # subscriber slot is released promptly. The stream waits on an
            # asyncio.Event the bus sets from the publisher's thread, so a
            # dropped client does not leave a pool thread blocked until the
            # heartbeat. The heartbeat is the wait timeout.
            loop = asyncio.get_running_loop()
            wake = asyncio.Event()
            bus.listen(loop, wake)
            try:
                if reason:
                    # Synthetic, per-connection, NO id: line — the client's stored
                    # Last-Event-ID stays put until a real event supersedes it.
                    yield "data: %s\n\n" % json.dumps(
                        {"id": 0, "v": 1, "type": "bus_reset", "ts": time.time(),
                         "data": {"reason": reason}})
                last = tail_from
                for ev in replay:
                    yield _fmt(ev)
                    last = ev["id"]
                while True:
                    fresh = bus.after(last)
                    if not fresh:
                        wake.clear()
                        fresh = bus.after(last)
                    if not fresh:
                        try:
                            await asyncio.wait_for(wake.wait(), _HEARTBEAT_S)
                        except TimeoutError:
                            yield ": hb\n\n"
                            continue
                        fresh = bus.after(last)
                    if not fresh:
                        continue
                    for ev in fresh:
                        yield _fmt(ev)
                        last = ev["id"]
            finally:
                bus.unlisten(loop, wake)
                bus.unsubscribe(host)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})
