"""Geometry decides where it answered,
inside a deadline, in arm-b games only; a spread guard stands it down; every dart says which estimator
served it. Unit level: no pipeline, fake estimator."""
import json
import threading
import time

import pytest
import numpy as np

from trainer.tests.test_geom_shadow import _Est, _fake_estimate, _frames, _geometry

TIP = {"x": 0.0, "y": 130.0}          # S20 outer single
GEOM = (0.0, 103.0)                   # T20


def _mk(tmp_path, est=None, estimate_fn=None, geometry=None, enabled=True, **kw):
    from trainer.pipeline.geom_arbiter import GeomArbiter
    rows = []
    a = GeomArbiter(str(tmp_path), enabled=enabled,
                    geometry_fn=geometry or _geometry(),
                    elog=lambda t, **k: rows.append({"type": t, **k}),
                    estimate_fn=estimate_fn or (_fake_estimate(est) if est is not None else None), **kw)
    return a, rows


def _force_arm(a, arm):
    a.arm = arm


def _run(a, tip=TIP, cal_key="c1"):
    job = a.start(_frames(), _frames(), cal_key=cal_key)
    return a.finish(job, tip)


def test_disabled_does_nothing(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), enabled=False)
    assert a.on_game_start() is None
    assert a.start(_frames(), _frames()) is None
    assert a.finish(None, TIP) == (TIP, None)
    assert rows == [] and not (tmp_path / "geom_arb.json").exists()


def test_arm_a_serves_tipnet(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3))
    _force_arm(a, "a")
    served, arb = _run(a)
    assert served == TIP
    assert arb["arm"] == "a" and arb["estimator"] == "tipnet" and arb["reason"] == "holdback"
    assert arb["tipnet_mm"] == TIP


def test_arm_b_answered_serves_geometry(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3))
    _force_arm(a, "b")
    served, arb = _run(a)
    assert served == {"x": 0.0, "y": 103.0}
    assert arb["estimator"] == "geom" and arb["reason"] == "answered"
    assert arb["tipnet_mm"] == TIP and arb["geom_mm"] == served and arb["n_lines"] == 3
    r = [r for r in rows if r["type"] == "geom_arb"]
    assert len(r) == 1 and r[0]["estimator"] == "geom" and r[0]["answered"] is True
    assert a.stats["served_geom"] == 1


@pytest.mark.parametrize("est,reason", [(_Est(GEOM, 1.0, 2), "unanswered"),
                                         (_Est(GEOM, 6.0, 3), "unanswered"),
                                         (_Est(None, None, 0), "unanswered")])
def test_arm_b_unanswered_serves_tipnet(tmp_path, est, reason):
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "b")
    served, arb = _run(a)
    assert served == TIP and arb["estimator"] == "tipnet" and arb["reason"] == reason


def test_deadline_miss_serves_tipnet_and_never_waits_past_it(tmp_path):
    gate = threading.Event()
    a, rows = _mk(tmp_path, estimate_fn=_fake_estimate(_Est(GEOM, 1.0, 3), gate=gate), deadline_ms=50)
    _force_arm(a, "b")
    t0 = time.perf_counter()
    served, arb = _run(a)
    took = time.perf_counter() - t0
    gate.set()
    assert served == TIP and arb["reason"] == "timeout" and took < 0.5
    assert a.stats["timeout"] == 1


def test_estimator_error_serves_tipnet(tmp_path):
    def boom(*a, **k):
        raise RuntimeError("cam missing")
    a, rows = _mk(tmp_path, estimate_fn=boom)
    _force_arm(a, "b")
    served, arb = _run(a)
    assert served == TIP and arb["reason"] == "error"
    assert any(r["type"] == "error" and r.get("where") == "geom_arb" for r in rows)


def test_no_geometry_serves_tipnet(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), geometry=lambda: None)
    _force_arm(a, "b")
    served, arb = _run(a)
    assert served == TIP and arb["reason"] == "no_geometry"


def test_rig_frame_point_is_rotated_to_board(tmp_path):
    from model.infer import to_board_mm
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), geometry=_geometry(phi=18.0))
    _force_arm(a, "b")
    served, arb = _run(a)
    want = to_board_mm(__import__("numpy").asarray(GEOM, float), 18.0)
    assert abs(served["x"] - want[0]) < 1e-6 and abs(served["y"] - want[1]) < 1e-6


def test_guard_stands_down_on_wide_spreads_and_resets_on_calibration_change(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 7.0, 3), guard_n=10, guard_share=0.30)
    _force_arm(a, "b")
    for _ in range(10):                       # ten 3-line estimates at spread 7 fill the window
        _run(a)
    served, arb = _run(a)
    assert served == TIP and arb["reason"] == "guard" and a.stats["guard"] >= 1
    a._estimate_fn = _fake_estimate(_Est(GEOM, 1.0, 3))
    served, arb = _run(a, cal_key="c2")        # a new calibration starts a new window
    assert arb["reason"] == "answered"


def test_guard_window_counts_only_three_line_estimates(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 0.0, 2), guard_n=4, guard_share=0.30)
    _force_arm(a, "b")
    for _ in range(10):
        _run(a)
    assert len(a._guard) == 0


def test_holdback_draws_per_game_at_the_set_share_and_persists(tmp_path):
    """Rollout, not an A/B: a seeded per-game draw keeps ~holdback of games on TipNet
    so per-model field stats stay clean. The count persists, so a restart cannot re-draw a game."""
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), holdback=0.15, seed="s")
    arms = [a.on_game_start()["arm"] for _ in range(1000)]
    b, _ = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), holdback=0.15, seed="other")
    arms += [b.on_game_start()["arm"] for _ in range(1000)]
    assert abs(arms.count("a") / 2000 - 0.15) < 0.03
    (tmp_path / "x").mkdir()
    c, _ = _mk(tmp_path / "x", est=_Est(GEOM, 1.0, 3), holdback=0.15, seed="s")
    assert [c.on_game_start()["arm"] for _ in range(50)] == arms[:50]          # same seed, same draws
    st = json.loads((tmp_path / "geom_arb.json").read_text())
    assert st["games"] == 2000 and st["seed"] == "s"


def test_no_arm_before_the_first_game_is_arm_a(tmp_path):
    """A throw before any game_new (practice / resumed session) must never arbitrate unannounced."""
    calls = []
    a, rows = _mk(tmp_path, estimate_fn=_fake_estimate(_Est(GEOM, 1.0, 3), calls=calls))
    served, arb = _run(a)
    assert served == TIP and calls == [] and arb["reason"] == "off"


# --- pipeline integration -------------------------------------------------------------------------

def _app(tmp_path, monkeypatch, on, est, arm="b"):
    import trainer.params as params
    import trainer.pipeline.geom_shadow as gs
    from trainer.tests.test_geom_shadow import _app as shadow_app
    monkeypatch.setattr(params, "GEOM_ARBITRATE", on, raising=False)
    import trainer.pipeline.geom_arbiter as ga
    monkeypatch.setattr(gs, "estimate_tip", _fake_estimate(est))
    monkeypatch.setattr(ga, "estimate_arbiter", _fake_estimate(est))
    cl, pipe, mon, src = shadow_app(tmp_path, monkeypatch, 1)
    if on:
        pipe.geom_arbiter.arm = arm                       # the draw is tested above; pin it here
    return cl, pipe, mon, src


def _held(cl):
    return cl.get("/status").json().get("held", [])


def test_on_by_default_and_the_flag_off_draws_no_arm_and_writes_no_state(tmp_path, monkeypatch):
    import importlib
    import trainer.params as params
    monkeypatch.delenv("DT_GEOM_ARBITRATE", raising=False)
    importlib.reload(params)
    assert params.GEOM_ARBITRATE is True, "on everywhere, a new install too"
    monkeypatch.setenv("DT_GEOM_ARBITRATE", "0")
    importlib.reload(params)
    assert params.GEOM_ARBITRATE is False
    from trainer.tests.test_geom_shadow import _app as shadow_app, _throw
    cl, pipe, mon, src = shadow_app(tmp_path, monkeypatch, 1)
    _throw(pipe, mon)
    assert cl.get("/status").json()["geom_arb"]["enabled"] is False
    assert not (tmp_path / "geom_arb.json").exists()
    from trainer.tests.test_geom_shadow import _rows
    assert _rows(tmp_path, "geom_arb") == [] and _rows(tmp_path, "geom_arb_arm") == []


def test_game_new_draws_and_logs_the_arm(tmp_path, monkeypatch):
    from trainer.tests.test_geom_shadow import _rows
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, True, _Est(GEOM, 1.0, 3))
    rows = _rows(tmp_path, "geom_arb_arm")
    assert len(rows) == 1 and rows[0]["arm"] in ("a", "b", "c", "d")
    assert (tmp_path / "geom_arb.json").exists()


def test_arm_b_serves_geometry_and_stamps_every_sink(tmp_path, monkeypatch):
    from model.data import label_gold_masks
    from trainer.tests.test_geom_shadow import _rows, _shadow, _throw
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, True, _Est(GEOM, 1.0, 3), arm="b")
    out = _throw(pipe, mon)
    assert out.get("event") is True
    h = _held(cl)[0]
    assert h["proposed_mm"] == {"x": 0.0, "y": 103.0} and h["score"] == "T20"
    assert _shadow(pipe).drain(2.0) and _rows(tmp_path, "geom_shadow") == []     # one estimate, not two
    assert _rows(tmp_path, "geom_arb")[0]["estimator"] == "geom"
    cl.post("/visit/new")                                 # accept the visit as held: commit
    commits = _rows(tmp_path, "commit")
    assert commits and commits[0]["arb"]["estimator"] == "geom"
    assert commits[0]["arb"]["tipnet_mm"] == TIP
    labels = sorted(tmp_path.glob("**/throw-01/label.json"))
    assert labels, "no label written"
    lab = json.loads(labels[-1].read_text())
    assert lab["arb"]["estimator"] == "geom"
    # load-bearing: an accepted arbitrated dart is NOT a human tap
    human, segfix, _ = label_gold_masks(lab)
    assert human is False and segfix is False


def test_arm_a_is_todays_board_with_an_arb_stamp(tmp_path, monkeypatch):
    from trainer.tests.test_geom_shadow import _rows, _throw
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, True, _Est(GEOM, 1.0, 3), arm="a")
    _throw(pipe, mon)
    h = _held(cl)[0]
    assert h["proposed_mm"] == TIP and h["score"] == "S20"                # TipNet's dart, untouched
    # The holdback estimate lands on its own thread and fills the stamp; wait for THAT thread
    # rather than a fixed sleep (on the rig it lands long before the visit commits).
    for t in [t for t in threading.enumerate() if t.name == "geom-arb"]:
        t.join(5.0)
    cl.post("/visit/new")
    arb = _rows(tmp_path, "commit")[0]["arb"]
    assert arb["arm"] == "a" and arb["estimator"] == "tipnet" and arb["reason"] == "holdback"
    assert arb["tipnet_mm"] == TIP and arb["would_answer"] is True and arb["geom_mm"] == {"x": 0.0, "y": 103.0}


def test_pipeline_arm_b_unanswered_serves_tipnet(tmp_path, monkeypatch):
    from trainer.tests.test_geom_shadow import _throw
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, True, _Est(GEOM, 1.0, 2), arm="b")
    _throw(pipe, mon)
    assert _held(cl)[0]["proposed_mm"] == TIP


# --- automatic per-calibration radial bias (automatic with calibration; segment 0/1, not mm)

def _dart(a, cal, geom_r, true_r, n=1, deg=90.0):
    """n committed darts geometry answered at radius geom_r whose TRUE spot (accepted or tapped) is at true_r."""
    import math
    c, s_ = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    for _ in range(n):
        arb = {"arm": "b", "estimator": "geom", "reason": "answered",
               "geom_mm": {"x": geom_r * c, "y": geom_r * s_}}
        a.learn_bias(arb, {"x": true_r * c, "y": true_r * s_}, cal)


def test_segment_bias_is_the_shift_that_puts_most_darts_in_their_true_bed():
    from trainer.pipeline.geom_arbiter import segment_bias
    import numpy as np
    # 30 darts truly just OUTSIDE the treble (r 108) that geometry reads 2 mm inside it (r 106)
    # 30 darts truly INSIDE the treble (r 103) read at 101: any shift up to -6 keeps them right
    g = np.array([[0.0, 106.0]] * 30 + [[0.0, 101.0]] * 30)
    t = np.array([[0.0, 108.0]] * 30 + [[0.0, 103.0]] * 30)
    b = segment_bias(g, t)
    assert -6.0 <= b <= -1.1                         # every shift that fixes the first 30 and keeps the rest


def test_segment_bias_never_moves_without_evidence():
    from trainer.pipeline.geom_arbiter import segment_bias
    import numpy as np
    g = np.array([[0.0, 50.0]] * 40)                  # mid-bed darts: every shift in range keeps them right
    assert segment_bias(g, g) == 0.0


def test_no_bias_from_a_handful_of_darts(tmp_path):
    """A calibration's own estimate counts only from own_min() darts on (noise), and with no
    rig history there is nothing to start from: no shift."""
    from trainer.pipeline.geom_arbiter import own_min
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=50)
    _force_arm(a, "b")
    _dart(a, "c1", 106.0, 108.0, n=own_min(50) - 1)
    served, arb = _run(a, cal_key="c1")
    assert served == {"x": 0.0, "y": 103.0} and arb["bias_mm"] == 0.0 and arb["bias_source"] == "none"


def test_bias_applies_per_calibration_learns_from_accepts_too_and_persists(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=50)
    _force_arm(a, "b")
    _dart(a, "c1", 106.0, 108.0, n=25)                # tapped out of the treble
    _dart(a, "c1", 101.0, 101.0, n=25)                # accepted as served: geometry was right
    served, arb = _run(a, cal_key="c1")
    assert arb["bias_source"] == "calibration" and arb["bias_mm"] < -1.0
    assert served["y"] > 103.0 and arb["geom_mm"] == {"x": 0.0, "y": 103.0}            # raw kept, served moved OUT
    b, _ = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=50)                        # restart
    b.arm = "b"
    assert _run(b, cal_key="c1")[1]["bias_mm"] == arb["bias_mm"]


# --- a new calibration settles in softly (a recalibration that feels WORSE
# invites recalibrating again — "a recalibration loop"; start between before and after, and let
# the 200 darts be a soft reset, not a switch)

def _prior_from_c1(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=50)
    _force_arm(a, "b")
    _dart(a, "c1", 106.0, 108.0, n=60)                # the previous calibration's lesson
    return a, a.bias_status("c1")["bias_mm"]


def test_a_new_calibration_starts_at_half_a_single_earlier_calibrations_estimate(tmp_path):
    a, prior = _prior_from_c1(tmp_path)
    assert prior < -1.0
    st = a.bias_status("c2")
    assert st["source"] == "settling" and abs(st["bias_mm"] - prior / 2) <= 0.01, (st, prior)


def test_mid_bed_darts_do_not_move_the_start(tmp_path):
    """Darts that could not tell one shift from another teach nothing (the fade)."""
    a, prior = _prior_from_c1(tmp_path)
    start = a.bias_status("c2")["bias_mm"]
    _dart(a, "c2", 50.0, 50.0, n=40)
    assert a.bias_status("c2")["bias_mm"] == start


def test_informative_darts_take_over_and_cross_without_a_jump(tmp_path):
    """Its own evidence takes over in proportion to informative darts, and the step onto its own
    estimate is small (the old test only ever crossed with mid-bed darts)."""
    from trainer.pipeline.geom_arbiter import eff_full
    a, prior = _prior_from_c1(tmp_path)                # c1 taught ~-2 mm inward; c2 is right as read
    start = a.bias_status("c2")["bias_mm"]
    _dart(a, "c2", 100.0, 100.0, n=10, deg=10.0)       # near-wire trebles, geometry right
    _dart(a, "c2", 100.5, 100.5, n=10, deg=30.0)
    mid = a.bias_status("c2")["bias_mm"]
    assert abs(mid) < abs(start), (start, mid)
    steps, last = [], mid
    for i in range(eff_full(50) + 30):
        _dart(a, "c2", 99.5 + (i % 5) * 0.3, 99.5 + (i % 5) * 0.3, n=1, deg=float(i * 7 % 360))
        b = a.bias_status("c2")["bias_mm"]
        steps.append(abs(b - last))
        last = b
    assert a.bias_status("c2")["source"] == "calibration"
    assert max(steps) <= 0.6, max(steps)


def test_a_calibration_that_has_its_darts_is_unchanged(tmp_path):
    """Boards in play today keep exactly what they have."""
    a, prior = _prior_from_c1(tmp_path)
    assert a.bias_status("c1")["source"] == "calibration"


def test_only_darts_geometry_answered_teach_the_bias(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=1)
    g = {"x": 0.0, "y": 103.0}
    a.learn_bias({"arm": "b", "reason": "unanswered", "geom_mm": g}, {"x": 0.0, "y": 90.0}, "c1")
    a.learn_bias({"arm": "a", "reason": "holdback", "would_answer": False, "geom_mm": g}, {"x": 0.0, "y": 90.0}, "c1")
    a.learn_bias({"arm": "b", "reason": "answered", "geom_mm": g}, None, "c1")
    a.learn_bias(None, {"x": 0.0, "y": 90.0}, "c1")
    assert a.bias_status("c1")["n"] == 0
    a.learn_bias({"arm": "a", "reason": "holdback", "would_answer": True, "geom_mm": g}, {"x": 0.0, "y": 104.0}, "c1")
    a.learn_bias({"arm": "b", "reason": "answered", "geom_mm": g}, {"x": 0.0, "y": 104.0}, "c1")
    assert a.bias_status("c1")["n"] == 2


def test_bias_is_clamped(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=1)
    _dart(a, "c1", 60.0, 120.0, n=5)                  # a broken calibration must not fling darts across the board
    assert -6.0 <= a.bias_status("c1")["bias_mm"] <= 3.0


def test_every_committed_geometry_dart_teaches_this_calibrations_bias(tmp_path, monkeypatch):
    from trainer.tests.test_geom_shadow import _throw
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, True, _Est(GEOM, 1.0, 3), arm="b")
    pipe.st.calibration_id = "cal-test"            # an UNKNOWN calibration learns nothing
    _throw(pipe, mon)
    assert _held(cl)[0]["proposed_mm"] == {"x": 0.0, "y": 103.0}       # geometry served
    cl.post("/visit/commit")                                            # accepted as served: still a sample
    ga = pipe.geom_arbiter
    ga.bias_status(pipe.ctx.st.calibration_id if hasattr(pipe.ctx, "st") else None)
    samples = [v for vals in ga._bias["cals"].values() for v in vals]
    assert samples == [[0.0, 103.0, 0.0, 103.0]]                        # raw geometry, final point
    assert not (tmp_path / "geom_bias.json").exists()                   # saved every 10th sample, not per dart


def test_the_online_start_path_draws_an_arm_and_a_reseat_keeps_it(tmp_path, monkeypatch):
    """resume_board never drew, so both online matches ran with geometry off."""
    import numpy as np
    from trainer.games.registry import make_game
    from trainer.server import create_app

    frames = {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}
    app = create_app(str(tmp_path), capture_fn=lambda: frames, ts_fn=lambda: "1", batch_review=True)
    pipe = app.state.pipe

    class Arm:
        arm, draws = None, 0

        def on_game_start(self):
            self.draws += 1
            self.arm = "b"
            return {"arm": "b"}

    ga = pipe.geom_arbiter = Arm()
    game = make_game("match501", {"players": ["a", "b"], "legs": 1})
    pipe.resume_board(game, "online-m1")
    assert ga.draws == 1, "no arm: the board reads it as geometry off"
    pipe.resume_board(game, "online-m1")
    assert ga.draws == 1, "a re-seat of the same match keeps its arm"
    pipe.resume_board(game, "online-m2")
    assert ga.draws == 2, "a new match draws its own"


def test_a_resumed_local_game_draws_an_arm(tmp_path):
    """A clock-doubles game drawn arm b was resumed after two
    trainer restarts and ran its remaining 141 darts as "arm a, off" — resume_from_stats never
    drew, only game_new and resume_board did. After a restart the arbiter's arm is None."""
    import time
    import numpy as np
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    from trainer.stats.store import StatsStore
    from trainer.tests.test_geom_shadow import _rows

    frames = {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}
    app = create_app(str(tmp_path), capture_fn=lambda: frames, ts_fn=lambda: "1", batch_review=True)
    cl = TestClient(app)
    r = cl.post("/game/new", json={"mode": "count_up", "player": "alex", "config": {"rounds": 8}})
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    store = StatsStore(str(tmp_path))
    store.add_throw(run_id=run_id, round_idx=1, dart_in_visit=1, captured_ts=time.time(),
                    score="S20", sector=20, ring="single", x_mm=1.0, y_mm=2.0, proposed_mm=None,
                    source="model", corrected=False, late_add=False, context={})
    store.close()

    app2 = create_app(str(tmp_path), capture_fn=lambda: frames, ts_fn=lambda: "2", batch_review=True)
    pipe = app2.state.pipe

    class Arm:
        arm, draws, stats = None, 0, {}          # stats: /status reads it in the resume reply

        def on_game_start(self):
            self.draws += 1
            self.arm = "b"
            return {"arm": "b"}

    ga = pipe.geom_arbiter = Arm()
    out = TestClient(app2).post("/game/resume", json={"run_id": run_id}).json()
    assert out.get("resumed") is True, out
    assert ga.draws == 1, "a resumed game without an arm runs with geometry off"
    assert _rows(tmp_path, "geom_arb_arm"), "the draw is logged like game_new's"


def test_an_install_without_the_estimator_serves_tipnet_and_never_raises(tmp_path, monkeypatch):
    """On by default now: a slim install must score, not fall over in the decide path."""
    from trainer.pipeline import geom_arbiter as ga
    arb = ga.GeomArbiter(str(tmp_path), enabled=True, geometry_fn=lambda: ({}, {}, 0.0), elog=lambda *a, **k: None)
    arb.on_game_start()
    def boom():
        raise ImportError("no model.geometry_tip")
    monkeypatch.setattr(ga, "_resolve_estimator", boom)
    job = arb.start({}, {}, cal_key="c")
    served, stamp = arb.finish(job, {"x": 1.0, "y": 2.0})
    assert served == {"x": 1.0, "y": 2.0} and stamp["reason"] == "no_geometry"


@pytest.mark.parametrize("r,bias,want", [
    (103.0, -2.0, 105.0),     # into the treble: moves
    (160.0, -3.0, 163.0),     # into the double: moves
    (168.5, -2.0, 168.5),     # would leave the board: stays
    (171.0, -2.0, 173.0),     # already off: moves
    (5.0, -2.0, 5.0),         # bull: stays
    (15.0, -2.0, 15.0),       # 25: stays
    (20.0, -2.0, 22.0),       # past the bull: moves
])
def test_radial_shift_never_pushes_a_dart_off_the_board_or_out_of_the_bull(r, bias, want):
    from trainer.pipeline.geom_arbiter import _radial_shift
    assert _radial_shift({"x": 0.0, "y": r}, bias)["y"] == pytest.approx(want)



# --- arm c: the head's segment where geometry is silent

HEAD_T20 = {"field": 22 + 19, "name": "T20", "mass": 0.8, "second": 42 + 19, "second_mass": 0.1,
            "snapped_mm": {"x": 0.0, "y": 106.5}}
HEAD_SO20 = {"field": 42 + 19, "name": "SO20", "mass": 0.9, "second": 22 + 19, "second_mass": 0.05,
             "snapped_mm": {"x": 0.0, "y": 130.0}}


def _run_head(a, head, est_spread=9.0, tip=TIP):
    job = a.start(_frames(), _frames(), cal_key="c1")
    return a.finish(job, tip, head=head)


def test_arm_c_unanswered_serves_the_heads_field(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 9.0, 3))                 # three lines, spread 9: unanswered
    _force_arm(a, "c")
    served, arb = _run_head(a, HEAD_T20)
    assert served == {"x": 0.0, "y": 106.5}
    assert arb["label_source"] == "head" and arb["head_field"] == 41 and arb["head_name"] == "T20"
    assert arb["head_mass"] == 0.8
    assert arb["estimator"] == "tipnet" and arb["reason"] == "unanswered" and arb["tipnet_mm"] == TIP
    assert a.stats["served_head"] == 1


def test_arm_c_answered_serves_geometry_and_stamps_geom(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3))
    _force_arm(a, "c")
    served, arb = _run_head(a, HEAD_T20)
    assert served == {"x": 0.0, "y": 103.0}
    assert arb["estimator"] == "geom" and arb["label_source"] == "geom" and arb["head_field"] == 41
    assert a.stats["served_head"] == 0


def test_arm_c_without_a_head_is_arm_b(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 9.0, 3))
    _force_arm(a, "c")
    served, arb = _run_head(a, None)
    assert served == TIP and arb["label_source"] == "dot" and "head_field" not in arb


def test_arm_c_head_agreeing_with_the_dot_serves_the_raw_dot(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 9.0, 3))
    _force_arm(a, "c")
    served, arb = _run_head(a, HEAD_SO20)
    assert served is TIP or served == TIP
    assert arb["label_source"] == "dot" and arb["head_field"] == 61
    assert a.stats["head_agreed"] == 1 and a.stats["served_head"] == 0


def test_arm_c_on_a_deadline_miss_still_takes_the_head(tmp_path):
    gate = threading.Event()
    a, rows = _mk(tmp_path, estimate_fn=_fake_estimate(_Est(GEOM, 1.0, 3), gate=gate), deadline_ms=50)
    _force_arm(a, "c")
    t0 = time.perf_counter()
    served, arb = _run_head(a, HEAD_T20)
    assert time.perf_counter() - t0 < 1.0
    gate.set()
    assert arb["reason"] == "timeout" and arb["label_source"] == "head"
    assert served == {"x": 0.0, "y": 106.5}


def test_arm_c_guard_and_no_geometry_still_take_the_head(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 9.0, 3), geometry=lambda: None)
    _force_arm(a, "c")
    served, arb = _run_head(a, HEAD_T20)
    assert arb["reason"] == "no_geometry" and arb["label_source"] == "head" and served == {"x": 0.0, "y": 106.5}


def test_arm_b_ignores_the_head(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 9.0, 3))
    _force_arm(a, "b")
    served, arb = _run_head(a, HEAD_T20)
    assert served == TIP and arb["label_source"] == "dot" and arb["head_field"] == 41


def test_arms_draw_holdback_then_head_then_b_and_persist(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), holdback=0.2, head_share=0.5)
    seen = {"a": 0, "b": 0, "c": 0}
    for _ in range(2000):
        info = a.on_game_start()
        seen[info["arm"]] += 1
    assert info["head_share"] == 0.5 and info["holdback"] == 0.2
    assert abs(seen["a"] / 2000 - 0.2) < 0.03 and abs(seen["c"] / 2000 - 0.5) < 0.03
    b, _ = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), holdback=0.2, head_share=0.5)
    assert b.on_game_start()["game"] == 2000, "the game count persists across restarts"


def test_status_rates_come_from_the_counters(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3))
    assert a.status()["answer_rate"] is None and a.status()["timeout_rate"] is None
    _force_arm(a, "b")
    _run(a)
    a2, _ = _mk(tmp_path / "x", est=_Est(GEOM, 9.0, 3))
    s = a.status()
    assert s["answer_rate"] == 1.0 and s["timeout_rate"] == 0.0 and s["proposals"] == 1


def test_pipeline_arm_c_commits_the_heads_segment(tmp_path, monkeypatch):
    from model.data import label_gold_masks
    from trainer.throw_source import Proposal
    from trainer.tests.test_geom_shadow import _rows, _throw
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, True, _Est(GEOM, 9.0, 3), arm="c")
    src._p = Proposal(contact_mm=dict(TIP), source="model", raw={"head": HEAD_T20})
    out = _throw(pipe, mon)
    assert out.get("event") is True
    h = _held(cl)[0]
    assert h["proposed_mm"] == {"x": 0.0, "y": 106.5} and h["score"] == "T20"
    cl.post("/visit/new")
    commits = _rows(tmp_path, "commit")
    assert commits and commits[0]["arb"]["label_source"] == "head" and commits[0]["arb"]["arm"] == "c"
    labels = sorted(tmp_path.glob("**/throw-01/label.json"))
    lab = json.loads(labels[-1].read_text())
    assert lab["arb"]["label_source"] == "head" and lab["arb"]["tipnet_mm"] == TIP
    human, segfix, _ = label_gold_masks(lab)
    assert human is False and segfix is False
    assert cl.get("/status").json()["geom_arb"]["served_head"] == 1


def test_arm_c_stamps_the_miss_gate_beside_the_head(tmp_path, monkeypatch):
    """The verdict must be able to split 'head vs dot' from 'head vs the miss gate': the gate's
    reading rides in the stamp."""
    from trainer.throw_source import Proposal
    from trainer.tests.test_geom_shadow import _rows, _throw
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, True, _Est(GEOM, 9.0, 3), arm="c")
    src._p = Proposal(contact_mm=dict(TIP), source="model", raw={"head": HEAD_T20, "miss_mass": 0.2, "miss_gated": False})
    _throw(pipe, mon)
    cl.post("/visit/new")
    arb = _rows(tmp_path, "commit")[0]["arb"]
    assert arb["miss_gated"] is False and arb["label_source"] == "head"


# --- arm c: a doubtful MISS from the head may not move a dart off the board (head MISS at mass 0.46,
# dot at r = 88 mm served 83 mm away beyond the ring; the tap was single 14)

HEAD_MISS_DOUBTFUL = {"field": 82, "name": "MISS", "mass": 0.46, "second": 42 + 15, "second_mass": 0.3,
                      "snapped_mm": {"x": 0.0, "y": 170.5}}
HEAD_MISS_SURE = dict(HEAD_MISS_DOUBTFUL, mass=0.9, second_mass=0.05)


def test_arm_c_a_doubtful_head_miss_keeps_the_dot_on_the_board(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 9.0, 3))                 # unanswered: the head would speak
    _force_arm(a, "c")
    served, arb = _run_head(a, HEAD_MISS_DOUBTFUL)
    assert served == TIP
    assert arb["label_source"] == "dot" and arb["head_vetoed"] == "miss_low_mass"
    assert arb["head_field"] == 82 and arb["head_mass"] == 0.46          # the reading is still stamped
    assert a.stats["head_vetoed"] == 1 and a.stats["served_head"] == 0


def test_arm_c_a_sure_head_miss_still_serves_the_ring(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 9.0, 3))
    _force_arm(a, "c")
    served, arb = _run_head(a, HEAD_MISS_SURE)
    assert served == {"x": 0.0, "y": 170.5}
    assert arb["label_source"] == "head" and "head_vetoed" not in arb
    assert a.stats["served_head"] == 1 and a.stats["head_vetoed"] == 0


def test_arm_c_head_miss_floor_is_a_tunable(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 9.0, 3), head_miss_min_mass=0.95)
    _force_arm(a, "c")
    served, arb = _run_head(a, HEAD_MISS_SURE)                         # 0.9 < 0.95: vetoed
    assert served == TIP and arb["head_vetoed"] == "miss_low_mass"


# --- the three-witness shadow stamp on two-line answers:
# the served point, the model's dot and the cameras' tip-end mean averaged, each only within a gate of the served
# point. Stamped, never served: the field reads fixes against breaks off the stamps.

def test_witness_point_averages_the_witnesses_within_the_gate():
    from trainer.pipeline.geom_arbiter import witness_point
    served = {"x": 0.0, "y": 100.0}
    pt, n = witness_point(served, {"x": 3.0, "y": 100.0}, [[0.0, 103.0], [0.0, 97.0]], gate_mm=6.0)
    assert n == 3 and pt == {"x": pytest.approx(1.0), "y": pytest.approx(100.0)}
    pt, n = witness_point(served, {"x": 30.0, "y": 100.0}, [[0.0, 103.0], [0.0, 97.0]], gate_mm=6.0)
    assert n == 2 and pt == {"x": pytest.approx(0.0), "y": pytest.approx(100.0)}   # the dot is out of the gate
    pt, n = witness_point(served, None, [], gate_mm=6.0)
    assert n == 1 and pt == served


def _est_with_tip_ends(tip, spread, n_lines, tip_ends):
    from types import SimpleNamespace
    e = _Est(tip, spread, n_lines)
    e.cams = [SimpleNamespace(conf=0.8, tip_end_mm=None if t is None else np.asarray(t, float)) for t in tip_ends]
    e.answered, e.rule = True, ("three" if n_lines == 3 else "two")
    return e


def test_two_line_answer_carries_the_witness_stamp_and_serves_geometry(tmp_path):
    est = _est_with_tip_ends(GEOM, 0.0, 2, [[0.0, 106.0], [0.0, 100.0], None])
    a, rows = _mk(tmp_path, est=est, witness_gate_mm=6.0)
    _force_arm(a, "b")
    served, arb = _run_head(a, None, tip={"x": 2.0, "y": 103.0})
    assert arb["estimator"] == "geom" and arb["rule"] == "two"
    assert served == {"x": 0.0, "y": 103.0}                                # nothing new is served
    assert arb["witness_n"] == 3 and arb["witness_gate_mm"] == 6.0
    assert arb["witness_mm"]["x"] == pytest.approx(2.0 / 3.0) and arb["witness_mm"]["y"] == pytest.approx(103.0)


def test_three_line_answer_carries_no_witness_stamp(tmp_path):
    est = _est_with_tip_ends(GEOM, 1.0, 3, [[0.0, 106.0], [0.0, 100.0], [0.0, 103.0]])
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "b")
    served, arb = _run_head(a, None)
    assert arb["rule"] == "three" and "witness_mm" not in arb


# --- arm d: the cameras' tip ends as the third source. Where geometry is silent the head (arm c)
# is served only when at least one camera's tip end lands in its field; otherwise the median of the tip ends,
# unless that is a MISS for an on-board head.

def _est_tips(tip, spread, n_lines, raw_tips, confs=(0.9, 0.8, 0.7)):
    from types import SimpleNamespace
    e = _Est(tip, spread, n_lines)
    e.cams = [SimpleNamespace(conf=c, tip_end_mm=None,
                              raw_tip_end_mm=None if t is None else np.asarray(t, float))
              for c, t in zip(confs, raw_tips)]
    e.answered, e.rule = False, None
    return e


def test_arm_d_backed_head_is_served_and_stamped(tmp_path):
    # two tips in T20 (the head's field), one in SO20
    est = _est_tips(GEOM, 9.0, 3, [[0.0, 104.0], [1.0, 102.0], [0.0, 130.0]])
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "d")
    served, arb = _run_head(a, HEAD_T20)
    assert served == {"x": 0.0, "y": 106.5} and arb["label_source"] == "head"
    assert arb["tip_backed"] is True and arb["tip_n"] == 3 and len(arb["tips_mm"]) == 3
    assert a.stats["tip_backed"] == 1 and a.stats["served_tip"] == 0 and a.stats["served_head"] == 1


def test_arm_d_unbacked_head_yields_to_the_median_tip(tmp_path):
    # head says T20, every tip says SO20: the median of the tips is served
    est = _est_tips(GEOM, 9.0, 3, [[0.0, 131.0], [2.0, 129.0], [-1.0, 133.0]])
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "d")
    served, arb = _run_head(a, HEAD_T20, tip={"x": 0.0, "y": 100.0})
    assert arb["label_source"] == "tip" and arb["tip_backed"] is False
    assert served == {"x": 0.0, "y": 131.0}                           # coordinate-wise median
    assert arb["head_field"] == 41 and arb["tipnet_mm"] == {"x": 0.0, "y": 100.0}
    assert a.stats["served_tip"] == 1 and a.stats["served_head"] == 0
    assert rows[-1]["type"] == "geom_arb" and rows[-1]["label_source"] == "tip"


def test_arm_d_without_a_head_backs_the_dot_instead(tmp_path):
    est = _est_tips(GEOM, 9.0, 3, [[0.0, 131.0], [2.0, 129.0], None])
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "d")
    served, arb = _run_head(a, None)                                   # dot = TIP = SO20, backed by both tips
    assert served == TIP and arb["label_source"] == "dot" and arb["tip_backed"] is True and arb["tip_n"] == 2


def test_arm_d_a_tip_miss_never_takes_an_on_board_head_off_the_board(tmp_path):
    est = _est_tips(GEOM, 9.0, 3, [[0.0, 180.0], [0.0, 182.0], [0.0, 185.0]])
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "d")
    served, arb = _run_head(a, HEAD_T20)
    assert served == {"x": 0.0, "y": 106.5} and arb["label_source"] == "head"
    assert arb["tip_backed"] is False and arb["tip_vetoed"] == "miss"
    assert a.stats["tip_vetoed"] == 1 and a.stats["served_tip"] == 0


def test_arm_d_without_tips_is_arm_c(tmp_path):
    est = _est_tips(GEOM, 9.0, 3, [None, None, None])
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "d")
    served, arb = _run_head(a, HEAD_T20)
    assert served == {"x": 0.0, "y": 106.5} and arb["label_source"] == "head"
    assert arb["tip_backed"] is None and arb["tip_n"] == 0


def test_arm_d_on_a_deadline_miss_has_no_tips_and_takes_the_head(tmp_path):
    gate = threading.Event()
    est = _est_tips(GEOM, 9.0, 3, [[0.0, 131.0], [2.0, 129.0], [-1.0, 133.0]])
    a, rows = _mk(tmp_path, estimate_fn=_fake_estimate(est, gate=gate), deadline_ms=50)
    _force_arm(a, "d")
    served, arb = _run_head(a, HEAD_T20)
    gate.set()
    assert arb["reason"] == "timeout" and arb["label_source"] == "head" and served == {"x": 0.0, "y": 106.5}
    assert "tip_backed" not in arb or arb["tip_backed"] is None


def test_arm_d_answered_geometry_still_wins(tmp_path):
    est = _est_tips(GEOM, 1.0, 3, [[0.0, 131.0], [2.0, 129.0], [-1.0, 133.0]])
    est.answered, est.rule = True, "three"
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "d")
    served, arb = _run_head(a, HEAD_T20)
    assert served == {"x": 0.0, "y": 103.0} and arb["label_source"] == "geom" and a.stats["served_tip"] == 0


def test_arm_d_tips_are_rotated_to_the_board_and_bias_shifted(tmp_path):
    # rig frame rotated 90 deg: a rig-frame tip at (131, 0) is board (0, 131). Bias -2 mm (short) moves it OUT to 133.
    est = _est_tips(GEOM, 9.0, 3, [[131.0, 0.0], [129.0, 2.0], [133.0, -1.0]])
    a, rows = _mk(tmp_path, est=est, geometry=_geometry(phi=90.0), bias_min_n=1)
    # this calibration's bias is -2 mm (how it is learned is tested elsewhere)
    a.bias_status = lambda k: {"cal": k, "bias_mm": -2.0, "source": "calibration", "n": 5, "n_eff": 5, "n_rig": 0}
    _force_arm(a, "d")
    served, arb = _run_head(a, HEAD_T20, tip={"x": 0.0, "y": 100.0})
    assert arb["label_source"] == "tip"
    assert served["x"] == pytest.approx(0.0, abs=1e-6) and served["y"] == pytest.approx(133.0, abs=1e-6)


def test_arm_c_never_serves_the_tips(tmp_path):
    """Arm c carries the tip stamp as a shadow (tip_backed, tip_would_serve); it still serves
    the head. The served point and the served_tip counter are what separate the arms."""
    est = _est_tips(GEOM, 9.0, 3, [[0.0, 131.0], [2.0, 129.0], [-1.0, 133.0]])
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "c")
    served, arb = _run_head(a, HEAD_T20)
    assert served == {"x": 0.0, "y": 106.5} and arb["label_source"] == "head" and a.stats["served_tip"] == 0


def test_arms_draw_holdback_then_head_then_tips_then_b(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), holdback=0.2, head_share=0.3, tip_share=0.3)
    arms = [a.on_game_start()["arm"] for _ in range(400)]
    share = {k: arms.count(k) / 400 for k in "abcd"}
    assert abs(share["a"] - 0.2) < 0.08 and abs(share["c"] - 0.3) < 0.08
    assert abs(share["d"] - 0.3) < 0.08 and abs(share["b"] - 0.2) < 0.08
    assert a.on_game_start()["tip_share"] == 0.3


# --- geometry first, also when the model cannot tell ---------------

class _NoPosModel:
    """A proposal below no_position_conf: the model's vague dot rides along as evidence only."""
    source = "model"

    def __init__(self, dot={"x": 9.2, "y": 84.1}, miss_mass=0.04):
        from trainer.throw_source import Proposal
        self._p = Proposal(contact_mm=dot, source="model", confidence=0.19, no_position=True,
                           uncertain=True, raw={"miss_mass": miss_mass, "no_position": True})

    def propose(self, frames, prev=None):
        return self._p

    def geometry_for_shadow(self):
        return {0: np.eye(3), 1: np.eye(3), 2: np.eye(3)}, None, 0.0


def _nopos_app(tmp_path, monkeypatch, est, arm="c", **kw):
    import trainer.params as params
    import trainer.pipeline.geom_shadow as gs
    import trainer.pipeline.geom_arbiter as ga
    from trainer.tests.test_geom_shadow import _app as shadow_app
    monkeypatch.setattr(params, "GEOM_ARBITRATE", True, raising=False)
    monkeypatch.setattr(gs, "estimate_tip", _fake_estimate(est))
    monkeypatch.setattr(ga, "estimate_arbiter", _fake_estimate(est))
    cl, pipe, mon, src = shadow_app(tmp_path, monkeypatch, 1, source=_NoPosModel(**kw))
    pipe.geom_arbiter.arm = arm
    return cl, pipe, mon


@pytest.mark.parametrize("miss_mass", [0.04, 0.97])
def test_a_dart_the_model_cannot_place_is_scored_where_geometry_answered(tmp_path, monkeypatch, miss_mass):
    """The field dart: confidence 0.19 → no position → MISS, and geometry was never asked although it put
    the dart 2 mm from the true S20. Geometry is asked now whatever the model's miss head says."""
    from trainer.tests.test_geom_shadow import _rows, _throw
    cl, pipe, mon = _nopos_app(tmp_path, monkeypatch, _Est(GEOM, 1.0, 3), miss_mass=miss_mass)
    _throw(pipe, mon)
    h = _held(cl)[0]
    assert h["score"] == "T20" and h["proposed_mm"] == {"x": 0.0, "y": 103.0}
    took = _rows(tmp_path, "nopos_rescue")
    assert took and took[0]["took"] is True and took[0]["served"] == {"x": 0.0, "y": 103.0}
    assert _rows(tmp_path, "geom_arb")[0]["estimator"] == "geom"
    cl.post("/visit/new")
    c = _rows(tmp_path, "commit")[0]
    assert c["score"] == "T20" and c["no_position"] is False and c["arb"]["nopos_rescue"] == "geom"


def test_where_geometry_is_silent_too_the_dart_stays_a_no_position_miss(tmp_path, monkeypatch):
    """Two lines that do not answer: the model's vague dot is NEVER claimed as the dart's position."""
    from trainer.tests.test_geom_shadow import _rows, _throw
    cl, pipe, mon = _nopos_app(tmp_path, monkeypatch, _Est(GEOM, 1.0, 2))
    _throw(pipe, mon)
    cl.post("/visit/new")
    c = _rows(tmp_path, "commit")[0]
    assert c["score"] == "MISS" and c["no_position"] is True
    assert c["arb"]["nopos_rescue"] == "none"
    assert _rows(tmp_path, "nopos_rescue")[0]["took"] is False


def test_a_holdback_game_never_claims_the_vague_dot(tmp_path, monkeypatch):
    """Arm a serves TipNet's dot by design — for a no-position dart that dot is exactly what the
    rule refuses, so the dart stays a no-position MISS there."""
    from trainer.tests.test_geom_shadow import _rows, _throw
    cl, pipe, mon = _nopos_app(tmp_path, monkeypatch, _Est(GEOM, 1.0, 3), arm="a")
    _throw(pipe, mon)
    for t in [t for t in threading.enumerate() if t.name == "geom-arb"]:
        t.join(5.0)
    cl.post("/visit/new")
    c = _rows(tmp_path, "commit")[0]
    assert c["score"] == "MISS" and c["no_position"] is True


def test_the_switch_off_restores_the_old_no_position_miss(tmp_path, monkeypatch):
    import trainer.params as params
    from trainer.tests.test_geom_shadow import _rows, _throw
    monkeypatch.setattr(params, "NOPOS_GEOMETRY", False, raising=False)
    cl, pipe, mon = _nopos_app(tmp_path, monkeypatch, _Est(GEOM, 1.0, 3))
    _throw(pipe, mon)
    cl.post("/visit/new")
    c = _rows(tmp_path, "commit")[0]
    assert c["score"] == "MISS" and c["no_position"] is True and not _rows(tmp_path, "nopos_rescue")


@pytest.mark.parametrize("model", ["sure", "cannot_tell"])
def test_detect_now_asks_geometry_too(tmp_path, monkeypatch, model):
    """Detect now scored the model alone and never asked geometry, for any dart."""
    import trainer.params as params
    import trainer.pipeline.geom_shadow as gs
    import trainer.pipeline.geom_arbiter as ga
    from trainer.tests.test_geom_shadow import _GeomModel, _app as shadow_app, _rows
    est = _Est(GEOM, 1.0, 3)
    monkeypatch.setattr(params, "GEOM_ARBITRATE", True, raising=False)
    monkeypatch.setattr(gs, "estimate_tip", _fake_estimate(est))
    monkeypatch.setattr(ga, "estimate_arbiter", _fake_estimate(est))
    src = _GeomModel() if model == "sure" else _NoPosModel()
    cl, pipe, mon, _ = shadow_app(tmp_path, monkeypatch, 1, source=src)
    pipe.geom_arbiter.arm = "c"
    got = cl.post("/detect")
    assert got.status_code == 200, got.text
    h = _held(cl)
    assert h and h[0]["score"] == "T20" and h[0]["proposed_mm"] == {"x": 0.0, "y": 103.0}
    assert _rows(tmp_path, "geom_arb")[0]["estimator"] == "geom"


# --- the tip stamp is a shadow on every arm: arms a/b/c compute the same tips_mm / tip_backed as arm d
# against the arm-c candidate and stamp what arm d WOULD have done, serving nothing new. Only arm d games
# carried the stamp before, so the tips-vs-head reading had a quarter of the games to draw on.

def test_arm_c_stamps_the_tips_as_a_shadow_and_still_serves_the_head(tmp_path):
    est = _est_tips(GEOM, 9.0, 3, [[0.0, 131.0], [2.0, 129.0], [-1.0, 133.0]])   # every tip in SO20, head T20
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "c")
    served, arb = _run_head(a, HEAD_T20)                                             # dot SO20, head T20: the head
    assert served == {"x": 0.0, "y": 106.5} and arb["label_source"] == "head"      # arm c serves as before
    assert arb["tip_n"] == 3 and len(arb["tips_mm"]) == 3 and arb["tip_backed"] is False
    assert arb["tip_would_serve"] is True and "tip_served" not in arb
    assert a.stats["served_tip"] == 0 and a.stats["tip_backed"] == 0                # /status counts arm d only


def test_arm_b_shadow_is_judged_against_the_arm_c_candidate(tmp_path):
    # arm b serves the dot (SO20); the arm-c candidate is the head's T20, and the tips sit in SO20: unbacked there
    est = _est_tips(GEOM, 9.0, 3, [[0.0, 131.0], [2.0, 129.0], [-1.0, 133.0]])
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "b")
    served, arb = _run_head(a, HEAD_T20)
    assert served == TIP and arb["label_source"] == "dot"
    assert arb["head_field"] == 41 and arb["tip_backed"] is False and arb["tip_would_serve"] is True


def test_shadow_veto_is_stamped_as_would_veto(tmp_path):
    est = _est_tips(GEOM, 9.0, 3, [[0.0, 180.0], [0.0, 182.0], [0.0, 185.0]])     # tips off the board
    a, rows = _mk(tmp_path, est=est)
    _force_arm(a, "c")
    served, arb = _run_head(a, HEAD_T20)
    assert served == {"x": 0.0, "y": 106.5} and arb["tip_would_veto"] == "miss" and "tip_vetoed" not in arb
    assert a.stats["tip_vetoed"] == 0


def test_a_fresh_rig_seeds_the_draw_with_its_rig_id(tmp_path, monkeypatch):
    """The default seed of the per-game draw is the data directory's basename, the same on every
    board, so game N draws the same arm everywhere. A rig whose state is fresh seeds with
    its rig id instead; a persisted seed is never changed."""
    cl, pipe, mon, src = _app(tmp_path, monkeypatch, True, _Est(GEOM, 1.0, 3))
    assert pipe.geom_arbiter._state["seed"] == pipe.ctx.rig_id


# --- lopsided calibration carry-over ----------------------------------------------------------------

def _pt(r, deg=90.0):
    import math
    return {"x": r * math.cos(math.radians(deg)), "y": r * math.sin(math.radians(deg))}


def test_a_full_window_keeps_learning(tmp_path):
    """C1: the estimate was cached on the list's LENGTH; a list trimmed at BIAS_KEEP never changes
    length, so a full window froze until the next restart (then jumped)."""
    from trainer.pipeline.geom_arbiter import BIAS_KEEP
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=50)
    _dart(a, "c1", 106.0, 108.0, n=BIAS_KEEP)          # geometry reads 2 mm inward
    first = a.bias_status("c1")["bias_mm"]
    _dart(a, "c1", 108.0, 106.0, n=BIAS_KEEP)          # now it reads 2 mm OUTWARD
    assert a.bias_status("c1")["bias_mm"] != first, "the full window stopped listening"
    assert a.bias_status("c1")["bias_mm"] > 0


def test_an_unknown_calibration_neither_learns_nor_shifts(tmp_path):
    """C2: calibration_id None (the data-quality rule's 'unknown') was one shared bucket 'None'."""
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=5)
    _dart(a, None, 106.0, 108.0, n=50)
    st = a.bias_status(None)
    assert st["bias_mm"] == 0.0 and st["source"] == "unknown"
    assert "None" not in a._bias["cals"]


def test_the_fit_scores_the_shift_the_board_would_apply(tmp_path):
    """C3: _radial_shift leaves the bull alone and never carries an on-board point off it, but the
    fit scored every dart as if shifted — doubles near the wire dragged the trebles' shift."""
    import numpy as np
    from trainer.pipeline.geom_arbiter import segment_bias
    trebles = [([0.0, 97.0], [0.0, 100.0])] * 30        # need b <= -2.1 (97 - b >= 99.1)
    doubles = [([0.0, 167.0], [0.0, 168.0])] * 30       # unguarded these forbid b < -3
    g = np.array([d[0] for d in trebles + doubles])
    t = np.array([d[1] for d in trebles + doubles])
    b = segment_bias(g, t)
    # guarded, a shift past 170 is not applied, so the doubles stay right for every b
    assert b < -3.0, b


def test_a_sample_is_filed_under_the_calibration_it_was_thrown_under(tmp_path):
    """C4: learned under the calibration current at COMMIT; a recalibration in between misfiled it."""
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=5)
    arb = {"arm": "b", "estimator": "geom", "reason": "answered", "geom_mm": _pt(100.0), "cal": "c1"}
    a.learn_bias(arb, _pt(100.0), "c2")
    assert len(a._bias["cals"].get("c1") or []) == 1 and not a._bias["cals"].get("c2")


def _feed(a, cal, err, n=300, seed=None):
    """n treble-area darts for calibration `cal`; geometry reads err(deg) mm off the true radius.
    Seeded from the calibration name with crc32 (str hash() differs per process); `seed` overrides,
    e.g. to give two calibrations the same darts."""
    import random
    import zlib
    rnd = random.Random(zlib.crc32(str(cal).encode()) if seed is None else seed)
    for _ in range(n):
        r = rnd.gauss(103.0, 7.0)
        deg = rnd.uniform(0, 360)
        a.learn_bias({"reason": "answered", "geom_mm": _pt(r + err(deg), deg)}, _pt(r, deg), cal)


def _settled(a, cal, e, n=300):
    """An earlier calibration with a radial error of e mm (b = e is right)."""
    _feed(a, cal, lambda deg: e, n)


def test_agreeing_earlier_calibrations_hand_over_their_whole_correction(tmp_path):
    """'it's a bit stupid to lose the 200 darts adjustment, especially because
    people coming from autodarts might be used to recalibrate often'."""
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    _settled(a, "c1", -2.0)
    _settled(a, "c2", -2.1)
    st = a.bias_status("c3")
    assert abs(st["bias_mm"] - (-2.0)) <= 0.25 and st["source"] == "settling", st


def test_disagreeing_or_single_earlier_calibrations_hand_over_half(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    _settled(a, "c1", -1.0)
    _settled(a, "c2", -3.5)
    assert abs(a.bias_status("c3")["bias_mm"]) <= 1.4
    b, rows = _mk(tmp_path / "one", est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    _settled(b, "c1", -2.8)
    assert abs(b.bias_status("c2")["bias_mm"] - (-1.4)) <= 0.25


def test_the_prior_is_not_built_from_the_new_calibrations_own_darts(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    start = a.bias_status("c9")["bias_mm"]
    _settled(a, "c9", -3.0, n=150)                     # the new one, not finished
    assert a.bias_status("c9")["source"] == "settling"
    assert start == 0.0


def test_darts_that_teach_nothing_do_not_erase_the_start(tmp_path):
    """The fade: 200 mid-bed darts used to drain an inherited correction to 0 with no evidence."""
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    _settled(a, "c1", -2.0)
    _settled(a, "c2", -2.0)
    start = a.bias_status("c3")["bias_mm"]
    _dart(a, "c3", 60.0, 60.0, n=400)                  # 400 mid-bed darts: no ring evidence
    assert abs(a.bias_status("c3")["bias_mm"] - start) <= 0.05


# --- the closed loop: the board serves what bias_status says, the player accepts a right ring and
# taps a wrong one. Every case must reach the truth with real ring evidence and must not drift
# without it (settled by this simulation).

def _loop(tmp_path, true_e, earlier, aim, n=400, seed=1):
    import random
    from trainer.pipeline.geom_arbiter import _radial_shift
    from calibration.board_geometry import score_parts
    rnd = random.Random(seed)
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    for i, e in enumerate(earlier):
        _settled(a, "old%d" % i, e)
    for _ in range(n):
        deg = rnd.uniform(0, 360)
        r = rnd.gauss(103, 7) if aim == "treble" else rnd.uniform(25, 90)
        geom, true = _pt(r + true_e, deg), _pt(r, deg)
        served = _radial_shift(geom, a.bias_status("new")["bias_mm"])
        ok = score_parts(served["x"], served["y"])[0] == score_parts(true["x"], true["y"])[0]
        a.learn_bias({"reason": "answered", "geom_mm": geom}, served if ok else true, "new")
    return a.bias_status("new")["bias_mm"]


def test_loop_reaches_the_truth_when_the_old_correction_was_too_big(tmp_path):
    assert abs(_loop(tmp_path, -0.5, [-2.8], "treble") - (-0.5)) <= 0.35


def test_loop_keeps_a_correction_the_earlier_calibrations_agree_on(tmp_path):
    assert abs(_loop(tmp_path, -2.0, [-2.0, -2.0], "treble") - (-2.0)) <= 0.35


def test_loop_learns_from_scratch_on_a_new_rig(tmp_path):
    assert abs(_loop(tmp_path, -2.0, [], "treble") - (-2.0)) <= 0.35


def test_loop_mid_bed_play_keeps_the_agreed_correction(tmp_path):
    assert abs(_loop(tmp_path, -2.0, [-2.0, -2.0], "mid") - (-2.0)) <= 0.3


def _own_estimate(a, cal):
    """What this calibration's darts say on their own, through the public estimator."""
    from trainer.pipeline.geom_arbiter import segment_bias
    s = a._bias["cals"][cal]
    return segment_bias([x[:2] for x in s], [x[2:] for x in s])


def _settled_lopsided(a, cal, e_top, n=300, seed=7):
    """An earlier calibration whose error is NOT radial: the top half reads e_top mm off, the bottom
    reads right (misses at T20/T1/T5). Same seed: the same darts, the same compromise."""
    _feed(a, cal, lambda deg: e_top if 0 < deg < 180 else 0.0, n, seed=seed)


def test_agreeing_compromises_do_not_hand_over_in_full(tmp_path):
    """Calibrations that each average the same TOP-of-board error
    into one number agree with each other, and the calibration after next inherited that compromise
    in full. Only a clean fit (few informative darts left wrong at its best shift) counts as agreeing."""
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    _settled_lopsided(a, "c1", -3.5)
    _settled_lopsided(a, "c2", -3.5)
    e1, e2 = _own_estimate(a, "c1"), _own_estimate(a, "c2")
    assert abs(e1 - e2) <= 1.0                         # they DO agree on the compromise
    st = a.bias_status("c3")
    assert abs(st["bias_mm"]) <= abs((e1 + e2) / 2) * 0.5 + 0.05, (st, e1, e2)


def test_clean_agreeing_calibrations_still_hand_over_in_full(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    _settled(a, "c1", -2.0)
    _settled(a, "c2", -2.1)
    assert abs(a.bias_status("c3")["bias_mm"] - (-2.0)) <= 0.25


# --- the detector: an error that is not radial (real play: healthy calibrations
# differ by <= 1.1 mm between opposite halves, a bad one by 1.4 mm top vs bottom)

def test_a_lopsided_shape_is_reported_but_does_not_gate_the_carry_over(tmp_path):
    """The shape is a REPORT. Per calibration and resampled by session, no half-board gap on real play
    was distinguishable from chance (every p >= 0.12); the one 'lopsided' example was
    several calibrations pooled by date. Carry-over is decided by agreement and the clean fit only."""
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    for cal in ("c1", "c2"):        # a radial -2.0 mm with 1.3 mm more at the top: clean, yet lopsided
        _feed(a, cal, lambda deg: -2.0 + (-1.3 if 0 < deg < 180 else 0.0), 600, seed=7)
    assert a.bias_shape("c1")["lopsided"] is True
    e = _own_estimate(a, "c1")
    assert e <= -1.5
    assert a.bias_status("c3")["bias_mm"] == pytest.approx(e, abs=0.05)


def test_a_radial_error_is_not_called_lopsided(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    _settled(a, "c1", -2.0, n=600)
    shape = a.bias_shape("c1")
    assert shape["lopsided"] is False and shape["spread_mm"] < 1.25, shape


def test_too_few_darts_per_half_are_not_judged(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    _settled_lopsided(a, "c1", -3.0, n=60)
    assert a.bias_shape("c1")["lopsided"] is None


def test_the_shape_is_on_the_arbiters_report(tmp_path):
    """The rig report (feedback, /status) says it — never the scoring screen."""
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=200)
    _settled_lopsided(a, "c1", -3.0, n=600)
    assert a.stats["bias"]["shape"]["lopsided"] is True, a.stats["bias"]


def test_the_fit_and_the_board_apply_the_same_shift_rule():
    """The fit scores _served_r; the board serves _radial_shift. One rule, checked across the board."""
    import math
    from trainer.pipeline.geom_arbiter import _radial_shift, _served_r
    for r in (0.0, 5.0, 15.9, 16.0, 50.0, 99.0, 103.0, 107.5, 162.0, 168.0, 169.9, 170.0, 171.0, 190.0):
        for b in (-6.0, -3.0, -1.1, 0.0, 0.7, 3.0):
            served = _radial_shift(_pt(r, 33.0), b)
            assert math.hypot(served["x"], served["y"]) == pytest.approx(float(_served_r(r, b)), abs=1e-9), (r, b)


# --- a timed-out estimate is stamped when it lands (would a longer deadline place the
# no-position darts that geometry missed? Measure how long the misses really take, first)

def test_a_timed_out_estimate_is_stamped_when_it_lands_and_changes_nothing_served(tmp_path):
    gate = threading.Event()
    a, rows = _mk(tmp_path, estimate_fn=_fake_estimate(_Est(GEOM, 1.0, 3), gate=gate), deadline_ms=50)
    _force_arm(a, "b")
    served, arb = _run(a)
    assert arb["reason"] == "timeout" and served == TIP and arb.get("late_ms") is None
    gate.set()
    _wait(lambda: arb.get("late_ms") is not None)
    assert arb["reason"] == "timeout" and arb["estimator"] == "tipnet" and arb["geom_mm"] is None
    assert arb["late_ms"] >= 50 and arb["late_answered"] is True and arb["late_n_lines"] == 3
    assert arb["late_geom_mm"] is not None
    late = [r for r in rows if r["type"] == "geom_late"]
    assert len(late) == 1 and late[0]["late_ms"] == arb["late_ms"] and late[0]["late_answered"] is True
    assert late[0]["vision"] == "off" and a.status()["vision_timeouts"]["off"] == 1


def test_a_timed_out_estimate_that_fails_is_stamped_as_not_answered(tmp_path):
    gate = threading.Event()

    def slow_boom(*a, **k):
        gate.wait(2.0)
        raise RuntimeError("cam missing")
    a, rows = _mk(tmp_path, estimate_fn=slow_boom, deadline_ms=50)
    _force_arm(a, "b")
    served, arb = _run(a)
    gate.set()
    _wait(lambda: arb.get("late_ms") is not None)
    assert arb["late_answered"] is False and arb.get("late_geom_mm") is None


def _wait(cond, timeout=2.0):
    t0 = time.perf_counter()
    while not cond():
        assert time.perf_counter() - t0 < timeout, "timed out waiting"
        time.sleep(0.005)


# ---- the image reading, drawn per game (DT_GEOM_VISION_SHARE) -------------------


def test_vision_is_off_by_default_and_the_estimator_is_not_asked_for_it(tmp_path):
    """Share 0: every game reads the pictures as before, and an estimator without the keyword still runs."""
    seen = []

    def est_fn(cur, prev, Hc, Ud, cams=(0, 1, 2), blob="largest"):
        seen.append(blob)
        return _Est(GEOM, 1.0, 3)

    a, rows = _mk(tmp_path, estimate_fn=est_fn)
    g = a.on_game_start()
    assert g["vision"] == "off" and g["vision_share"] == 0.0
    _force_arm(a, "b")
    served, arb = _run(a)
    assert seen and arb["vision"] == "off" and "guided" not in arb


def test_a_guided_game_asks_the_estimator_for_it_and_stamps_it(tmp_path):
    calls = []

    def est_fn(cur, prev, Hc, Ud, cams=(0, 1, 2), blob="largest", vision="off", deadline=None, **kw):
        calls.append(vision)
        e = _Est(GEOM, 1.0, 3)
        e.guided = True
        return e

    a, rows = _mk(tmp_path, estimate_fn=est_fn, vision_share=1.0)
    assert a.on_game_start()["vision"] == "guided"
    _force_arm(a, "b")
    served, arb = _run(a)
    assert calls == ["guided"]
    assert arb["vision"] == "guided" and arb["guided"] is True and arb["estimator"] == "geom"
    assert a.status()["vision"] == "guided"


def test_the_vision_draw_is_its_own_and_leaves_the_arms_as_drawn(tmp_path):
    """The A/B on the image reading must not move any game's arm: same seed, same arms with or
    without it; about half the games guided at share 0.5."""
    a, _ = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), head_share=0.5, seed="s")
    arms_without = [a.on_game_start()["arm"] for _ in range(400)]
    (tmp_path / "x").mkdir()
    b, _ = _mk(tmp_path / "x", est=_Est(GEOM, 1.0, 3), head_share=0.5, seed="s", vision_share=0.5)
    games = [b.on_game_start() for _ in range(400)]
    assert [g["arm"] for g in games] == arms_without
    share = sum(g["vision"] == "guided" for g in games) / 400
    assert 0.4 < share < 0.6


def test_every_dart_of_a_guided_game_carries_the_reading(tmp_path):
    """Also a dart that never reached the estimator (no geometry, a tripped guard): otherwise the A/B files
    a guided game's hard darts under "off"."""
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), geometry=lambda: None, vision_share=1.0)
    a.on_game_start()
    _force_arm(a, "b")
    served, arb = _run(a)
    assert arb["reason"] == "no_geometry" and arb["vision"] == "guided"


def test_timings_and_timeouts_are_kept_per_reading(tmp_path):
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), vision_share=1.0)
    a.on_game_start()
    _force_arm(a, "b")
    _run(a)
    st = a.status()
    assert st["vision_ms_p50"]["guided"] is not None and st["vision_ms_p50"]["off"] is None
    assert st["vision_timeouts"] == {"off": 0, "guided": 0}
    st["vision_timeouts"]["guided"] = 99                     # a copy, not the live counter
    assert a.status()["vision_timeouts"]["guided"] == 0


def test_every_dart_names_the_revision_of_its_reading_and_a_tolerant_answer(tmp_path):
    """0.11.16 folds the shift-tolerant pass into "guided": the A/B must tell the two guided
    revisions apart, and a dart rescued by the second pass says so."""
    from model.geometry_tip import VISION_REV
    from trainer.pipeline import geom_arbiter
    assert geom_arbiter.VISION_REV == VISION_REV

    def est_fn(cur, prev, Hc, Ud, cams=(0, 1, 2), blob="largest", vision="off", deadline=None, **kw):
        e = _Est(GEOM, 1.0, 3)
        e.tolerant = True
        return e

    a, rows = _mk(tmp_path, estimate_fn=est_fn, vision_share=1.0, tolerant=True)
    a.on_game_start()
    _force_arm(a, "b")
    served, arb = _run(a)
    assert arb["vision_rev"] == VISION_REV and arb["tolerant"] is True
    b, _ = _mk(tmp_path / "off", estimate_fn=est_fn, vision_share=1.0) if (tmp_path / "off").mkdir() is None else (None, None)
    b.on_game_start()
    _force_arm(b, "b")
    assert _run(b)[1]["vision_rev"] == 1             # DT_GEOM_TOLERANT off (the default): revision 1


def test_a_guided_estimate_gets_the_deadline_and_a_skipped_second_pass_is_stamped(tmp_path):
    """The second pass is skipped where it could not finish by the deadline; the arbiter hands the
    estimator its deadline and stamps the skip, and a late answer says whether the pass made it."""
    seen = []

    def est_fn(cur, prev, Hc, Ud, cams=(0, 1, 2), blob="largest", vision="off", deadline=None, **kw):
        seen.append(deadline)
        e = _Est(GEOM, 1.0, 2)                  # unanswered
        e.tolerant_skipped = True
        return e

    a, rows = _mk(tmp_path, estimate_fn=est_fn, vision_share=1.0)
    a.on_game_start()
    _force_arm(a, "b")
    served, arb = _run(a)
    assert seen and seen[0] is not None and seen[0] > 0
    assert arb["tolerant_skipped"] is True and arb["reason"] == "unanswered"


def test_the_second_pass_is_off_by_default():
    from trainer import params
    assert params.GEOM_TOLERANT is False


def test_an_off_game_is_revision_1_even_with_the_second_pass_on(tmp_path):
    """The second pass runs only inside the guided reading; an off game must not claim revision 2."""
    def est_fn(cur, prev, Hc, Ud, cams=(0, 1, 2), blob="largest", **kw):
        return _Est(GEOM, 1.0, 3)

    a, _ = _mk(tmp_path, estimate_fn=est_fn, vision_share=0.0, tolerant=True)
    a.on_game_start()
    _force_arm(a, "b")
    served, arb = _run(a)
    assert arb["vision"] == "off" and arb["vision_rev"] == 1


def test_scattered_tip_ends_do_not_replace_the_head():
    """Three tip ends far apart, their median on the far side of the board,
    served in place of the head's right field. A set that does not agree with itself says nothing."""
    from trainer.pipeline.geom_arbiter import third_source
    cand = {"x": 88.0, "y": -40.0}                              # the head's field, inner single 10
    tips = [{"x": -230.12, "y": -386.3}, {"x": 84.9, "y": -43.37}, {"x": -81.78, "y": -45.81}]
    served, info = third_source(cand, tips, agree_mm=15.0)
    assert served is cand and info["tip_vetoed"] == "scattered" and info["tip_agree_n"] == 1
    assert "tip_served" not in info
    old, info_old = third_source(cand, tips)                   # without the gate: the old rule
    assert info_old.get("tip_served") is True and old["x"] < 0


def test_agreeing_tip_ends_still_replace_the_head():
    from trainer.pipeline.geom_arbiter import third_source
    cand = {"x": 0.0, "y": 103.0}                               # T20; the tips sit in the inner single
    tips = [{"x": 1.0, "y": 80.0}, {"x": -2.0, "y": 84.0}, {"x": 60.0, "y": -150.0}]
    served, info = third_source(cand, tips, agree_mm=15.0)
    assert info.get("tip_served") is True and info["tip_agree_n"] == 2 and served is not cand
    one, info1 = third_source(cand, [{"x": 1.0, "y": 80.0}], agree_mm=15.0)
    assert info1.get("tip_served") is True                      # a single end is not judged by this rule


def test_a_dart_step3_served_teaches_the_bias_from_its_raw_point(tmp_path):
    """Live Step 3 answers the dart itself: no `reason`, no `geom_mm`. Its sample is its own raw
    point (before the radial shift), filed under the calibration stamped on the record."""
    a, rows = _mk(tmp_path, est=_Est(GEOM, 1.0, 3), bias_min_n=1)
    arb = {"estimator": "step3", "cal": "c1", "step3_raw_mm": {"x": 0.0, "y": 103.0}}
    assert a.learn_bias(arb, {"x": 0.0, "y": 104.0}) is True
    assert a.bias_status("c1")["n"] == 1
    assert a.learn_bias({"estimator": "step3", "cal": "c1"}, {"x": 0.0, "y": 104.0}) is False   # no raw point
    assert a.bias_status("c1")["n"] == 1
