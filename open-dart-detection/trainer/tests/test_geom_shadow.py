"""Rig-side geometry shadow (DT_GEOM_SHADOW): ON by default since 0.9.108,
one geom_shadow row per auto proposal when on, never on the
decide path's clock, never changes a score. DT_GEOM_SHADOW=0 turns it off per rig."""
import hashlib
import importlib
import json
import threading
import time

import numpy as np
import pytest


def test_geom_shadow_flag_defaults_on_and_reads_the_env(monkeypatch):
    import trainer.params as params
    monkeypatch.delenv("DT_GEOM_SHADOW", raising=False)
    importlib.reload(params)
    assert params.GEOM_SHADOW == 1                 # default since 0.9.108
    monkeypatch.setenv("DT_GEOM_SHADOW", "0")
    importlib.reload(params)
    assert params.GEOM_SHADOW == 0                 # per-rig off switch
    monkeypatch.setenv("DT_GEOM_SHADOW", "")
    importlib.reload(params)
    assert params.GEOM_SHADOW == 1                 # an empty value is "unset", not "off"
    monkeypatch.setenv("DT_GEOM_SHADOW", "junk")
    importlib.reload(params)
    assert params.GEOM_SHADOW == 1
    monkeypatch.delenv("DT_GEOM_SHADOW", raising=False)
    importlib.reload(params)


def test_model_throw_source_exposes_its_geometry_for_the_shadow():
    from trainer.throw_source import ModelThrowSource
    src = ModelThrowSource.__new__(ModelThrowSource)          # no model load: attributes only
    src.Hc, src.Ud, src.phi = {0: np.eye(3), 1: np.eye(3), 2: np.eye(3)}, {0: None}, 122.0
    Hc, Ud, phi = src.geometry_for_shadow()
    assert Hc is src.Hc and Ud is src.Ud and phi == 122.0 and isinstance(phi, float)
    del src.Ud
    assert src.geometry_for_shadow()[1] is None                # pre-undistort calibrations


# --- helpers ------------------------------------------------------------------------------------

def _frames(n_cams=3):
    return {c: np.full((48, 64, 3), 200, np.uint8) for c in range(n_cams)}


class _Est:
    """A stand-in for model.geometry_tip.GeomEstimate with the fields the row reads."""
    def __init__(self, tip, spread, n_lines, confs=(0.9, 0.8, 0.7)):
        from types import SimpleNamespace
        self.tip_mm = None if tip is None else np.asarray(tip, float)
        self.spread_mm = spread
        self.n_lines = n_lines
        self.cams = [SimpleNamespace(conf=c) for c in confs]

    # what the arbiter's estimate adds; a test sets what it needs, unset ones stay absent
    answered: bool
    rule: str | None
    guided: bool
    tolerant: bool
    tolerant_skipped: bool


def _fake_estimate(est, calls=None, gate=None):
    def fn(cur, prev, Hc, Ud, cams=(0, 1, 2), fitter="huber", **kw):
        if calls is not None:
            calls.append(("estimate", fitter))
        if gate is not None:
            gate.wait()
        return est
    return fn


def _geometry(phi=0.0, calls=None):
    Hc = {0: np.eye(3), 1: np.eye(3), 2: np.eye(3)}
    def fn():
        if calls is not None:
            calls.append(("geometry", phi))
        return Hc, None, phi
    return fn


def _mk(level=1, est=None, geometry=_geometry(), estimate_fn=None, elog=None):
    from trainer.pipeline.geom_shadow import GeomShadow
    rows = [] if elog is None else elog
    def _elog(ev_type, **kw):
        rows.append({"type": ev_type, **kw})
    sh = GeomShadow(level=level, elog=_elog, geometry_fn=geometry,
                    estimate_fn=estimate_fn or (_fake_estimate(est) if est is not None else None),
                    nice_fn=lambda: None)
    return sh, rows


# --- the pure row ---------------------------------------------------------------------------------

def test_shadow_row_has_every_spec_field_and_answers_on_three_lines_and_spread():
    from trainer.pipeline.geom_shadow import shadow_row
    row = shadow_row(_Est((0.0, 130.0), 1.2, 3), {"x": 0.0, "y": 131.0}, 0.0, held_idx=0, ms=48.2)
    assert set(row) == {"held_idx", "fitter", "n_lines", "spread_mm", "conf", "answered", "geom_mm",
                        "model_mm", "dist_mm", "same_bed", "ms"}
    assert row["fitter"] == "huber" and row["held_idx"] == 0 and row["ms"] == 48.2
    assert row["n_lines"] == 3 and row["spread_mm"] == 1.2 and row["conf"] == [0.9, 0.8, 0.7]
    assert row["answered"] is True
    assert row["geom_mm"] == {"x": 0.0, "y": 130.0} and row["model_mm"] == {"x": 0.0, "y": 131.0}
    assert row["dist_mm"] == pytest.approx(1.0) and row["same_bed"] is True


def test_shadow_row_two_lines_at_spread_zero_is_not_answered():
    from trainer.pipeline.geom_shadow import shadow_row
    row = shadow_row(_Est((0.0, 130.0), 0.0, 2), {"x": 0.0, "y": 130.0}, 0.0, held_idx=1, ms=10.0)
    assert row["answered"] is False and row["same_bed"] is True       # agreement is still recorded
    assert row["spread_mm"] == 0.0                                      # a real zero, kept


def test_shadow_row_uses_bed_identity_not_score_parts():
    """Inner and outer single share the score string S20; bed_identity splits them, score_parts does not."""
    from calibration.board_model import bed_identity
    from calibration.board_geometry import score_parts
    from trainer.pipeline.geom_shadow import shadow_row
    outer = {"x": 0.0, "y": 130.0}
    assert score_parts(0.0, 50.0)[0] == score_parts(0.0, 130.0)[0] == "S20"
    assert bed_identity(0.0, 50.0) != bed_identity(0.0, 130.0)
    row = shadow_row(_Est((0.0, 50.0), 1.0, 3), outer, 0.0, held_idx=0, ms=1.0)
    assert row["same_bed"] is False and row["dist_mm"] == pytest.approx(80.0)


def test_shadow_row_nulls_when_either_point_is_missing():
    from trainer.pipeline.geom_shadow import shadow_row
    r1 = shadow_row(_Est(None, None, 1), {"x": 0.0, "y": 130.0}, 0.0, held_idx=0, ms=1.0)
    assert r1["geom_mm"] is None and r1["spread_mm"] is None and r1["dist_mm"] is None and r1["same_bed"] is None
    r2 = shadow_row(_Est((0.0, 130.0), 1.0, 3), None, 0.0, held_idx=-1, ms=1.0)
    assert r2["model_mm"] is None and r2["dist_mm"] is None and r2["same_bed"] is None and r2["answered"] is True


def test_shadow_row_tipless_proposal_has_null_held_idx():
    """A tip-less proposal is never held, so len(st.held) would name the NEXT dart's slot."""
    from trainer.pipeline.geom_shadow import shadow_row
    row = shadow_row(_Est((0.0, 130.0), 1.0, 3), None, 0.0, held_idx=None, ms=1.0)
    assert row["held_idx"] is None and row["model_mm"] is None


def test_shadow_row_rotates_rig_frame_to_board_mm():
    from model.infer import to_board_mm
    from trainer.pipeline.geom_shadow import shadow_row
    rig_pt = np.array([100.0, 0.0])
    row = shadow_row(_Est(rig_pt, 1.0, 3), None, 90.0, held_idx=0, ms=1.0)
    exp = to_board_mm(rig_pt, 90.0)
    assert row["geom_mm"]["x"] == pytest.approx(float(exp[0])) and row["geom_mm"]["y"] == pytest.approx(float(exp[1]))


# --- the worker -----------------------------------------------------------------------------------

def test_level_zero_creates_no_thread_writes_nothing_and_reports_disabled():
    sh, rows = _mk(level=0, est=_Est((0.0, 130.0), 1.0, 3))
    assert sh.enabled is False and sh._thread is None
    assert sh.submit(_frames(), _frames(), {"x": 0.0, "y": 130.0}, 0) is False
    assert rows == [] and sh.stats["enabled"] is False and sh.stats["n"] == 0


def test_stats_before_any_job_are_nulls():
    """Stats before any job are nulls."""
    from trainer.pipeline.geom_shadow import STATS_KEYS
    sh, _ = _mk(level=1, est=_Est((0.0, 130.0), 1.0, 3))
    assert tuple(sh.stats) == STATS_KEYS
    assert sh.stats["ms_p50"] is None and sh.stats["ms_max"] is None and sh.stats["worst_dist_mm"] is None


def test_one_submit_yields_one_row_and_counts():
    sh, rows = _mk(level=1, est=_Est((0.0, 130.0), 1.0, 3))
    assert sh.enabled and sh._thread is not None
    assert sh.submit(_frames(), _frames(), {"x": 0.0, "y": 131.0}, 2) is True
    assert sh.drain(2.0)
    assert [r["type"] for r in rows] == ["geom_shadow"]
    assert rows[0]["held_idx"] == 2 and rows[0]["same_bed"] is True and rows[0]["ms"] >= 0.0
    s = sh.stats
    assert s["n"] == 1 and s["answered"] == 1 and s["same_bed"] == 1 and s["diff_bed"] == 0
    assert s["one_none"] == 0 and s["dropped"] == 0 and s["ms_p50"] is not None and s["ms_max"] >= s["ms_p50"]
    assert s["worst_dist_mm"] == pytest.approx(1.0)


def test_counter_rules_same_diff_one_none():
    """same_bed/diff_bed only when answered AND both points; one_none = answered with exactly one point."""
    sh, rows = _mk(level=1)
    seq = [(_Est((0.0, 50.0), 1.0, 3), {"x": 0.0, "y": 130.0}),      # answered, both, different bed
           (_Est((0.0, 130.0), 1.0, 3), None),                        # answered, model None -> one_none
           (_Est((0.0, 130.0), 0.0, 2), {"x": 0.0, "y": 130.0}),      # two lines: not answered, no counter
           (_Est(None, None, 0), {"x": 0.0, "y": 130.0})]             # no lines: not answered
    for est, model in seq:
        sh._estimate_fn = _fake_estimate(est)
        sh.submit(_frames(), _frames(), model, 0)
        assert sh.drain(2.0)
    s = sh.stats
    assert s["n"] == 4 and s["answered"] == 2 and s["diff_bed"] == 1 and s["same_bed"] == 0 and s["one_none"] == 1
    assert s["worst_dist_mm"] == pytest.approx(80.0)


def test_estimator_exception_is_one_error_row_and_the_counters_still_move():
    def boom(*a, **k):
        raise RuntimeError("fitLine exploded")
    sh, rows = _mk(level=1, estimate_fn=boom)
    sh.submit(_frames(), _frames(), {"x": 0.0, "y": 130.0}, 0)
    assert sh.drain(2.0)
    assert len(rows) == 1 and rows[0]["type"] == "error" and rows[0]["where"] == "geom_shadow"
    assert "fitLine exploded" in rows[0]["err"] and sh.stats["n"] == 1
    assert sh._thread.is_alive()                                        # one bad throw does not kill the worker


def test_missing_camera_is_one_error_row():
    """A frames dict without cam 2 (dead camera) -> KeyError inside the estimator."""
    from model.geometry_tip import estimate_tip
    sh, rows = _mk(level=1, estimate_fn=estimate_tip)
    sh.submit(_frames(2), _frames(2), {"x": 0.0, "y": 130.0}, 0)
    assert sh.drain(2.0)
    assert len(rows) == 1 and rows[0]["type"] == "error" and rows[0]["where"] == "geom_shadow"


def test_no_geometry_is_resolved_per_job_and_counted():
    """The live throw source is resolved when the job is TAKEN. A source
    without geometry (manual mode, a model not yet swapped in) is a counted non-event per job, never a
    process-lifetime disable — the next source may have geometry."""
    sh, rows = _mk(level=1, est=_Est((0.0, 130.0), 1.0, 3), geometry=lambda: None)
    assert sh.enabled is True and sh._thread is not None
    assert sh.submit(_frames(), _frames(), None, 0) is True
    assert sh.drain(2.0)
    assert rows == [] and sh.stats["no_geometry"] == 1 and sh.stats["n"] == 1


def test_submit_returns_before_the_estimate_runs():
    """The decide path never waits on the shadow."""
    gate = threading.Event()
    sh, rows = _mk(level=1, estimate_fn=_fake_estimate(_Est((0.0, 130.0), 1.0, 3), gate=gate))
    t0 = time.time()
    assert sh.submit(_frames(), _frames(), {"x": 0.0, "y": 130.0}, 0) is True
    assert time.time() - t0 < 0.2 and rows == []
    gate.set()
    assert sh.drain(2.0) and len(rows) == 1


def test_depth_one_queue_replaces_the_waiting_job_and_counts_the_drop():
    """A job arriving while one is QUEUED replaces it. Three submits during
    one estimate: A runs, B waits, C replaces B -> rows for A and C, dropped == 1."""
    gate = threading.Event()
    sh, rows = _mk(level=1, estimate_fn=_fake_estimate(_Est((0.0, 130.0), 1.0, 3), gate=gate))
    sh.submit(_frames(), _frames(), {"x": 0.0, "y": 130.0}, 0)        # A: taken by the worker, blocked
    time.sleep(0.05)
    sh.submit(_frames(), _frames(), {"x": 0.0, "y": 130.0}, 1)        # B: queued
    sh.submit(_frames(), _frames(), {"x": 0.0, "y": 130.0}, 2)        # C: replaces B
    gate.set()
    assert sh.drain(3.0)
    assert sorted(r["held_idx"] for r in rows) == [0, 2] and sh.stats["dropped"] == 1 and sh.stats["n"] == 2


def test_frames_are_not_mutated_by_the_shadow():
    """The same arrays are the hold's evidence and the next throw's reference."""
    from model.geometry_tip import estimate_tip
    cur, prev = _frames(), _frames()
    for c in cur:
        cur[c][10:20, 10:40] = 20                                      # a dark blob so the estimator has work
    before = [hashlib.sha1(cur[c].tobytes()).hexdigest() for c in cur] + [hashlib.sha1(prev[c].tobytes()).hexdigest() for c in prev]
    sh, rows = _mk(level=1, estimate_fn=estimate_tip)
    sh.submit(cur, prev, {"x": 0.0, "y": 130.0}, 0)
    assert sh.drain(3.0)
    after = [hashlib.sha1(cur[c].tobytes()).hexdigest() for c in cur] + [hashlib.sha1(prev[c].tobytes()).hexdigest() for c in prev]
    assert before == after and len(rows) == 1


def test_geometry_is_read_once_per_job_at_take_time():
    """Hc/Ud/phi are snapshotted when the worker takes the job, before the
    estimate, and never re-read mid-estimate."""
    calls = []
    gate = threading.Event()
    sh, rows = _mk(level=1, geometry=_geometry(phi=0.0, calls=calls),
                   estimate_fn=_fake_estimate(_Est((0.0, 130.0), 1.0, 3), calls=calls, gate=gate))
    sh.submit(_frames(), _frames(), None, 0)
    time.sleep(0.05)
    # the fake estimator records its call BEFORE blocking on the gate, so while blocked both entries
    # exist: what matters is that geometry was read exactly once, and before the estimate began
    assert calls[0] == ("geometry", 0.0) and calls.count(("geometry", 0.0)) == 1
    gate.set()
    assert sh.drain(2.0)
    assert calls == [("geometry", 0.0), ("estimate", "huber")]          # and never re-read afterwards


def test_missing_reference_counts_as_dropped():
    """A cold-start throw with no reference is a counted non-event, not a silent skip."""
    sh, rows = _mk(level=1, est=_Est((0.0, 130.0), 1.0, 3))
    assert sh.submit(_frames(), None, {"x": 0.0, "y": 130.0}, 0) is False
    assert sh.stats["dropped"] == 1 and sh.stats["n"] == 0 and rows == []


def test_geometry_raise_still_counts_the_job():
    def bad_geometry():
        raise RuntimeError("calibration half-written")
    sh, rows = _mk(level=1, est=_Est((0.0, 130.0), 1.0, 3), geometry=bad_geometry)
    sh.submit(_frames(), _frames(), None, 0)
    assert sh.drain(2.0)
    assert sh.stats["n"] == 1 and len(rows) == 1 and rows[0]["type"] == "error"


def test_worker_is_a_daemon():
    """Shutdown must not hang on a pending shadow."""
    sh, _ = _mk(level=1, est=_Est((0.0, 130.0), 1.0, 3))
    assert sh._thread.daemon is True


# --- pipeline integration -------------------------------------------------------------------------

def _app(tmp_path, monkeypatch, level, source=None, batch_review=True):
    import trainer.params as params
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    from trainer.tests.test_speculative import _SpecMonitor, _board
    monkeypatch.setenv("DT_GEOM_SHADOW", str(level))
    monkeypatch.setattr(params, "GEOM_SHADOW", level, raising=False)
    mon = _SpecMonitor()
    src = source if source is not None else _GeomModel()
    app = create_app(str(tmp_path), capture_fn=lambda: _board(0), ts_fn=lambda: "1",
                     throw_source=src, monitor=mon, batch_review=batch_review)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    return cl, cl.app.state.test_hooks["pipe"], mon, src


def _scoring_fields(out, status):
    """What the player gets: the decide verdict and the held/committed darts' points and scores — never
    run_id, rev or timestamps (review: the identity assertion stays about the score)."""
    held = [{k: h.get(k) for k in ("proposed_mm", "confirmed_mm", "score", "source")} for h in status.get("held", [])]
    return {"event": out.get("event"), "contact_mm": out.get("contact_mm"), "held": held,
            "scoreboard": status.get("scoreboard")}


class _GeomModel:
    """The live model stand-in WITH geometry: what a real ModelThrowSource offers the shadow."""
    source = "model"

    def __init__(self, contact={"x": 0.0, "y": 130.0}, phi=0.0):
        from trainer.throw_source import Proposal
        self._p = Proposal(contact_mm=contact, source="model") if contact is not None \
            else Proposal(contact_mm=None, source="model")
        self.calls = 0
        self.phi = phi

    def propose(self, frames, prev=None):
        self.calls += 1
        return self._p

    def geometry_for_shadow(self):
        return {0: np.eye(3), 1: np.eye(3), 2: np.eye(3)}, None, self.phi


class _NoGeomModel(_GeomModel):
    geometry_for_shadow = None       # a source without the accessor (getattr -> None)


def _rows(tmp_path, kind):
    rows = []
    for p in sorted(tmp_path.glob("events-*.jsonl")):
        rows += [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    return [r for r in rows if r["type"] == kind]


def _throw(pipe, mon, n=1, key=5.0):
    """Land the n-th dart: the board must differ from the previous reference or no dart is detected."""
    from trainer.tests.test_speculative import _board
    mon.bundle = {"frames": _board(n), "flight": None, "peak": 500, "landed_at": key}
    return pipe.decide_once()


def _patch_estimator(monkeypatch, est):
    import trainer.pipeline.geom_shadow as gs
    monkeypatch.setattr(gs, "estimate_tip", _fake_estimate(est))


def _shadow(pipe):
    return pipe.geom_shadow


def test_flag_off_by_default_no_thread_no_row_status_disabled(tmp_path, monkeypatch):
    """With the flag off by default, no thread starts, no row is written, and status says disabled."""
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, 0)
    out = _throw(pipe, mon)
    assert out.get("event") is True and src.calls == 1
    assert _shadow(pipe)._thread is None and _rows(tmp_path, "geom_shadow") == []
    assert cl.get("/status").json()["geom_shadow"]["enabled"] is False


def test_flag_on_one_row_per_auto_proposal_on_the_hold_path(tmp_path, monkeypatch):
    """With the flag on, one row per auto proposal on the hold path: every field; held_idx is the slot the hold takes (0 for the first dart)."""
    _patch_estimator(monkeypatch, _Est((0.0, 130.0), 1.0, 3))
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, 1)
    out = _throw(pipe, mon)
    assert out.get("event") is True and _shadow(pipe).drain(3.0)
    rows = _rows(tmp_path, "geom_shadow")
    assert len(rows) == 1
    r = rows[0]
    assert r["held_idx"] == 0 and r["answered"] is True and r["same_bed"] is True and r["fitter"] == "huber"
    assert set(r) >= {"n_lines", "spread_mm", "conf", "geom_mm", "model_mm", "dist_mm", "ms", "ts", "type"}
    s = cl.get("/status").json()["geom_shadow"]
    assert s["enabled"] is True and s["n"] == 1 and s["answered"] == 1 and s["same_bed"] == 1


def test_flag_on_proposal_without_a_tip_still_logs_a_row(tmp_path, monkeypatch):
    """A proposal without a tip still logs a row, including when contact_mm is None (model_mm null, same_bed null)."""
    _patch_estimator(monkeypatch, _Est((0.0, 130.0), 1.0, 3))
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, 1, source=_GeomModel(contact=None))
    out = _throw(pipe, mon)
    assert out.get("event") is False                                    # today's behaviour: no tip, no hold
    assert _shadow(pipe).drain(3.0)
    r = _rows(tmp_path, "geom_shadow")[0]
    assert r["model_mm"] is None and r["same_bed"] is None and r["geom_mm"] is not None
    assert r["held_idx"] is None                                        # no hold follows a tip-less proposal


def test_decide_result_is_identical_with_the_flag_on_and_off(tmp_path, monkeypatch):
    """The shadow adds one enqueue and no branch. Compared on the scoring fields only, so a run_id or timestamp cannot fail it."""
    _patch_estimator(monkeypatch, _Est((0.0, 50.0), 1.0, 3))            # a DISAGREEING shadow
    outs = {}
    for level in (0, 1):
        d = tmp_path / ("l%d" % level)
        d.mkdir()
        cl, pipe, mon, src = _app(d, monkeypatch, level)
        out = _throw(pipe, mon)
        if level:
            assert _shadow(pipe).drain(3.0)
            assert _rows(d, "geom_shadow")[0]["same_bed"] is False
        outs[level] = _scoring_fields(out, cl.get("/status").json())
    assert outs[0] == outs[1] and outs[0]["held"][0]["proposed_mm"] == {"x": 0.0, "y": 130.0}


def test_commit_path_logs_held_idx_minus_one_and_commits_unchanged(tmp_path, monkeypatch):
    """The held_idx ternary is the only branch the shadow adds; exercise its other arm.
    batch_review=False commits the dart directly; the commit result must match the flag-off run."""
    _patch_estimator(monkeypatch, _Est((0.0, 50.0), 1.0, 3))            # disagreeing, to prove no influence
    outs = {}
    for level in (0, 1):
        d = tmp_path / ("c%d" % level)
        d.mkdir()
        cl, pipe, mon, src = _app(d, monkeypatch, level, batch_review=False)
        out = _throw(pipe, mon)
        assert out.get("event") is True and out.get("contact_mm") == {"x": 0.0, "y": 130.0}
        if level:
            assert _shadow(pipe).drain(3.0)
            assert _rows(d, "geom_shadow")[0]["held_idx"] == -1
        outs[level] = _scoring_fields(out, cl.get("/status").json())
    assert outs[0] == outs[1]


def test_decide_returns_while_the_shadow_is_still_blocked(tmp_path, monkeypatch):
    """On the decide path the gate stays closed across decide_once;
    the hold exists and no geom_shadow row exists yet; then the gate opens and the row appears. A shadow
    that ran synchronously would hang this test instead of passing it."""
    import trainer.pipeline.geom_shadow as gs
    gate = threading.Event()
    monkeypatch.setattr(gs, "estimate_tip", _fake_estimate(_Est((0.0, 130.0), 1.0, 3), gate=gate))
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, 1)
    t0 = time.time()
    out = _throw(pipe, mon)
    assert time.time() - t0 < 2.0 and out.get("event") is True
    assert len(cl.get("/status").json()["held"]) == 1                   # the hold exists
    assert _rows(tmp_path, "geom_shadow") == []                         # the shadow has not finished
    assert not _shadow(pipe).drain(0.2)                                 # ...and is still running
    gate.set()
    assert _shadow(pipe).drain(3.0) and len(_rows(tmp_path, "geom_shadow")) == 1


def test_estimator_exception_never_reaches_the_decide_result(tmp_path, monkeypatch):
    """An estimator exception never reaches the decide result."""
    import trainer.pipeline.geom_shadow as gs
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(gs, "estimate_tip", boom)
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, 1)
    out = _throw(pipe, mon)
    assert out.get("event") is True and _shadow(pipe).drain(3.0)
    errs = [r for r in _rows(tmp_path, "error") if r.get("where") == "geom_shadow"]
    assert len(errs) == 1 and _rows(tmp_path, "geom_shadow") == []
    assert len(cl.get("/status").json()["held"]) == 1                   # the dart is held as always


def test_flag_on_with_a_source_lacking_geometry_counts_and_recovers(tmp_path, monkeypatch):
    """Manual-mode start: no geometry at startup is a counted non-event
    per throw; once the OTA model swaps in (st.throw_source replaced, as context.maybe_swap_model does)
    the very next throw is shadowed."""
    _patch_estimator(monkeypatch, _Est((0.0, 130.0), 1.0, 3))
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, 1, source=_NoGeomModel())
    out = _throw(pipe, mon)
    assert out.get("event") is True and _shadow(pipe).drain(3.0)
    s = cl.get("/status").json()["geom_shadow"]
    assert s["enabled"] is True and s["no_geometry"] == 1 and s["n"] == 1
    assert _rows(tmp_path, "geom_shadow") == [] and _rows(tmp_path, "error") == []
    cl.app.state.test_hooks["st"].throw_source = _GeomModel()           # the model arrives
    _throw(pipe, mon, n=2, key=6.0)
    assert _shadow(pipe).drain(3.0)
    assert len(_rows(tmp_path, "geom_shadow")) == 1 and cl.get("/status").json()["geom_shadow"]["n"] == 2


def test_shadow_follows_a_live_model_swap(tmp_path, monkeypatch):
    """The geometry is read from the throw source that is live when the job is taken.
    After an OTA swap to a rig-frame model (phi 90) the row rotates with the NEW phi."""
    from model.infer import to_board_mm
    _patch_estimator(monkeypatch, _Est((0.0, 130.0), 1.0, 3))
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, 1)
    _throw(pipe, mon)
    assert _shadow(pipe).drain(3.0)
    assert _rows(tmp_path, "geom_shadow")[0]["geom_mm"] == {"x": 0.0, "y": 130.0}
    cl.app.state.test_hooks["st"].throw_source = _GeomModel(phi=90.0)   # maybe_swap_model's effect
    _throw(pipe, mon, n=2, key=6.0)
    assert _shadow(pipe).drain(3.0)
    exp = to_board_mm(np.array([0.0, 130.0]), 90.0)
    g = _rows(tmp_path, "geom_shadow")[1]["geom_mm"]
    assert g["x"] == pytest.approx(float(exp[0]), abs=1e-6) and g["y"] == pytest.approx(float(exp[1]), abs=1e-6)


def test_shadow_frames_are_the_holds_frames(tmp_path, monkeypatch):
    """No copy — the worker is handed the very arrays the hold stores."""
    import trainer.pipeline.geom_shadow as gs
    seen = {}
    def spy(cur, prev, Hc, Ud, cams=(0, 1, 2), fitter="huber", **kw):
        seen["cur"] = cur
        return _Est((0.0, 130.0), 1.0, 3)
    monkeypatch.setattr(gs, "estimate_tip", spy)
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, 1)
    _throw(pipe, mon)
    assert _shadow(pipe).drain(3.0)
    held = cl.app.state.test_hooks["st"].held[0]["frames"]
    assert all(seen["cur"][c] is held[c] for c in held)


# --- slim boards: the model package may be absent ----------------------------------------------------

def test_pipeline_imports_and_shadow_degrades_without_the_model_geometry_module(monkeypatch):
    """The two-board harness builds a SLIM board image whose model package is
    only __init__ + constants, and trainer.pipeline imports this module unconditionally. The estimator must
    be imported lazily, at job time: flag off → nothing is imported; flag on without the module → one error
    row per job, never a dead board."""
    import importlib
    import sys
    import trainer.pipeline.geom_shadow as gs
    monkeypatch.setitem(sys.modules, "model.geometry_tip", None)       # "No module named model.geometry_tip"
    importlib.reload(gs)                                                 # must import cleanly
    assert gs.estimate_tip is None                                       # nothing resolved at import time
    rows = []
    sh = gs.GeomShadow(level=1, elog=lambda t, **kw: rows.append({"type": t, **kw}),
                       geometry_fn=_geometry(), nice_fn=lambda: None)
    sh.submit(_frames(), _frames(), {"x": 0.0, "y": 130.0}, 0)
    assert sh.drain(2.0)
    assert len(rows) == 1 and rows[0]["type"] == "error" and "geometry_tip" in rows[0]["err"]
    assert sh.stats["n"] == 1
    monkeypatch.delitem(sys.modules, "model.geometry_tip", raising=False)
    importlib.reload(gs)                                                 # back to the real module for the rest


def _shadow_threads():
    return {t for t in threading.enumerate() if t.name == "geom-shadow" and t.is_alive()}


def test_enabled_shadow_does_not_pin_its_owner_alive():
    """CI 0.9.107 (pipeline 2939236647): with the flag defaulting ON, every test pipeline grew a
    worker thread whose target was a bound method — a strong ref to the GeomShadow, hence to the
    pipeline's elog closure, hence to the whole pipeline with its sqlite handles and session files.
    Nothing was ever collected; the suite died at CI's 1024-fd limit around 60 %. The worker must
    hold its owner weakly and exit when the owner is gone."""
    import gc
    from trainer.pipeline.geom_shadow import GeomShadow
    before = _shadow_threads()
    s = GeomShadow(level=1, elog=lambda *a, **k: None, geometry_fn=lambda: None)
    assert s.enabled and (_shadow_threads() - before)
    mine = _shadow_threads() - before
    del s
    gc.collect()
    for t in mine:
        t.join(timeout=3.0)
    assert not (mine & _shadow_threads()), "worker thread outlived its owner"
