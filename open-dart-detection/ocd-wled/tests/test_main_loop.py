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
