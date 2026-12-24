"""A correction tapped beyond the model's input extent keeps its position for stats and carries
`label_only`, so training learns the segment (MISS) and not the position."""
import glob
import json

from trainer.tests.test_bounce import RecordingSubmitter, _frames
from trainer.tests.test_corrected_flag import _client
from trainer.throw_source import Proposal

FAR = {"x": 0.0, "y": -185.0}            # beyond 178 mm, a miss below the board
EDGE = {"x": 178.0, "y": 0.0}            # exactly the extent: still a position label


def _labels(tmp_path):
    return [json.load(open(p)) for p in sorted(glob.glob(str(tmp_path) + "/**/label.json", recursive=True))]


def test_far_tap_is_label_only_in_label_json_and_context(tmp_path):
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0}, "proposed_mm": {"x": 0.0, "y": 110.0},
                            "source": "model"})
    r = cl.post("/correct", json={"contact_mm": FAR}).json()
    assert r["score"] == "MISS" and r["corrected"] is True
    lab = _labels(tmp_path)[0]
    assert lab["label_only"] is True
    assert lab["contact_mm"] == FAR, "the tap stays: stats and review keep the position"
    assert lab["score"] == "MISS" and lab["corrected"] is True
    for pt in ({"x": 0.0, "y": 110.0}, {"x": 0.0, "y": 110.0}):   # two more darts end the one-round game
        cl.post("/throw", json={"confirmed_mm": pt, "proposed_mm": pt, "source": "model"})
    metas = [m for m, _ in sub.throws if "context" in m and m.get("ring") != "reference"]   # the darts
    assert metas, "the visit flushed to central"
    assert metas[0]["confirmed_mm"] == FAR and metas[0]["context"]["label_only"] is True
    assert "label_only" not in metas[1]["context"]


def test_tap_at_the_extent_is_not_label_only(tmp_path):
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0}, "proposed_mm": {"x": 0.0, "y": 110.0},
                            "source": "model"})
    cl.post("/correct", json={"contact_mm": EDGE})
    lab = _labels(tmp_path)[0]
    assert "label_only" not in lab and lab["contact_mm"] == EDGE


def test_a_second_correction_back_onto_the_board_clears_the_flag(tmp_path):
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0}, "proposed_mm": {"x": 0.0, "y": 110.0},
                            "source": "model"})
    cl.post("/correct", json={"contact_mm": FAR})
    cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 103.0}})
    lab = _labels(tmp_path)[0]
    assert "label_only" not in lab and lab["score"] == "T20"


class _NoPosModel:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model", confidence=0.1, no_position=True)


def _review_client(tmp_path, model):
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    sub = RecordingSubmitter()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", throw_source=model,
                     batch_review=True, submitter=sub)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    return cl, sub


def test_review_correct_far_tap_flags_and_clears_no_position(tmp_path):
    cl, sub = _review_client(tmp_path, _NoPosModel())
    cl.post("/detect")
    v = cl.post("/review/correct", json={"idx": 0, "contact_mm": FAR}).json()
    h = v["held"][0]
    assert h["confirmed_mm"] == FAR and h["score"] == "MISS" and h["no_position"] is False
    cl.post("/visit/commit")
    lab = _labels(tmp_path)[0]
    assert lab["label_only"] is True and lab["contact_mm"] == FAR and "no_position" not in lab
    assert lab["model_contact_mm"] == {"x": 0.0, "y": 50.0}
    cl.post("/visit/new")
    metas = [m for m in sub.throws if "context" in m and m.get("ring") != "reference"]
    assert metas and metas[0]["context"]["label_only"] is True and metas[0]["confirmed_mm"] == FAR


def test_review_correct_on_board_clears_no_position_without_the_flag(tmp_path):
    cl, sub = _review_client(tmp_path, _NoPosModel())
    cl.post("/detect")
    v = cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 103.0}}).json()
    assert v["held"][0]["no_position"] is False and v["held"][0]["score"] == "T20"
    cl.post("/visit/commit")
    lab = _labels(tmp_path)[0]
    assert "label_only" not in lab and "no_position" not in lab and lab["score"] == "T20"


def test_board_geometry_reports_the_extent(tmp_path):
    cl, sub = _client(tmp_path)
    g = cl.get("/board-geometry").json()
    assert g["label_only_beyond_mm"] == 178.0 and g["double_outer_mm"] == 170.0


# ── a dart the board SHOWED as a miss and the player placed is a correction  ──
# A no-position dart is shown as M, but the held dart keeps the model's vague point. Tapping the M
# puts the crosshair on that point; confirming it there moved nothing and changed no field against
# the hidden point, so the dart was stored corrected=false: the board showed 0 points, the player
# had to fix it, and the stats called it accepted.

AT_DOT = {"x": 0.0, "y": 50.0}                       # exactly where _NoPosModel put its vague point


def test_placing_a_dart_the_board_showed_as_a_miss_is_a_correction_even_on_its_own_dot(tmp_path):
    cl, sub = _review_client(tmp_path, _NoPosModel())
    v = cl.post("/detect").json()
    assert v["held"][0]["score"] == "MISS"                       # what the player saw
    cl.post("/review/correct", json={"idx": 0, "contact_mm": AT_DOT})
    cl.post("/visit/commit")
    lab = _labels(tmp_path)[0]
    assert lab["score"] != "MISS" and lab["corrected"] is True
    cl.post("/visit/new")
    meta = [m for m in sub.throws if m.get("dart_index")][0]
    assert meta["corrected"] is True and meta["shown_miss"] is True


def test_a_no_position_dart_left_as_a_miss_is_not_a_correction(tmp_path):
    cl, sub = _review_client(tmp_path, _NoPosModel())
    cl.post("/detect")
    cl.post("/visit/commit")
    lab = _labels(tmp_path)[0]
    assert lab["score"] == "MISS" and not lab.get("corrected")
    cl.post("/visit/new")
    assert not [m for m in sub.throws if m.get("dart_index")][0]["corrected"]


def test_a_dart_shown_with_its_field_and_confirmed_in_place_is_still_not_a_correction(tmp_path):
    class _Model:
        source = "model"

        def propose(self, frames, prev=None):
            return Proposal(contact_mm=dict(AT_DOT), source="model", confidence=0.9)
    cl, sub = _review_client(tmp_path, _Model())
    cl.post("/detect")
    cl.post("/review/correct", json={"idx": 0, "contact_mm": AT_DOT})
    cl.post("/visit/commit")
    assert _labels(tmp_path)[0]["corrected"] is False


def test_correcting_a_committed_no_position_dart_onto_its_own_dot_is_a_correction(tmp_path):
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    sub = RecordingSubmitter()
    cl = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                               throw_source=_NoPosModel(), submitter=sub))
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/detect")                                           # commits at once: a no-position MISS
    assert _labels(tmp_path)[0]["score"] == "MISS"
    cl.post("/correct", json={"contact_mm": AT_DOT})
    lab = _labels(tmp_path)[0]
    assert lab["score"] != "MISS" and lab["corrected"] is True


def test_a_live_step3_miss_with_no_point_corrected_before_the_pull_is_a_correction(tmp_path):
    """The rig's path: live Step 3 holds a no-evidence MISS with
    no point at all; the player moves it to S18 in review before the pull. The held dart must carry
    shown_miss into the commit, and the commit must call it a correction."""
    from trainer.tests.test_early_dart_scoring import _Step3
    from trainer.tests.test_release_cooldown import _SpyMon, _dart, _rig
    mon = _SpyMon()
    cl, st, pipe = _rig(tmp_path, mon)
    stamp = {"mode": "live", "state": "ok", "start": "tips_any", "name": "MISS", "p": None,
             "strong_cams": 0}
    pipe.step3 = _Step3(live=(None, stamp, True, 1.0))
    mon.arm(_dart(), landed_at=7.0, peak=300)
    pipe.decide_once()
    assert len(st.held) == 1, "the dart is held, never dropped"
    h = st.held[0]
    assert h["proposed"] is None and h["shown_miss"] is True and h["no_position"] is True
    s18 = {"x": 73.5, "y": 117.8}
    cl.post("/review/correct", json={"idx": 0, "contact_mm": s18})
    cl.post("/visit/commit")
    lab = _labels(tmp_path)[0]
    assert lab["score"] == "S18" and lab["corrected"] is True
