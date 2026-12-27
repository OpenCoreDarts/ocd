"""ocd-wled bridge: subscribe to the trainer event stream, drive a WLED endpoint
(a WLED-compatible service on this Pi, or any real WLED/GLEDOPTO device).

Runs forever. The trainer being DOWN is a normal state (ocd-dartswitch flips
autodarts <-> trainer), so connection failure is a quiet retry, and on every
disconnect pending revert timers are cancelled — a leftover celebration must never
fight darts-wled right after a mode switch.

Stale (replayed) events still reach the state machine so the steady color resyncs
after a reconnect, but they can never flash (state_machine.LedStateMachine).

SSE reads use a socket idle timeout (sse.stream). A hung half-open connection
after ocd-core restarts no longer leaves the bridge silent for minutes.
systemd also PartOf=ocd-core so a trainer restart restarts this unit.

The strip rests dark: some minutes after a game (idle_off.py), and as soon as the board is
switched off between games (a stop signal ends run() through SystemExit)."""
import http.client
import json
import signal
import sys
import time
import traceback
import urllib.error
import urllib.request
from typing import Any, Callable, Optional

from ocd_wled.config import Config, from_env
from ocd_wled.controller import LedController
from ocd_wled.idle_off import IdleOff
from ocd_wled.sse import stream
from ocd_wled.state_machine import LedStateMachine
from ocd_wled.zones import fetch_layout

STALE_S = 3.0
RECONNECT_S = 3.0
# Server heartbeats ~15s; idle read must be larger. On timeout, stream() raises and we reconnect.
SSE_READ_TIMEOUT_S = 45.0
# What a dead or unreachable trainer looks like. Anything else escaping consume() is a BUG in
# the state machine, and must not read as "stream down" in the journal.
_NETWORK_ERRORS = (OSError, urllib.error.URLError, http.client.HTTPException, TimeoutError)


class Resume:
    """The Last-Event-ID to reconnect with. Updated per envelope, so it survives the way a
    stream normally dies — a read timeout raised mid-iteration — not only a clean end."""
    last_id = None


def consume(envelopes, sm: LedStateMachine, resume: Resume) -> None:
    """Drain one connected stream into the state machine."""
    for envelope, sse_id in envelopes:
        if sse_id:
            resume.last_id = sse_id
        if envelope.get("type") == "bus_reset":
            sm.reset()
            continue
        stale = time.time() - float(envelope.get("ts") or 0) > STALE_S
        sm.handle(envelope, stale=stale)


def _http_get_json(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=3.0) as r:
        return json.loads(r.read().decode())


def playing(cfg: Config, get_fn: Optional[Callable[[str], Any]] = None) -> Optional[bool]:
    """Is a game open on the board? None = it cannot say, and then the light is left alone.

    A board that does not announce its pictures (`board_wake` in /status) also counts as None: it
    would start the next game's empty-board picture in the dark."""
    try:
        v = (get_fn or _http_get_json)(cfg.trainer_url + "/status")
    except (*_NETWORK_ERRORS, ValueError):
        return None
    if not isinstance(v, dict) or v.get("board_wake") is not True:
        return None
    online = v.get("online")
    if isinstance(online, dict) and online.get("bound"):
        return True
    return bool(v.get("held")) or (v.get("state") is not None and not v.get("is_over"))


def run(cfg: Config, controller=None, once=False, layout_fn=fetch_layout) -> None:
    ctl = controller or LedController(cfg.wled_url)
    sm = LedStateMachine(cfg, ctl, idle_off=IdleOff(ctl, cfg.idle_off_min, lambda: playing(cfg)))
    try:
        _serve(cfg, ctl, sm, once, layout_fn)
    except SystemExit:
        ctl.cancel_all()        # a running flash would hold the dark back until it is over
        sm.stop()
        raise


def _serve(cfg: Config, ctl: LedController, sm: LedStateMachine, once: bool, layout_fn) -> None:
    resume = Resume()
    while True:
        sm.set_layout(layout_fn(cfg))   # refreshed per connect
        try:
            print("[ocd-wled] connecting to %s/events" % cfg.trainer_url, flush=True)
            envelopes = stream(cfg.trainer_url, last_event_id=resume.last_id,
                               read_timeout=SSE_READ_TIMEOUT_S)
            print("[ocd-wled] stream open (read idle timeout %.0fs)"
                  % SSE_READ_TIMEOUT_S, flush=True)
            # Asked after the stream is open, so a game that starts now is still in it.
            sm.on_connect(playing(cfg))
            consume(envelopes, sm, resume)
            print("[ocd-wled] stream ended cleanly", flush=True)
        except _NETWORK_ERRORS as e:
            print("[ocd-wled] stream down (%s) — retry in %ds"
                  % (e, RECONNECT_S), flush=True)
        except Exception:
            # Keep driving the strip (a dead light helps nobody), but say what it was.
            print("[ocd-wled] BUG while handling events — retry in %ds\n%s"
                  % (RECONNECT_S, traceback.format_exc()), flush=True)
        ctl.cancel_all()
        sm.on_disconnect()
        if once:
            return
        time.sleep(RECONNECT_S)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    run(from_env())
