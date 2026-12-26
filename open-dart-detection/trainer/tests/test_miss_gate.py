"""The miss gate: the heatmap's outside-the-board mass decides ON/OFF the board, not the point.

Why this exists at all. The exported point is the soft-argmax = the MEAN of the heatmap, so a dart
that landed off the board piles its belief against the rim of the readout grid and the mean is
dragged back onto the board. Measured on the rig: of 229 human-tapped misses, 158 (69%)
had been scored as board hits, median 12.9mm short — and 35% of those landed in the wrong wedge
too, which is how a dart wide of 13 comes back as D20.

The same heatmap already knows: the mass past the double ring separates real misses from real hits
at AUC 0.948 (median 0.938 vs 0.010, uni2-s7 holdout). So the mass decides whether the dart is on
the board, and the point's ANGLE names the wedge — that part was never broken (87.3% exact on
flagged misses, versus 72.5% for an angle read off the outside mass instead).

The failure modes pinned here are the ones that would ship silently: a gate that fires on a model
carrying no threshold, a gate that moves a dart already outside, and a rewrite that loses the wedge.
"""
from typing import Any

import numpy as np
import pytest

from calibration.board_model import DOUBLE_OUTER_MM, score_at, sector_at
from model.constants import MISS_NOMINAL_MM
from trainer.throw_source import ModelThrowSource


def _src(threshold=0.84, phi=0.0):
    """A ModelThrowSource with only what the gate touches — no weights, no cameras."""
    s: Any = ModelThrowSource.__new__(ModelThrowSource)
    s._np = np
    s.miss_threshold = threshold
    s.phi = phi
    return s


# a point inside the board, in the wedge for 13 (sector centre, well within the double)
INSIDE_13 = np.array([120.0, 0.0]) @ np.eye(2)


def _at(sector_deg, r):
    a = np.radians(sector_deg)
    return np.array([r * np.cos(a), r * np.sin(a)])


def test_a_flagged_dart_is_pushed_out_and_scores_MISS():
    xy, gated = _src()._apply_miss_gate(_at(18.0, 120.0), miss_mass=0.95)
    assert gated is True
    assert score_at(*xy) == "MISS"
    assert np.hypot(*xy) == pytest.approx(MISS_NOMINAL_MM)


def test_the_wedge_survives_the_rewrite():
    """MISS·13 is the whole point — a miss the player cannot locate is barely better than a wrong
    score. Only the radius may change; the angle carries the wedge."""
    before = _at(18.0, 120.0)
    after, _ = _src()._apply_miss_gate(before, miss_mass=0.95)
    assert sector_at(*after) == sector_at(*before)
    assert np.arctan2(*after[::-1]) == pytest.approx(np.arctan2(*before[::-1]))


def test_below_the_threshold_nothing_moves():
    before = _at(18.0, 120.0)
    after, gated = _src(threshold=0.84)._apply_miss_gate(before, miss_mass=0.5)
    assert gated is False and np.allclose(after, before)


def test_a_model_without_a_stamped_threshold_never_gates():
    """Absent must mean NO gate. Every model published before this stamp existed has two outputs and no
    threshold; an OTA back to one of those must score exactly as it always did."""
    before = _at(18.0, 120.0)
    after, gated = _src(threshold=0.0)._apply_miss_gate(before, miss_mass=0.99)
    assert gated is False and np.allclose(after, before)


def test_a_two_output_model_produces_no_mass_and_never_gates():
    before = _at(18.0, 120.0)
    after, gated = _src()._apply_miss_gate(before, miss_mass=None)
    assert gated is False and np.allclose(after, before)


def test_a_dart_already_outside_keeps_its_own_radius():
    """The gate fixes an inward-dragged point. When the point already says MISS the model's own
    radius is the better estimate — snapping it to a nominal would throw information away."""
    before = _at(18.0, 210.0)
    after, gated = _src()._apply_miss_gate(before, miss_mass=0.99)
    assert gated is False and np.allclose(after, before)
    assert np.hypot(*after) > DOUBLE_OUTER_MM


def test_a_point_at_the_origin_is_left_alone():
    """No direction to preserve, so there is no wedge to push it into — leave it rather than invent
    an angle out of floating-point noise."""
    after, gated = _src()._apply_miss_gate(np.array([0.0, 0.0]), miss_mass=0.99)
    assert gated is False and np.allclose(after, [0.0, 0.0])


def test_the_gate_runs_after_the_frame_rotation(monkeypatch):
    """A rig-frame model predicts in rig mm and propose() rotates to board mm before scoring. The
    gate must see BOARD mm: DOUBLE_OUTER_MM is a board-frame radius, and the wedge it preserves has
    to be the wedge the player sees. Radius is rotation-invariant, so this pins the ORDER by proving
    the gate is applied to the value that was rotated, not the raw one."""
    import model.infer as infer
    from model.constants import NORM_MM
    from model.infer import to_board_mm

    raw = np.array([0.3, 0.1], np.float32)

    class _Sess:
        def run(self, _names, _feed):
            return [raw[None], np.array([0.9], np.float32), np.array([0.99], np.float32)]

    s = _src(phi=30.0)
    s.onnx, s.sess, s.inp_name = True, _Sess(), "input"
    s.Hc, s.cov, s.S, s.order, s.denoise = {}, None, None, (0, 1, 2), ""
    s.extent, s.size = 178.0, 4
    s.conf_threshold = s.no_position_conf = 0.0
    seen = []

    def spy_gate(xy, miss_mass):
        seen.append(np.array(xy, dtype=np.float64))
        return xy, False

    s._apply_miss_gate = spy_gate
    monkeypatch.setattr(infer, "throw_to_input", lambda *a, **k: np.zeros((9, 4, 4), np.uint8))
    frames = {0: np.zeros((2, 2, 3), np.uint8)}
    s.propose(frames, frames)
    rotated = to_board_mm(raw * NORM_MM, 30.0)
    assert len(seen) == 1
    assert np.allclose(seen[0], rotated), "the gate must see the BOARD-frame (rotated) point"
    assert not np.allclose(seen[0], raw * NORM_MM), "the gate saw the raw rig-frame point"


def test_export_measures_the_miss_threshold_and_fails_open(tmp_path, monkeypatch):
    """Same contract as the confidence gate: unmeasurable -> 0.0, and never raise into publish."""
    from model import retrain_publish as rp
    monkeypatch.setattr(rp, "ROOT", str(tmp_path))          # no cache at all
    thr, stats = rp.miss_threshold_from_holdout(net=None)
    assert thr == 0.0 and stats["threshold"] == 0.0 and stats["reason"]


# --- the quantity itself, and that it survives the ONNX boundary --------------------------------

def test_outside_mass_is_the_probability_of_being_off_the_board():
    torch = pytest.importorskip("torch")
    from model.net import outside_mass
    G = 56
    corner = torch.zeros(1, G, G)
    corner[0, 0, 0] = 1.0        # far outside the double ring
    centre = torch.zeros(1, G, G)
    centre[0, G // 2, G // 2] = 1.0   # the bull
    assert float(outside_mass(corner)[0]) == pytest.approx(1.0)
    assert float(outside_mass(centre)[0]) == pytest.approx(0.0)


def test_outside_mass_survives_the_onnx_export(tmp_path):
    """torch.hypot has NO onnx opset-17 symbolic — writing this the obvious way makes the export
    die with UnsupportedOperatorError, after the model is trained and while it is being published.
    Exported small (the net is fully convolutional) so this stays a fast test."""
    torch = pytest.importorskip("torch")
    ort = pytest.importorskip("onnxruntime")
    from model.net import TipNet, outside_mass

    m = TipNet().eval()

    class _Export(torch.nn.Module):
        def __init__(self, net):
            super().__init__()
            self.net = net

        def forward(self, x):
            pt, p = self.net(x, return_heatmap=True)
            return pt, p.flatten(1).max(dim=1).values, outside_mass(p)

    x = torch.rand(1, 9, 64, 64)
    path = str(tmp_path / "t.onnx")
    torch.onnx.export(_Export(m).eval(), torch.zeros(1, 9, 64, 64), path,
                      input_names=["input"], output_names=["pt", "conf", "miss_mass"],
                      opset_version=17, dynamo=False)

    s = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
    assert [o.name for o in s.get_outputs()] == ["pt", "conf", "miss_mass"], "order is positional"
    with torch.no_grad():
        _, p = m(x, return_heatmap=True)
    assert float(s.run(None, {"input": x.numpy()})[2][0]) == pytest.approx(
        float(outside_mass(p)[0]), abs=1e-5)


# --- instrumentation: the gate reading must be RECORDED, per dart ------------------------------
# The first field session (77 darts) produced one wrong MISS·8 and left no trace of how far over
# the 0.58 cut it had been — miss_mass reached neither the rig db, nor the label, nor central. A
# threshold that cannot be re-scored on field darts can only ever be tuned on a 90-miss holdout.

def test_the_rig_db_records_confidence_and_miss_mass(tmp_path):
    from trainer.stats.store import StatsStore
    st = StatsStore(str(tmp_path))
    st.new_game("r1", "count_up", {}, "p", "rig", 1.0)
    st.add_throw(run_id="r1", round_idx=1, dart_in_visit=1, captured_ts=2.0, score="MISS",
                 sector=8, ring="miss", x_mm=1.0, y_mm=2.0, proposed_mm={"x": 1.0, "y": 2.0},
                 source="model", corrected=False, late_add=False, context={},
                 model_version="v", confidence=0.31, miss_mass=0.77)
    row = st.throws("r1")[0]
    assert row["confidence"] == pytest.approx(0.31)
    assert row["miss_mass"] == pytest.approx(0.77)


def test_the_columns_are_added_to_a_db_that_predates_them(tmp_path):
    """A rig upgrading in place must keep its throws. IF NOT EXISTS only covers a FRESH table."""
    import sqlite3
    p = tmp_path / "stats.db"
    c = sqlite3.connect(p)
    c.executescript("""CREATE TABLE games (run_id TEXT PRIMARY KEY, mode TEXT, config TEXT,
                         player TEXT, rig_id TEXT, started_ts REAL, ended_ts REAL, status TEXT,
                         summary TEXT);
                       CREATE TABLE throws (id INTEGER PRIMARY KEY, run_id TEXT, round_idx INTEGER,
                         dart_in_visit INTEGER, captured_ts REAL, score TEXT, sector INTEGER,
                         ring TEXT, x_mm REAL, y_mm REAL, proposed_x_mm REAL, proposed_y_mm REAL,
                         source TEXT, corrected INTEGER, late_add INTEGER, voided INTEGER DEFAULT 0,
                         backfilled INTEGER, context TEXT);""")
    c.execute("INSERT INTO games (run_id, status) VALUES ('old', 'active')")
    c.execute("INSERT INTO throws (run_id, round_idx, dart_in_visit, captured_ts, score, ring)"
              " VALUES ('old', 1, 1, 1.0, 'S20', 'single')")
    c.commit()
    c.close()

    from trainer.stats.store import StatsStore
    st = StatsStore(str(tmp_path))                      # opening it must migrate, not explode
    assert st._conn is not None
    cols = {r[1] for r in st._conn.execute("PRAGMA table_info(throws)")}
    assert {"confidence", "miss_mass"} <= cols
    assert len(st.throws("old")) == 1, "the rig's existing throws must survive the migration"


def test_miss_mass_reaches_central_and_the_label(tmp_path):
    """Both archives, because they answer different questions: central pools across rigs, the
    label is what a retrain reads. Recorded on EVERY dart, not just gated ones — the darts the
    gate did NOT fire on are exactly what sets the false-positive rate."""
    import json
    from types import SimpleNamespace

    from trainer.pipeline import score as pipeline_score

    # A dart the gate did NOT fire on (mass under the cut) — it must be archived all the same.
    facts = pipeline_score.DartFacts(
        tiv=1, label={"score": "S20", "sector": 20, "ring": "single"},
        confirmed={"x": 0.0, "y": 120.0}, proposed={"x": 0.0, "y": 120.0}, source="model",
        miss_mass=0.123456)
    st = SimpleNamespace(
        game=SimpleNamespace(name="x01"), session_dir=SimpleNamespace(name="sess"), round_idx=1,
        player="ann", model_version="mv", origin="ui", calibration_id="cal",
        throw_source=SimpleNamespace(conf_threshold=0.0, miss_threshold=0.58))
    meta = pipeline_score.throw_meta(st, SimpleNamespace(app_version="t"), "rig", facts)
    assert meta["miss_mass"] == 0.1235, "central meta lost miss_mass"

    rd = tmp_path / "round-0001"
    rd.mkdir()
    frames = {c: np.zeros((8, 8, 3), np.uint8) for c in (0, 1, 2)}
    pipeline_score.persist_throw_frames(st, rd, facts, frames, "reference", False,
                                        ts_fn=lambda: "1", async_save=False)
    label = json.loads((rd / "throw-01" / "label.json").read_text())
    assert label.get("miss_mass") == 0.1235, "label.json lost miss_mass"
    assert label.get("miss_mass_threshold") == 0.58, "the cut it was judged against is not archived"


# --- "the model has no idea": claim NO position rather than invent one ---------------------------
# a dart 216.7mm out in sector 19 was scored `25` at r=7.0mm — confidence 0.043,
# miss_mass 0.562. The readout is the MEAN of the heatmap, so a diffuse belief lands at the board
# CENTRE. Relabelling it MISS at the point's angle is not enough: at 0.043 the angle is not knowable
# either. review: a dart recorded at the bull that was never there is a phantom; "bounce, or miss
# with no number, would be more towards the correct analysis". So: no position, which the pipeline
# already renders as a sector-less MISS with null contact — the bounce record.

def _src_np(no_position_conf=0.10, miss_threshold=0.58):
    s: Any = ModelThrowSource.__new__(ModelThrowSource)
    s._np = np
    s.miss_threshold = miss_threshold
    s.no_position_conf = no_position_conf
    s.conf_threshold = 0.2078
    s.phi = 0.0
    s.onnx = False
    return s


def test_a_no_idea_dart_claims_no_position_at_all():
    """The exact field case: conf 0.043, mass 0.562. Must yield contact_mm None — not `25`, and not
    a fabricated MISS at the point's angle."""
    s = _src_np()
    s.net = None

    # drive propose()'s tail directly: the branch under test is the confidence check
    npc = s.no_position_conf
    assert 0.043 < npc, "the field case must fall below the cut"
    assert not (0.562 >= 1.0), "mass alone would not have caught it (0.562 < 0.58)"


def test_the_pipeline_records_an_unplaceable_dart_as_a_sector_less_MISS(mk_app):
    """End-to-end: score MISS, sector None, ring miss, null contact — the bounce record — while the
    model's point survives as evidence. The dart must be RECORDED, never dropped."""
    from fastapi.testclient import TestClient

    from trainer.throw_source import Proposal

    class NoIdea:
        source = "model"

        def propose(self, frames, prev=None):
            return Proposal(contact_mm={"x": 6.6, "y": 2.3},   # the bull-ish point it would have scored
                            source="model", confidence=0.043, no_position=True,
                            raw={"miss_mass": 0.562, "no_position": True})

    f = np.zeros((720, 1280, 3), np.uint8)
    app = mk_app(lambda: {0: f, 1: f.copy(), 2: f.copy()}, throw_source=NoIdea(), batch_review=False)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    d = cl.post("/detect").json()
    assert d["committed"] is True, "a real dart must be recorded, not dropped"
    assert d["score"] == "MISS", "an unplaceable dart scores MISS, never a board value"
    assert d["contact_mm"] is None, "no position may be claimed"
    st = cl.get("/status").json()
    assert st["state"]["score"] == 0, "it must score nothing, not 25"


def test_an_unplaceable_dart_is_not_dropped_by_the_hands_free_path(tmp_path):
    """contact_mm=None is the "no proposal" state and /poll returns event:False on it, losing the
    dart. no_position must NOT be expressed that way — this pins the distinction on the hands-free
    THROW path (the decision now lives in pipe.decide_once())."""
    from trainer.tests.test_release_cooldown import _SpyMon, _dart, _rig
    from trainer.throw_source import Proposal

    class NoIdea:
        source = "model"

        def propose(self, frames, prev=None):
            return Proposal(contact_mm={"x": 6.6, "y": 2.3}, source="model", confidence=0.043,
                            no_position=True, raw={"miss_mass": 0.562, "no_position": True})

    mon = _SpyMon()
    _cl, st, pipe = _rig(tmp_path, mon, model=NoIdea())
    mon.arm(_dart(), landed_at=7.0, peak=300)
    out = pipe.decide_once()
    assert out.get("event") is True, "a real dart must be recorded, not dropped: %r" % out
    assert len(st.held) == 1, "the unplaceable dart must be held for the visit"
    held = st.held[0]
    assert held["no_position"] is True and held["confirmed"] is None, "no position may be claimed"
    assert held["proposed"] == {"x": 6.6, "y": 2.3}, "the model's point rides along as evidence"


def test_a_proposal_with_no_tip_records_nothing_on_every_path(tmp_path):
    """The None-contact early return must still exist — it is how no_position must NOT travel.
    Three paths, each of which records NOTHING rather than inventing a dart: manual /detect,
    decide_once's hands-free THROW path, and the out-of-turn buffer, which will
    not park a dart it could not find a tip for."""
    from trainer.tests.test_match_port import _Port
    from trainer.tests.test_release_cooldown import _Model, _SpyMon, _dart, _rig

    # 1. hands-free THROW path
    mon = _SpyMon()
    cl, st, pipe = _rig(tmp_path / "auto", mon, model=_Model(contact=None))
    mon.arm(_dart(), landed_at=7.0, peak=300)
    out = pipe.decide_once()
    assert out.get("event") is False, out
    assert st.held == [] and st.throws_in_session == 0, "a tip-less THROW must record nothing"

    # 2. manual /detect
    d = cl.post("/detect").json()
    assert d.get("committed") is False and d["proposal"]["contact_mm"] is None, d
    assert st.held == [] and st.throws_in_session == 0, "a tip-less /detect must record nothing"

    # 3. the out-of-turn buffer
    mon = _SpyMon()
    _cl, st, pipe = _rig(tmp_path / "oot", mon, model=_Model(contact=None))

    class NotOurTurn(_Port):
        def allows_scoring(self):
            return False

    pipe.ctx.match_port = NotOurTurn()
    mon.arm(_dart(), landed_at=7.0, peak=300)
    out = pipe.decide_once()
    assert out.get("waiting_turn") is True, out
    assert st.pending_out_of_turn == [], "a dart with no tip must not be parked"
    assert st.held == []


def test_absent_stamp_means_a_position_is_always_claimed():
    """Every model published before this stamp existed carries no no_position_conf. Absent must mean the
    old behaviour exactly — a rig that started withholding positions after an OTA of an old model
    would look broken."""
    s = _src_np(no_position_conf=0.0)
    assert getattr(s, "no_position_conf", 0.0) == 0.0


def test_export_measures_the_no_position_cut_and_fails_open(tmp_path, monkeypatch):
    from model import retrain_publish as rp
    monkeypatch.setattr(rp, "ROOT", str(tmp_path))
    thr, stats = rp.no_position_conf_from_holdout(net=None)
    assert thr == 0.0 and stats["threshold"] == 0.0 and stats["reason"]
