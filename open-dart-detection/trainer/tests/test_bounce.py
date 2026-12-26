"""A bounce-out is a REAL dart that did not stay: it belongs on the card (0 points) but has NO
resting position. The old UI fabricated contact {x:200,y:0} — a fake point that entered training
as an up-weighted 'corrected' truth. /review/bounce is the third verb: correct = "it is AT this
position", remove = "it does not belong on the card", bounce = "on the card, no position"."""
import glob
import json

import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.throw_source import Proposal
from trainer.central_client import NullCentral


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class Model:
    source = "model"
    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model", confidence=0.7)


def _cl(tmp_path, stats=None):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=Model(), batch_review=True, stats_store=stats)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    return cl


class RecordingSubmitter(NullCentral):
    """Real-submitter stand-in (NOT NullCentral, so /visit/new's flush enqueues + records instead
    of no-op'ing) -- the meta pushed to central is exactly what the C1 regression touched."""
    configured = True               # stands in for a real central
    def __init__(self):
        self.throws = []

    def submit_throw(self, meta, throw_dir):
        self.throws.append(meta)

    def post_highscore(self, *a, **k): return None
    def post_elo(self, *a, **k): return None
    def post_events(self, *a, **k): return None
    def post_calibration(self, *a, **k): return None
    def get_leaderboard(self, *a, **k): return []
    def get_insights(self, *a, **k): return {}
    def get_profile(self, *a, **k): return {}
    def get_elo(self, *a, **k): return []
    def read_orientation(self, *a, **k): return {}
    def flush(self, now=None): return 0
    def pending(self): return 0


def test_recording_submitter_post_events_is_callable():
    """Telemetry retry calls submitter.post_events; a missing method prints
    AttributeError into every suite run that wires this double."""
    sub = RecordingSubmitter()
    assert callable(sub.post_events)
    assert sub.post_events({"events": []}) is None


def test_bounce_marks_held_dart_and_commits_as_positionless_miss(tmp_path):
    cl = _cl(tmp_path)
    cl.post("/detect")                                           # dart 1 held at S20
    v = cl.post("/review/bounce", json={"idx": 0}).json()
    h = v["held"][0]
    assert h["bounce"] is True and h["confirmed_mm"] is None
    assert h["score"] == "MISS" and h["ring"] == "miss" and h["sector"] is None
    assert h["proposed_mm"] == {"x": 0.0, "y": 50.0}             # evidence KEPT
    r = cl.post("/visit/commit").json()
    assert r["throws_in_session"] == 1
    lab = json.load(open(glob.glob(str(tmp_path) + "/**/throw-01/label.json", recursive=True)[0]))
    assert lab["bounce"] is True and lab["contact_mm"] is None   # honest absence
    assert lab["model_contact_mm"] == {"x": 0.0, "y": 50.0}      # the detection was RIGHT
    assert lab["score"] == "MISS" and lab["ring"] == "miss" and lab["sector"] is None


def test_correct_on_a_bounced_dart_clears_the_flag(tmp_path):
    """The player realized it stuck after all — un-stuck-able by design."""
    cl = _cl(tmp_path)
    cl.post("/detect")
    cl.post("/review/bounce", json={"idx": 0})
    v = cl.post("/review/correct",
                json={"idx": 0, "contact_mm": {"x": 0.0, "y": 103.0}}).json()
    h = v["held"][0]
    assert h["bounce"] is False and h["confirmed_mm"] == {"x": 0.0, "y": 103.0}
    assert h["score"] == "T20"


def test_bounce_of_an_undetected_dart_appends_late_add(tmp_path):
    cl = _cl(tmp_path)
    v = cl.post("/review/bounce", json={"idx": None}).json()
    h = v["held"][0]
    assert h["bounce"] is True and h["confirmed_mm"] is None
    cl.post("/visit/commit")
    labs = glob.glob(str(tmp_path) + "/**/throw-01/label.json", recursive=True)
    lab = json.load(open(labs[0]))
    assert lab["bounce"] is True and lab["late_add"] is True and lab["contact_mm"] is None


def test_bounce_event_carries_the_evidence(tmp_path):
    cl = _cl(tmp_path)
    cl.post("/detect")
    cl.post("/review/bounce", json={"idx": 0})
    rows = []
    for p in glob.glob(str(tmp_path) + "/**/events-*.jsonl", recursive=True):
        rows += [json.loads(l) for l in open(p) if l.strip()]
    ev = [e for e in rows if e["type"] == "review_bounce"]
    assert ev and ev[0]["proposed"] == {"x": 0.0, "y": 50.0} and abs(ev[0]["confidence"] - 0.7) < 1e-6


def test_correct_after_commit_survives_and_unbounces_a_committed_bounce(tmp_path):
    """/correct operates on the LAST COMMITTED throw (post visit/commit), unlike /review/correct
    which moves a still-held dart. A committed bounce stores confirmed_mm=None in the meta —
    /correct used to assume a dict there and crash 500. Fixing a real position also means the
    throw is by definition no longer a bounce: label, meta, and stats must all agree."""
    stats = StatsStore(str(tmp_path))
    cl = _cl(tmp_path, stats=stats)
    cl.post("/detect")                                            # dart 1 held at S20
    cl.post("/review/bounce", json={"idx": 0})                    # marked bounce, confirmed_mm=None
    cl.post("/visit/commit")                                      # committed: this used to 500 /correct
    r = cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 103.0}})
    assert r.status_code == 200
    body = r.json()
    assert body["score"] == "T20"

    lab = json.load(open(glob.glob(str(tmp_path) + "/**/throw-01/label.json", recursive=True)[0]))
    assert not lab.get("bounce")
    assert lab["contact_mm"] == {"x": 0.0, "y": 103.0}
    assert lab["score"] == "T20"

    games = stats.games()
    assert games                                                  # stats survived the corrected write
    run_id = games[0]["run_id"]
    t = stats.throws(run_id)[-1]
    assert t["bounce"] == 0
    assert t["x_mm"] == 0.0 and t["y_mm"] == 103.0


def test_bounce_meta_omits_confirmed_mm_normal_throw_keeps_it(tmp_path, mk_app):
    """C1: central's GameThrowMeta.confirmed_mm is a non-Optional dict -- its default_factory
    only fires on an ABSENT key, never on an explicit JSON null. A bounce's confirmed_mm=None
    used to serialize to `"confirmed_mm": null`, 422 on every upload, and poison the head of the
    outbox -- walling ALL uploads behind it forever (queue.py never got past job 1). The key must
    be OMITTED for a bounce, and still present (as a dict) for a normal throw."""
    sub = RecordingSubmitter()
    app = mk_app(_frames,
                     throw_source=Model(), batch_review=True, submitter=sub)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})

    cl.post("/detect")                                          # dart 1 held at S20
    cl.post("/review/bounce", json={"idx": 0})                  # mark it a bounce
    cl.post("/visit/commit")                                    # commit -> buffered in visit_buf
    cl.post("/visit/new")                                       # flush the visit -> pushed to submitter

    bounced = [m for m in sub.throws if m.get("dart_index") == 1]
    assert bounced, "the bounce throw's meta never reached the submitter"
    assert "confirmed_mm" not in bounced[0], (
        "a bounce's confirmed_mm=None must be OMITTED from the central payload, not sent as "
        "null -- central's non-Optional schema 422s on null, poisoning the outbox")

    sub.throws.clear()
    cl.post("/detect")                                          # dart 1 held again, this time normal
    cl.post("/visit/commit")
    cl.post("/visit/new")                                       # flush the normal throw

    normal = [m for m in sub.throws if m.get("dart_index") == 1]
    assert normal, "the normal throw's meta never reached the submitter"
    assert normal[0].get("confirmed_mm") == {"x": 0.0, "y": 50.0}
