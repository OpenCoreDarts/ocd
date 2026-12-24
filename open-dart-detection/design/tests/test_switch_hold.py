"""Scenario switches must be atomic from the tab's point of view.

The vite tab polls /poll every 400ms AND gets an SSE nudge the instant the abandon
event publishes — so without a hold it reliably observes the no-game gap inside
apply_scenario (abandon → game/new), and render.ts does exactly what it should on a
real board restart: drop to the start picker and PARK. Every switch then needed a
manual tab reload.

The fix is a design-only ASGI middleware: /poll and /status responses are held while
a switch is in flight (internal requests exempt via header), so the tab's in-flight
poll lands after the new game exists — one clean repaint.
"""
from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

import design.design_server as ds


@pytest.fixture
def app(tmp_path):
    return ds.build_app(str(tmp_path))


def _slow_apply(monkeypatch, gap_s: float):
    """Make the no-game gap long and deterministic: reset (game gone), dwell, then the
    real apply. The route holds the switch flag around this whole call."""
    from design.scenarios import apply_scenario as real_apply
    from design.scenarios import reset

    def slow(client, name):
        reset(client)
        time.sleep(gap_s)
        return real_apply(client, name)

    monkeypatch.setattr(ds, "apply_scenario", slow)


def test_status_never_shows_the_no_game_gap_during_a_switch(app, monkeypatch):
    switcher = TestClient(app)
    tab = TestClient(app)                          # the vite tab stand-in — NO internal header
    switcher.post("/__design/scenario/x01-solo-mid")
    _slow_apply(monkeypatch, gap_s=0.5)

    t = threading.Thread(
        target=lambda: switcher.post("/__design/scenario/match501-2p"))
    t.start()
    time.sleep(0.1)                                # land inside the gap
    seen = []
    while t.is_alive():
        seen.append(tab.get("/status").json().get("mode"))
    t.join()

    assert seen, "no poll landed during the switch — test proved nothing"
    assert None not in seen, "a poll observed the no-game gap: the tab would park"
    assert tab.get("/status").json()["mode"] == "match501"


def test_internal_requests_bypass_the_hold(app):
    """apply_scenario itself GETs /status through TestClient — if the hold applied to
    it, every switch would deadlock into the timeout. The exemption is the header."""
    switcher = TestClient(app)
    t0 = time.monotonic()
    r = switcher.post("/__design/scenario/x01-solo-mid")
    assert r.status_code == 200
    assert time.monotonic() - t0 < ds.SWITCH_HOLD_MAX_S, "switch ran into its own hold"


def test_a_stuck_flag_cannot_wedge_the_harness(app, monkeypatch):
    """Belt: if a switch crashes in a way that leaks the flag, reads must still answer
    after the cap rather than hanging forever."""
    monkeypatch.setattr(ds, "SWITCH_HOLD_MAX_S", 0.3)
    app.state.design_switching = True
    try:
        tab = TestClient(app)
        t0 = time.monotonic()
        r = tab.get("/status")
        took = time.monotonic() - t0
        assert r.status_code == 200
        assert 0.25 <= took < 2.0, took
    finally:
        app.state.design_switching = False


def test_flag_clears_even_when_apply_raises(app, monkeypatch):
    def boom(client, name):
        raise RuntimeError("scenario exploded")

    monkeypatch.setattr(ds, "apply_scenario", boom)
    switcher = TestClient(app, raise_server_exceptions=False)
    switcher.post("/__design/scenario/x01-solo-mid")
    assert app.state.design_switching is False
