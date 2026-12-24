"""Feedback-framework conformance: EVERY registered game mode, one invariant suite.

Feedback needs one shared framework so the behaviour does not have to be
fixed for every game mode itself. The framework:
games emit their own verdicts (score_update.hit, bust, preview chain); the pipeline
derives the semantic vocabulary in ONE place; consumers key on the vocabulary only.
This suite is the enforcement — a 16th game mode either plugs into the framework or
fails CI here, with the missing piece named. Nobody patches LEDs per-mode again.

Invariants:
  1. the mode starts from its minimal config
  2. every landed dart yields exactly one throw with a vocabulary outcome
  3. preview (dart_landed) and commit (throw) outcomes AGREE — the no-correction-
     flash guarantee that broke ATW (stale-target preview) and bust (unknown at
     preview) before 0.9.6/0.9.7
  4. the game's own hit verdict is honored (hit=False never reads hit_target)
  5. throws carry identity (run_id, mode)
"""
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer.games.registry import GAMES
from trainer.server import create_app
from trainer.throw_source import Proposal

VALID_OUTCOMES = {"hit_target", "scored", "miss", "bounce", "bust"}

# Minimal per-mode configs — only what the /game/new validators demand. A mode
# needing more than this to START is itself a conformance smell.
CONFIG = {
    "x01": {"start": 501},
    "match501": {"players": ["Ann", "Cat"], "legs": 1},
    "cricket": {"players": ["Ann"]},
    "cricket_noscore": {"players": ["Ann"]},
}


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class FakeModel:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")   # S20


def _events(cl):
    return cl.get("/events/recent").json()["events"]


@pytest.mark.parametrize("mode", sorted(GAMES))
def test_mode_conforms_to_the_feedback_framework(mode, tmp_path):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FakeModel(), batch_review=True)
    cl = TestClient(app)

    r = cl.post("/game/new", json={"mode": mode, "config": CONFIG.get(mode, {})})
    assert r.status_code == 200, \
        "%s: cannot start from minimal config: %s" % (mode, r.text)

    # Two visits of up to 3 darts, with the pull between — the standard field flow.
    for _visit in range(2):
        held = 0
        for _ in range(3):
            d = cl.post("/detect")
            if d.status_code != 200:
                break
            body = d.json()
            if body.get("committed") is False and body.get("held_idx") is None:
                break                            # mode refused the dart (e.g. over)
            held += 1
            if body.get("preview_over"):
                break                            # game decided mid-visit
        if held == 0:
            break
        v = cl.post("/visit/commit")
        if v.status_code != 200:
            break
        if ((v.json().get("state") or {}).get("is_over")):
            break
        cl.post("/visit/new")

    evs = _events(cl)
    dls = [e["data"] for e in evs if e["type"] == "dart_landed"]
    ths = [e["data"] for e in evs if e["type"] == "throw"]

    # 2: at least one dart made it through, and every landed dart got its throw
    assert dls, "%s: no dart_landed events at all" % mode
    assert len(ths) == len(dls), \
        "%s: %d darts landed but %d throws committed" % (mode, len(dls), len(ths))

    # vocabulary
    for d in dls + ths:
        assert d["outcome"] in VALID_OUTCOMES, \
            "%s: outcome %r outside the vocabulary" % (mode, d["outcome"])

    # 3: preview == commit, dart by dart — no correction flashes, ever (outcome AND dedup key)
    assert [d["outcome"] for d in dls] == [t["outcome"] for t in ths], \
        ("%s: preview/commit outcomes diverge — a consumer would flash a correction "
         "burst at the pull (the pre-0.9.6 ATW bug class)" % mode)
    assert [(d["run_id"], d["throw_in_visit"]) for d in dls] == [
        (t["run_id"], t["throw_in_visit"]) for t in ths
    ], ("%s: dart_landed and throw carry different (run_id, throw_in_visit) — "
        "ocd-wled dedup would miss and re-flash on every pull" % mode)

    # 4: the game's own verdict is honored
    for d in dls:
        if d.get("hit") is False:
            assert d["outcome"] != "hit_target", \
                "%s: hit=False dart read as hit_target" % mode
        if d.get("hit") is True:
            assert d["outcome"] == "hit_target", \
                "%s: hit=True dart not read as hit_target" % mode

    # 5: identity
    for t in ths:
        assert t.get("run_id"), "%s: throw without run_id" % mode
        assert t.get("mode") == mode, \
            "%s: throw carries mode %r" % (mode, t.get("mode"))


def test_casual_multiplayer_dart_landed_and_throw_share_dedup_key(tmp_path):
    """Casual multiplayer (`per_player_stats=True`)
    published `dart_landed` under `st.run_id` and `throw` under `st.run_id-p{cur}`, so
    every pull missed ocd-wled's `(run_id, throw_in_visit)` dedup and fired 3 white
    flashes that delayed the player-color switch past the 1.0 s suppress window."""
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FakeModel(), batch_review=True)
    cl = TestClient(app)
    r = cl.post("/game/new", json={"mode": "x01", "config": {
        "start": 501, "players": ["ann", "leftie"],
    }})
    assert r.status_code == 200
    for _visit in range(2):
        for _ in range(3):
            assert cl.post("/detect").status_code == 200
        assert cl.post("/visit/commit").status_code == 200
        assert cl.post("/visit/new").status_code == 200

    evs = _events(cl)
    dls = [e["data"] for e in evs if e["type"] == "dart_landed"]
    ths = [e["data"] for e in evs if e["type"] == "throw"]
    assert len(dls) == len(ths) == 6
    assert [(d["run_id"], d["throw_in_visit"], d["outcome"]) for d in dls] == [
        (t["run_id"], t["throw_in_visit"], t["outcome"]) for t in ths
    ]
    assert dls[0]["run_id"].endswith("-p0") and dls[3]["run_id"].endswith("-p1")
