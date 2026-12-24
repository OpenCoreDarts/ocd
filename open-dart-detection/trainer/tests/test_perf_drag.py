"""Client drag timings feed the same DT_PERF report as the server stages.

The tablet's drag meter already measures real frame deltas (rAF, so a stall shows as a big
delta) and shows "drag 120f · 3 jank · worst 84ms" in the gear pane. That number was only ever
read by a human squinting at a tablet, and never attributed to WHICH pan driver was active —
tap, crosshair, or glide — which is the thing the pan experiments were comparing.

Routing it into perf.report() puts client and server timings in one place behind one switch.
"""
import importlib

import pytest


@pytest.fixture
def perf_on(monkeypatch):
    """DT_PERF is read ONCE at import by design, so a test must reimport to flip it."""
    monkeypatch.setenv("DT_PERF", "1")
    import trainer.perf as perf
    importlib.reload(perf)
    perf.reset()
    yield perf
    monkeypatch.delenv("DT_PERF", raising=False)
    importlib.reload(perf)


def test_drag_is_recorded_per_pan_mode(perf_on):
    perf_on.record_drag("glide", frames=120, jank=3, worst_ms=84.0)
    perf_on.record_drag("glide", frames=90, jank=1, worst_ms=40.0)
    perf_on.record_drag("crosshair", frames=110, jank=9, worst_ms=133.0)
    r = perf_on.report()["drags"]
    assert r["glide"]["n"] == 2 and r["crosshair"]["n"] == 1
    assert r["glide"]["frames"] == 210 and r["glide"]["jank"] == 4
    assert r["crosshair"]["worst_ms"] == 133.0
    # the number that actually matters on a weak tablet: how often a frame stalled
    assert r["glide"]["jank_pct"] == round(4 / 210 * 100, 1)


def test_disabled_is_a_no_op_and_says_so(monkeypatch):
    monkeypatch.delenv("DT_PERF", raising=False)
    import trainer.perf as perf
    importlib.reload(perf)
    perf.reset()
    perf.record_drag("glide", frames=120, jank=3, worst_ms=84.0)
    r = perf.report()
    assert r["enabled"] is False
    assert not r.get("drags"), "recording while disabled must stay a no-op"


def test_unknown_pan_mode_is_rejected(perf_on):
    """_samples is a defaultdict; a client-supplied key must not be able to grow it without
    bound. Only the three real pan modes are accepted."""
    perf_on.record_drag("../../etc/passwd", frames=10, jank=0, worst_ms=1.0)
    perf_on.record_drag("", frames=10, jank=0, worst_ms=1.0)
    assert perf_on.report().get("drags") == {}


def test_longtask_and_inp_are_recorded(perf_on):
    """The rAF meter says a frame stalled; it cannot say why. PerformanceObserver can:
    longtask gives main-thread blocks >50ms with attribution, and INP is literally the
    tap->pixel latency that "feels laggy" means (pan.ts: if janks are ~0 and it still feels
    laggy, rendering is innocent)."""
    perf_on.record_obs("longtask", 120.0, "renderView")
    perf_on.record_obs("longtask", 60.0, "poll")
    perf_on.record_obs("inp", 240.0, "pointerdown")
    c = perf_on.report()["client"]
    assert c["longtask"]["n"] == 2 and c["longtask"]["worst_ms"] == 120.0
    assert c["inp"]["n"] == 1 and c["inp"]["worst_ms"] == 240.0
    assert "renderView" in str(c["longtask"]["top"]), "attribution must survive — it is the point"


def test_unknown_observer_kind_is_rejected(perf_on):
    perf_on.record_obs("../etc", 10.0, "x")
    assert "../etc" not in perf_on.report().get("client", {})


def test_reset_clears_client_samples_too(perf_on):
    perf_on.record_drag("glide", frames=10, jank=1, worst_ms=50.0)
    perf_on.record_obs("longtask", 99.0, "x")
    perf_on.reset()
    r = perf_on.report()
    assert not r.get("drags") and not r.get("client"), "reset must zero client samples as well"


def test_touch_to_paint_and_mid_drag_attribution_survive(perf_on):
    """Frame cadence and touch-to-paint are DIFFERENT failures: a drag can hold 0 jank while
    trailing the finger, which is what "smooth but horrible" means. A spike measured
    this exact pan technique in isolation at 3ms p50, so a big number here localises the cost to
    the app around the pan rather than the pan. `polls` is the counter that says a network
    response re-rendered mid-gesture — it existed for months, reporting only to a corner badge."""
    perf_on.record_drag("crosshair", frames=100, jank=0, worst_ms=20.0,
                        lag_p50=48.0, lag_p95=90.0, lag_worst=120.0,
                        beds=7, polls=3, idles=1)
    d = perf_on.report()["drags"]["crosshair"]
    assert d["lag_p50_ms"] == 48.0, "zero jank must not hide a laggy drag"
    assert d["lag_worst_ms"] == 120.0
    assert (d["polls"], d["beds"], d["idles"]) == (3, 7, 1)


def test_drags_without_lag_report_none_not_zero(perf_on):
    """Glide pans on the compositor, so touch-to-paint is not measurable there. Reporting 0.0
    would read as 'instant' — the most flattering possible lie. Absent must stay absent."""
    perf_on.record_drag("glide", frames=100, jank=0, worst_ms=20.0)
    assert perf_on.report()["drags"]["glide"]["lag_p50_ms"] is None


def test_endpoint_accepts_the_new_fields(mk_client):
    c = mk_client()
    r = c.post("/perf/client", json={"drags": [{
        "mode": "crosshair", "frames": 100, "jank": 2, "worst_ms": 40.0,
        "lag_p50": 48.0, "lag_p95": 90.0, "lag_worst": 120.0,
        "beds": 7, "polls": 3, "idles": 1}]})
    assert r.status_code == 200, r.text


def test_trace_covers_the_whole_gesture_including_setup_and_teardown(perf_on):
    """The old meter started AFTER fastBoard(on) and stopped BEFORE commitPan/fastBoard(off)/the
    crosshair page-sync, so a drag that stalled on touch-down and on release reported clean. The
    trace must carry those marks or it reproduces the blind spot it exists to close."""
    perf_on.record_trace("crosshair", 900.0,
                         frames=[0, 16, 5, 16, 16, 7, 32, 120, 74],     # [t, dt, lag] * 3
                         marks=[2, 7, 61.0, 800, 8, 12.0, 810, 10, 140.0],  # fastBoard/commit/sync
                         longtasks=[30, 118])
    t = perf_on.report()["traces"][0]
    assert len(t["frames"]) == 9 and len(t["marks"]) == 9
    assert t["longtasks"] == [30.0, 118.0], "a longtask overlapping the gesture must survive"
    names = perf_on.report()["mark_names"]
    assert names[7] == "fastBoard(on)" and names[10] == "xhairSync"


def test_trace_rejects_junk_and_ragged_arrays(perf_on):
    """Flat triples from a browser: a ragged tail would misalign every frame after it, and an
    unbounded list is a memory leak with extra steps."""
    perf_on.record_trace("crosshair", 100.0, frames=[0, 16, 5, 16], marks=[], longtasks=[1])
    t = perf_on.report()["traces"][0]
    assert len(t["frames"]) == 3, "ragged tail must be trimmed to whole triples"
    assert t["longtasks"] == [], "ragged pair must be trimmed"
    perf_on.record_trace("crosshair", 100.0, frames=["nope"], marks=[], longtasks=[])
    assert len(perf_on.report()["traces"]) == 1, "junk must not append"
    perf_on.record_trace("../../etc", 100.0, frames=[0, 1, 2], marks=[], longtasks=[])
    assert len(perf_on.report()["traces"]) == 1, "unknown mode must not append"


def test_reset_clears_traces(perf_on):
    perf_on.record_trace("crosshair", 100.0, frames=[0, 16, 5], marks=[], longtasks=[])
    perf_on.reset()
    assert not perf_on.report().get("traces")


def test_endpoint_accepts_a_trace(mk_client):
    c = mk_client()
    r = c.post("/perf/client", json={"traces": [{
        "mode": "crosshair", "dur_ms": 900.0,
        "frames": [0, 16, 5], "marks": [800, 8, 12.0], "longtasks": [30, 118]}]})
    assert r.status_code == 200, r.text


def test_endpoint_wrong_shapes_still_answer_200(mk_client):
    c = mk_client()
    r = c.post("/perf/client", json={"drags": [1]})
    assert r.status_code == 200, r.text
    r = c.post("/perf/client", json={"drags": "nope", "traces": [1], "obs": {"kind": "inp"}})
    assert r.status_code == 200, r.text
    r = c.post("/perf/client", json=[1])
    assert r.status_code == 200, r.text
    r = c.post("/perf/client", content=b"{", headers={"Content-Type": "application/json"})
    assert r.status_code == 200, r.text


def test_endpoint_accepts_a_batch_of_both(mk_client):
    c = mk_client()
    r = c.post("/perf/client", json={
        "drags": [{"mode": "glide", "frames": 120, "jank": 3, "worst_ms": 84.0}],
        "obs": [{"kind": "longtask", "ms": 120.0, "name": "renderView"},
                {"kind": "inp", "ms": 240.0, "name": "pointerdown"}]})
    assert r.status_code == 200, r.text
    assert "enabled" in r.json()
