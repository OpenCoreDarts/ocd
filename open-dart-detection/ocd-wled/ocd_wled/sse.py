"""Minimal SSE client for the trainer's /events stream. stdlib only. parse_sse is
pure (testable); stream() adds the HTTP. The read timeout must exceed the server's
15 s heartbeat by a wide margin — silence past it means a dead connection, and the
caller reconnects with Last-Event-ID.

urlopen's timeout alone is NOT enough for a half-open stream after the trainer is
killed mid-flight: the bridge can sit in consume() for minutes with no events and
no exception. We also set the socket timeout so each readline can fail and force
a reconnect."""
import json
import socket
import urllib.error
import urllib.request
from collections.abc import Iterable, Iterator
from http.client import HTTPResponse
from typing import Any, Optional

Envelope = dict[str, Any]


def parse_sse(lines: Iterable[bytes | str]) -> Iterator[tuple[Envelope, Optional[str]]]:
    """Yield (envelope, last_seen_sse_id) per SSE message. The id is STICKY across
    messages (a bus_reset carries no id: line and must not clear it)."""
    cur_id, data = None, []
    for raw in lines:
        line = raw.decode("utf-8", "replace").rstrip("\r\n") if isinstance(raw, bytes) \
            else raw.rstrip("\r\n")
        if line.startswith(":"):
            continue
        if line.startswith("id:"):
            cur_id = line[3:].strip()
            continue
        if line.startswith("data:"):
            data.append(line[5:].strip())
            continue
        if line == "" and data:
            try:
                envelope = json.loads("\n".join(data))
            except ValueError:
                envelope = None
            data = []
            if envelope is not None:
                yield envelope, cur_id


def _set_socket_timeout(resp: HTTPResponse, read_timeout: float) -> None:
    """Apply a per-read deadline on the HTTP response's socket. On CPython that socket is
    http.client.HTTPResponse.fp.raw._sock (fp is a buffered reader over a SocketIO, which
    itself has no settimeout). Best-effort: if the layout differs, urlopen's timeout still
    bounds the connect, and the absence is logged instead of silently skipped."""
    sock = getattr(getattr(getattr(resp, "fp", None), "raw", None), "_sock", None)
    if sock is None or not hasattr(sock, "settimeout"):
        print("[ocd-wled] no socket to set a read timeout on — a half-open stream may "
              "hang until the connect timeout", flush=True)
        return
    sock.settimeout(read_timeout)


def stream(trainer_url: str, last_event_id: Optional[str] = None,
           read_timeout: float = 45.0) -> Iterator[tuple[Envelope, Optional[str]]]:
    """Open /events NOW and return an iterator of (envelope, sse_id). Connecting eagerly
    (not on the first next()) is what makes the caller's "stream open" log true and lets a
    refused connection raise at the call. read_timeout is both the connect timeout and the
    max silence between socket reads (heartbeats every ~15s keep a live stream alive);
    socket.timeout / OSError propagate so main reconnects."""
    req = urllib.request.Request(trainer_url + "/events",
                                 headers={"Accept": "text/event-stream"})
    if last_event_id:
        req.add_header("Last-Event-ID", last_event_id)
    resp = urllib.request.urlopen(req, timeout=read_timeout)
    _set_socket_timeout(resp, read_timeout)
    return _envelopes(resp, read_timeout)


def _envelopes(resp: HTTPResponse, read_timeout: float) -> Iterator[tuple[Envelope, Optional[str]]]:
    try:
        def _lines():
            while True:
                try:
                    line = resp.readline()
                except (socket.timeout, TimeoutError) as e:
                    raise TimeoutError("SSE read idle > %.0fs (dead stream?)" % read_timeout) from e
                if not line:
                    break
                yield line

        yield from parse_sse(_lines())
    finally:
        try:
            resp.close()
        except OSError:
            pass    # best-effort: closing a socket that already died has nothing to report
