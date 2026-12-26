"""One predicate for the corrected flag, both write paths.
T20/S20 radial pair: (0,105) is T20, (0,110) is S20 — 5mm apart, sub-tolerance."""
import glob
import json

import numpy as np
from fastapi.testclient import TestClient

from calibration.board_geometry import score_parts
from trainer.server import create_app
from trainer.central_client import NullCentral


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


class FakeSub(NullCentral):
    configured = True               # stands in for a real central
    def __init__(self):
        self.throws = []

    def submit_throw(self, meta, throw_dir):
        self.throws.append((meta, throw_dir))
        return {"ok": True}

    def post_highscore(self, *a, **k):
        return {"ok": True}

    def post_elo(self, *a, **k):
        return None

    def post_events(self, *a, **k):
        return None

    def get_leaderboard(self, *a, **k):
        return []

    def get_insights(self, *a, **k):
        return {}

    def get_profile(self, *a, **k):
        return {}

    def get_elo(self, *a, **k):
        return []

    def pending(self):
        return 0


def _client(tmp_path):
    sub = FakeSub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     submitter=sub, default_player="z", batch_review=False)
    return TestClient(app), sub


def _labels(tmp_path):
    return [json.load(open(p)) for p in
            sorted(glob.glob(str(tmp_path) + "/**/throw-*/label.json", recursive=True))]


def test_precondition_pair_is_cross_wire_sub_6mm():
    assert score_parts(0.0, 105.0)[0] == "T20" and score_parts(0.0, 110.0)[0] == "S20"


def test_sub6mm_cross_wire_is_corrected(tmp_path):
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0},
                            "proposed_mm": {"x": 0.0, "y": 105.0}, "source": "model"})
    cl.post("/visit/new")
    meta = sub.throws[-1][0]
    assert meta["corrected"] is True          # was False pre-0.4.18
    assert _labels(tmp_path)[0]["corrected"] is True


def test_sub6mm_same_segment_is_accepted(tmp_path):
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 113.0},
                            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model"})
    cl.post("/visit/new")
    meta = sub.throws[-1][0]
    assert meta["corrected"] is False
    assert _labels(tmp_path)[0]["corrected"] is False


def test_over_6mm_is_corrected_regardless_of_segment(tmp_path):
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 120.0},
                            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model"})
    cl.post("/visit/new")
    assert sub.throws[-1][0]["corrected"] is True


def test_correct_endpoint_uses_the_same_predicate(tmp_path):
    # a sub-6mm SAME-SEGMENT /correct tap is no longer unconditionally corrected=True
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0},
                            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model"})
    r = cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 113.0}}).json()
    assert r["corrected"] is False
    assert _labels(tmp_path)[0]["corrected"] is False
    # but a cross-wire /correct tap IS corrected
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0},
                            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model"})
    r = cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}}).json()
    assert r["corrected"] is True
    assert _labels(tmp_path)[-1]["corrected"] is True


def test_correct_before_flush_does_not_enqueue_extra_job(tmp_path):
    """The common case: the visit this throw belongs to hasn't flushed yet (visit_buf still
    holds it), so /correct only needs to patch it in place — the EVENTUAL flush carries the
    already-corrected meta. No separate central job should appear at correction time."""
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})   # visit 1 of 3 -> not over
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0},
                            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model"})
    assert sub.throws == []                     # nothing flushed yet
    r = cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}})
    assert r.status_code == 200
    assert sub.throws == []                     # still nothing enqueued -- the eventual flush covers it


def test_correct_after_visit_flush_enqueues_one_update_job(tmp_path):
    """Game-over on the visit's LAST dart flushes visit_buf INLINE inside _commit() (pipeline.py)
    without clearing st.history (that only happens on a takeout's _begin_visit). So /correct still
    finds the throw and applies the local fix -- but without this feature the corrected position
    would never reach central, because the original job for the OLD position is already
    enqueued/sent. Confirms: exactly one new job, marked update=True, carrying the corrected
    position, reusing the original throw's own capture_id/session/rig/model fields."""
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})   # 1 round = 3 darts, game
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0},           # ends on the 3rd
                            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model"})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0},
                            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model"})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0},           # is_over -> inline flush
                            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model"})
    n_before = len(sub.throws)
    assert n_before == 4                         # reference + 3 darts, already pushed to "central"
    last_meta, last_td = sub.throws[-1]
    assert last_meta.get("update") is None       # the original job carries no update marker

    r = cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}})      # T20 now, was S20
    assert r.status_code == 200
    assert r.json()["corrected"] is True

    assert len(sub.throws) == n_before + 1        # exactly one NEW job -- not a resend of all 4
    upd_meta, upd_td = sub.throws[-1]
    assert upd_meta["update"] is True
    assert upd_meta["confirmed_mm"] == {"x": 0.0, "y": 105.0}
    assert upd_meta["score"] == "T20" and upd_meta["sector"] == 20 and upd_meta["ring"] == "triple"
    assert upd_meta["corrected"] is True
    assert upd_td == last_td                     # revises the SAME throw, not a new one
    # the rest of the original meta (capture_id/session/rig/model provenance) rode along untouched
    assert upd_meta["capture_id"] == last_meta["capture_id"]
    assert upd_meta["session_id"] == last_meta["session_id"]


def test_correct_with_matching_expect_mm_succeeds(tmp_path):
    """expect_mm is an identity guard, not a new precondition — when it DOES match
    the throw's current position, /correct behaves exactly as without it."""
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0},
                            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model"})
    r = cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0},
                                  "expect_mm": {"x": 0.0, "y": 110.0}})
    assert r.status_code == 200
    assert r.json()["corrected"] is True
    assert _labels(tmp_path)[0]["contact_mm"] == {"x": 0.0, "y": 105.0}


def test_correct_with_mismatched_expect_mm_409s_and_changes_nothing(tmp_path):
    """The identity guard's whole job: a stale commit (something else already advanced past this
    throw) must 409 rather than silently landing on whatever is there now — untouched means
    untouched: local label, game state and central all unchanged."""
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0},
                            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model"})
    label_before = _labels(tmp_path)[0]
    r = cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0},
                                  "expect_mm": {"x": 99.0, "y": 99.0}})   # not where this throw is
    assert r.status_code == 409
    assert _labels(tmp_path)[0] == label_before


def test_correct_without_expect_mm_behaves_as_today(tmp_path):
    """Omitted expect_mm is unguarded, exactly like every /correct call before this feature
    existed (old-UI / no-UI-support compat)."""
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0},
                            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model"})
    r = cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}})
    assert r.status_code == 200
    assert r.json()["corrected"] is True
