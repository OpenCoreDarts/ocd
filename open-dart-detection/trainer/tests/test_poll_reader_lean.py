"""When the decision worker is running, /poll is a reader and must stay LEAN.

Quiet ticks must not include `held` — the UI treats held!==undefined as "a dart just
landed" and calls zoomReset(), which undoes a crosshair zoom within one poll interval
(0.7.58 field regression).
"""
from trainer.central_client import NullCentral


def test_reader_poll_is_lean_when_worker_is_attached(mk_client, tmp_path):
    from trainer.tests.conftest import StubMonitor
    from fastapi.testclient import TestClient
    from trainer.server import create_app

    class _Sub(NullCentral):
        configured = True               # stands in for a real central
        def pending(self): return 0
        def post_throw(self, *a, **k): pass
        def post_calibration(self, *a, **k): pass
        def post_game(self, *a, **k): pass
        def post_feedback(self, *a, **k): pass
        def post_events(self, *a, **k): pass
        def post_health(self, *a, **k): pass
        def close(self): pass

    mon = StubMonitor()
    app = create_app(str(tmp_path), capture_fn=lambda: mon.snapshot(),
                     ts_fn=lambda: "1", submitter=_Sub(), monitor=mon, batch_review=True)
    # Attach a dummy worker the same way __main__ does — presence is the switch.
    app.state.ctx.decision_worker = object()
    st = app.state.test_hooks["st"]
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "lean",
                               "config": {"players": ["lean"], "rounds": 3}})
    # Fake a held dart so a full game_view WOULD include held if we spread it.
    st.held = [{"confirmed": {"x": 0, "y": 50}, "proposed": {"x": 0, "y": 50},
                "source": "model", "confidence": 1.0}]
    st.throw_in_visit = 0
    r = cl.get("/poll").json()
    assert r.get("event") is False
    assert "rev" in r
    assert "held" not in r, (
        "reader quiet-tick must not carry held — that triggers zoomReset on every poll: %s" % r.keys())
