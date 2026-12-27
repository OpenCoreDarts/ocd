"""The consume loop: stale replayed events reach the state machine flagged stale
(phase resync, no light show), bus_reset resets it, the last SSE id is kept for resume."""
import time

from ocd_wled.config import Config
from ocd_wled.controller import LedController
from ocd_wled.main import Resume, consume
from ocd_wled.state_machine import GREEN, LedStateMachine
from ocd_wled.zones import ZoneRenderer


class RecordingCtl(LedController):
    def __init__(self):
        super().__init__("http://x", post_fn=self._rec)
        self.states = []

    def _rec(self, state):
        self.states.append(state)


def _setup():
    cfg = Config()
    ctl = RecordingCtl()
    return cfg, ctl, LedStateMachine(cfg, ctl)


def _env(type_, ts=None, **data):
    return ({"id": 1, "v": 1, "type": type_, "ts": time.time() if ts is None else ts,
             "data": data}, "e-1")


def test_fresh_events_drive_leds():
    # motion_start deliberately lights NOTHING (mid-settle cues stay off)
    cfg, ctl, sm = _setup()
    consume(iter([_env("game_start"), _env("motion_start", peak=5),
                  _env("visit_full", n=3)]), sm, Resume())
    assert len(ctl.states) == 2
    assert ctl.states[0]["seg"][0]["col"][0] == GREEN


def test_stale_replay_resyncs_steady_without_flashes():
    """No light show after reconnect — but the phase converges."""
    cfg, ctl, sm = _setup()
    old = time.time() - 60
    consume(iter([_env("game_start", ts=old),
                  _env("dart_landed", ts=old, outcome="scored"),
                  _env("game_over", ts=old, winner="A")]), sm, Resume())
    # two steady applies (green, then idle) — zero flashes for the replayed moments
    assert ctl.states == [ctl.states[0], ZoneRenderer(cfg).idle()]
    assert ctl.states[0]["seg"][0]["col"][0] == GREEN


def test_bus_reset_resets_the_machine():
    cfg, ctl, sm = _setup()
    consume(iter([_env("bus_reset", reason="restart")]), sm, Resume())
    assert ctl.states == [ZoneRenderer(cfg).idle()]


def test_consume_records_the_last_id():
    cfg, ctl, sm = _setup()
    resume = Resume()
    consume(iter([_env("takeout", reason="x")]), sm, resume)
    assert resume.last_id == "e-1"


def test_the_resume_id_survives_a_stream_that_dies():
    """A stream normally ends by read timeout, raised mid-iteration. The id used to be
    returned only on a clean end, so every reconnect resent a stale Last-Event-ID."""
    cfg, ctl, sm = _setup()
    resume = Resume()

    def dying():
        yield _env("takeout", reason="x")
        raise TimeoutError("SSE read idle")
    try:
        consume(dying(), sm, resume)
    except TimeoutError:
        pass
    assert resume.last_id == "e-1"


def test_run_fetches_layout_each_connect(monkeypatch):
    """Layout refreshed per reconnect — a shim re-zoning is one presets.json
    edit + the next reconnect away."""
    from ocd_wled import main as m
    from ocd_wled.zones import Layout
    fetched = []

    def fake_stream(url, last_event_id=None, read_timeout=45.0):
        yield _env("game_start", player="ann", player_color="#ff5200")

    monkeypatch.setattr(m, "stream", fake_stream)
    cfg, ctl = Config(), RecordingCtl()

    def lay(c):
        fetched.append(c.wled_url)
        return Layout(2, 0, 1)

    m.run(cfg, controller=ctl, once=True, layout_fn=lay)
    assert fetched == [cfg.wled_url]
    assert len(ctl.states[0]["seg"]) == 2              # zoned steady reached the LEDs


def test_run_asks_the_board_on_every_connect_and_says_when_it_is_gone(monkeypatch):
    """The countdown to dark starts from what the board says, not from events missed while away."""
    from ocd_wled import main as m
    order = []
    monkeypatch.setattr(m, "stream", lambda url, last_event_id=None, read_timeout=45.0: iter([]))
    monkeypatch.setattr(m, "playing", lambda cfg: order.append("asked") or False)
    monkeypatch.setattr(m.LedStateMachine, "on_connect",
                        lambda self, playing: order.append(("connected", playing)))
    monkeypatch.setattr(m.LedStateMachine, "on_disconnect", lambda self: order.append("gone"))
    m.run(Config(), controller=RecordingCtl(), once=True, layout_fn=lambda c: None)
    assert order == ["asked", ("connected", False), "gone"]


def test_a_stop_reaches_the_strip_before_the_program_ends(monkeypatch):
    """The board software is switched off: the system asks this program to end, and the strip
    must not keep the resting colour for the rest of the night."""
    import pytest

    from ocd_wled import main as m
    from ocd_wled.zones import OFF

    def ends(url, last_event_id=None, read_timeout=45.0):
        yield _env("game_abandon", reason="end")
        raise SystemExit(0)
    monkeypatch.setattr(m, "stream", ends)
    monkeypatch.setattr(m, "playing", lambda cfg: False)
    ctl = RecordingCtl()
    with pytest.raises(SystemExit):
        m.run(Config(), controller=ctl, layout_fn=lambda c: None)
    assert ctl.states[-1] == OFF


def test_a_stop_during_the_win_rainbow_still_darkens_the_strip(monkeypatch):
    """The rainbow holds back every steady colour until it is over, and this program will not be
    there any more to show it."""
    import pytest

    from ocd_wled import main as m
    from ocd_wled.zones import OFF

    def wins_then_ends(url, last_event_id=None, read_timeout=45.0):
        yield _env("game_start")
        yield _env("game_over", winner="Ann")
        raise SystemExit(0)
    monkeypatch.setattr(m, "stream", wins_then_ends)
    monkeypatch.setattr(m, "playing", lambda cfg: False)
    ctl = RecordingCtl()
    with pytest.raises(SystemExit):
        m.run(Config(), controller=ctl, layout_fn=lambda c: None)
    assert ctl.states[-1] == OFF


def test_the_program_ends_through_the_same_door_on_a_stop_signal():
    """Run for real: a stop signal while the program waits for the board's next event."""
    import http.server
    import json
    import os
    import signal
    import subprocess
    import sys
    import threading
    from pathlib import Path

    posts = []
    lit = threading.Event()

    class Board(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            if self.path == "/status":
                self.wfile.write(json.dumps({"board_wake": True, "state": None}).encode())
            elif self.path == "/events":
                ev = {"id": 1, "v": 1, "type": "game_abandon", "ts": time.time(), "data": {}}
                self.wfile.write(b"id: e-1\ndata: %s\n\n" % json.dumps(ev).encode())
                self.wfile.flush()
                done.wait(20)
            else:
                self.wfile.write(b"{}")

        def do_POST(self):
            posts.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()
            lit.set()

        def log_message(self, format, *args):
            pass

    done = threading.Event()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Board)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    proc = subprocess.Popen([sys.executable, "-m", "ocd_wled.main"],
                            cwd=Path(__file__).resolve().parents[1],
                            env={**os.environ, "TRAINER_URL": url, "WLED_URL": url})
    try:
        assert lit.wait(15), "the bridge never lit the strip"
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(10) == 0
    finally:
        proc.kill()
        done.set()
        srv.shutdown()
    assert posts[-1] == {"on": False}, posts
