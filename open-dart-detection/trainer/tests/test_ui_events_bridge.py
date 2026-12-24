"""Announce-able game events must survive when the client never got the decide_once return.

When the DecisionWorker scores, the envelope (events[], bounce_candidate, …) is discarded —
the tablet only rev-gaps to /status. Without stashing those UI signals on the session and
serving them from /status, leg toasts / rich game-over / bounce hints never run.
"""
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.throw_source import Proposal
from trainer.tests.test_server_boards import _mm, _Sub, _frames


class _Model:
    source = "model"
    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 110.0}, source="model")  # D20-ish


def _client(tmp_path, **kw):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     submitter=_Sub(), throw_source=_Model(), telemetry_start=False, **kw)
    return TestClient(app), app


def test_status_carries_game_over_events_after_scoring_without_poll_envelope(tmp_path):
    """The decide_once /throw envelope is not required — /status must still expose announce events."""
    c, app = _client(tmp_path)
    # match501 start=40: first D20 wins leg 1; after bob's visit, ann's D20 is game_over (legs 2).
    c.post("/game/new", json={
        "mode": "match501", "player": "ann",
        "config": {"players": ["ann", "bob"], "legs": 2, "start": 40, "double_out": True},
    })
    c.post("/throw", json={"confirmed_mm": _mm("D20")})          # leg 1
    for _ in range(3):
        c.post("/throw", json={"confirmed_mm": _mm("S1")})        # bob
    d = c.post("/throw", json={"confirmed_mm": _mm("D20")}).json()
    assert d.get("is_over") is True
    assert any(e.get("type") == "game_over" for e in (d.get("events") or [])), d

    # The client never saw that envelope; only rev-gaps to /status.
    s = c.get("/status").json()
    assert s.get("is_over") is True
    evs = s.get("events") or []
    assert any(e.get("type") == "game_over" for e in evs), (
        "status must carry ui events for announce() after worker discard: %s" % evs)


def test_status_carries_leg_complete_events(tmp_path):
    c, app = _client(tmp_path)
    c.post("/game/new", json={
        "mode": "match501", "player": "ann",
        "config": {"players": ["ann", "bob"], "legs": 2, "start": 40, "double_out": True},
    })
    d = c.post("/throw", json={"confirmed_mm": _mm("D20")}).json()
    assert any(e.get("type") == "leg_complete" for e in (d.get("events") or [])), d

    s = c.get("/status").json()
    assert any(e.get("type") == "leg_complete" for e in (s.get("events") or [])), s.get("events")


def test_status_carries_bounce_hint_after_decide_once(tmp_path):
    """bounce_candidate lived only on the poll envelope; stash it for /status catch-up."""
    from trainer.tests.conftest import StubMonitor

    mon = StubMonitor()
    mon.last_peak = 999  # force bounce-sized peak if classify returns IGNORE
    app = create_app(str(tmp_path), capture_fn=lambda: mon.snapshot(),
                     ts_fn=lambda: "1", submitter=_Sub(), throw_source=_Model(),
                     monitor=mon, batch_review=True, telemetry_start=False)
    st = app.state.test_hooks["st"]
    from trainer.pipeline.decide import remember_ui
    # Directly publish what decide_once would have returned
    remember_ui(st, {
        "event": False, "bounce_candidate": True, "auto_bounce": False,
        "rev": st.rev, "events": [],
    })
    s = TestClient(app).get("/status").json()
    assert s.get("bounce_candidate") is True


def test_ui_events_are_tagged_with_rev(tmp_path):
    c, app = _client(tmp_path)
    c.post("/game/new", json={
        "mode": "match501", "player": "ann",
        "config": {"players": ["ann", "bob"], "legs": 2, "start": 40, "double_out": True},
    })
    c.post("/throw", json={"confirmed_mm": _mm("D20")})  # leg_complete — events stashed
    st = app.state.test_hooks["st"]
    s = c.get("/status").json()
    assert s.get("events_rev") == st.rev
    assert s.get("events")


def test_poll_ts_rev_gap_announces_status_events():
    """Client contract: rev-gap path must call announce on status.events (source pin)."""
    from pathlib import Path
    src = Path("trainer/ui/src/app/poll.ts").read_text()
    # The catch-up block must feed status events into announce — not only renderView.
    assert "announce" in src or "h.announce" in src
    # Narrower: near the rev-gap status fetch
    i = src.index("d.rev!==st.REV")
    chunk = src[i:i + 500]
    assert "events" in chunk and "announce" in chunk, chunk
