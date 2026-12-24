"""Perf instrumentation: OFF must be free and invisible, ON must measure honestly.

Why this exists: the fps investigation closed the "low fps" question as not-a-bug
(30 idle -> 21.6 under motion -> 15 at a throw, full recovery between darts) but left the
attribution open — WHICH per-frame work costs the ~8fps during motion? The composite warp (fix B,
0.3.92) is the prime suspect because it shipped AFTER the 29.9 bench baseline and is currently
only logged, never driving. This module is how that gets measured on the real Pi instead of
guessed at.
"""
import importlib
import os

import pytest


@pytest.fixture(autouse=True)
def _perf_module_isolation():
    """`_fresh()` reloads a module whose `ON` is a MODULE-LEVEL global. Without restoring it, a
    test that turns perf ON leaves it on for every later test in the session — including the
    app's own already-imported reference. (Caught exactly that way: the endpoint test passed
    alone and failed in-file.)"""
    yield
    os.environ.pop("DT_PERF", None)
    import trainer.perf
    importlib.reload(trainer.perf)


def _fresh(monkeypatch, on: bool):
    """Re-import trainer.perf with DT_PERF set/unset — ON is read once at import, by design."""
    if on:
        monkeypatch.setenv("DT_PERF", "1")
    else:
        monkeypatch.delenv("DT_PERF", raising=False)
    import trainer.perf as perf
    importlib.reload(perf)
    return perf


def test_off_is_a_noop_and_reports_disabled(monkeypatch):
    perf = _fresh(monkeypatch, on=False)
    assert perf.ON is False
    with perf.stage("motion.cam0"):
        pass
    r = perf.report()
    assert r["enabled"] is False
    assert r["stages"] == {}          # nothing recorded, nothing to misread as "all fast"


def test_on_records_per_stage(monkeypatch):
    perf = _fresh(monkeypatch, on=True)
    assert perf.ON is True
    for _ in range(3):
        with perf.stage("motion.cam0"):
            pass
    with perf.stage("warp.cam1"):
        pass
    r = perf.report()
    assert r["enabled"] is True
    assert r["stages"]["motion.cam0"]["n"] == 3
    assert r["stages"]["warp.cam1"]["n"] == 1


def test_percentiles_and_share_are_computed_from_real_samples(monkeypatch):
    perf = _fresh(monkeypatch, on=True)
    # feed known durations directly (ms -> s) so the maths is checkable, not timing-dependent
    for ms in (10.0, 20.0, 30.0, 40.0, 100.0):
        perf.tick("slow", ms / 1000.0)
    for ms in (1.0, 1.0):
        perf.tick("fast", ms / 1000.0)
    s = perf.report()["stages"]
    assert s["slow"]["n"] == 5
    assert s["slow"]["p50_ms"] == pytest.approx(30.0, abs=0.01)
    assert s["slow"]["p95_ms"] == pytest.approx(100.0, abs=0.01)
    assert s["slow"]["total_ms"] == pytest.approx(200.0, abs=0.01)
    assert s["fast"]["total_ms"] == pytest.approx(2.0, abs=0.01)
    # share is of total measured time: slow 200 of 202ms
    assert s["slow"]["share_pct"] == pytest.approx(99.0, abs=0.5)


def test_exception_inside_a_stage_still_records_and_propagates(monkeypatch):
    perf = _fresh(monkeypatch, on=True)
    with pytest.raises(ValueError):
        with perf.stage("boom"):
            raise ValueError("x")
    assert perf.report()["stages"]["boom"]["n"] == 1   # finally-based, never loses a sample


def test_samples_are_bounded(monkeypatch):
    """A reader thread runs for hours at 30fps — the buffer must not grow without limit."""
    perf = _fresh(monkeypatch, on=True)
    for i in range(perf.MAX_SAMPLES + 500):
        perf.tick("flood", 0.001)
    st = perf.report()["stages"]["flood"]
    assert st["n"] == perf.MAX_SAMPLES          # ring buffer, oldest dropped
    assert st["total_ms"] == pytest.approx(perf.MAX_SAMPLES * 1.0, abs=1.0)


def test_reset_clears(monkeypatch):
    perf = _fresh(monkeypatch, on=True)
    perf.tick("a", 0.01)
    perf.reset()
    assert perf.report()["stages"] == {}


# --- the HTTP surface (mounted by routes/status.py) ------------------------------------------------

def test_perf_endpoint_reports_disabled_by_default(mk_client):
    """Default rig: instrumentation dormant. The endpoint must SAY so rather than return an
    empty stage list that reads like 'everything is fast'."""
    r = mk_client().get("/perf")
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is False
    assert body["stages"] == {}


def test_perf_reset_endpoint(mk_client):
    assert mk_client().post("/perf/reset").status_code == 200
