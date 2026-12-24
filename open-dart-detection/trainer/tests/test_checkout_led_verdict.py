"""A checkout setup dart must not read as a wrong-segment miss on the LED path.

The checkout family's current_target is the remaining number, not a segment. The
LED consumer reads dart_landed (batch hold and direct commit). A setup dart stays
outcome "scored" with on_track True and no hit; a finishing double also carries
on_track True and no hit.
"""
import math

import numpy as np
from fastapi.testclient import TestClient

from calibration import board_model as bm
from trainer.server import create_app
from trainer.throw_source import Proposal


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _xy(number, r):
    a = math.radians(90.0 - 18.0 * bm.SECTOR_ORDER.index(number))
    return r * math.cos(a), r * math.sin(a)


class _Spots:
    source = "model"

    def __init__(self, spots):
        self.spots = list(spots)

    def propose(self, frames, prev=None):
        x, y = self.spots.pop(0)
        return Proposal(contact_mm={"x": float(x), "y": float(y)}, source="model")


def _events(cl):
    return cl.get("/events/recent").json()["events"]


def test_finishing50_s16_then_d16_held_landings_are_not_red(tmp_path):
    # Opening 50: S16 leaves 34, D16 leaves 2. Both still leave a finish.
    spots = [_xy(16, 50.0), _xy(16, 166.0)]
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=_Spots(spots), batch_review=True)
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "finishing50", "config": {}}).status_code == 200
    for _ in spots:
        assert cl.post("/detect").status_code == 200
    landed = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"]
    assert [d["score"] for d in landed] == ["S16", "D16"]
    assert landed[0]["on_track"] is True
    assert landed[0]["hit"] is None
    assert landed[0]["outcome"] == "scored"
    assert landed[1]["on_track"] is True
    assert landed[1]["hit"] is None
    assert landed[1]["outcome"] == "scored"


def test_checkout_s16_then_d16_held_finish_is_not_red(tmp_path):
    spots = [_xy(16, 50.0), _xy(16, 166.0)]
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=_Spots(spots), batch_review=True)
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "checkout",
                                      "config": {"start": 48, "rounds": 3}}).status_code == 200
    for _ in spots:
        assert cl.post("/detect").status_code == 200
    landed = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"]
    assert [d["score"] for d in landed] == ["S16", "D16"]
    assert landed[0]["on_track"] is True
    assert landed[0]["hit"] is None
    assert landed[0]["outcome"] == "scored"
    assert landed[1]["on_track"] is True
    assert landed[1]["hit"] is None
    assert landed[1]["outcome"] == "scored"


def test_checkout_direct_s16_landing_is_not_red(tmp_path):
    spots = [_xy(16, 50.0)]
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=_Spots(spots), batch_review=False)
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "checkout",
                                      "config": {"start": 32, "rounds": 3}}).status_code == 200
    assert cl.post("/detect").status_code == 200
    landed = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"][0]
    assert landed["score"] == "S16"
    assert landed["on_track"] is True
    assert landed["hit"] is None
    assert landed["outcome"] == "scored"
    thrown = [e["data"] for e in _events(cl) if e["type"] == "throw"][0]
    assert thrown["outcome"] == landed["outcome"]
    assert thrown["outcome"] == "scored"


def test_checkout_d10_on_40_held_is_on_track_without_hit(tmp_path):
    spots = [_xy(10, 166.0)]
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=_Spots(spots), batch_review=True)
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "checkout",
                                      "config": {"start": 40, "rounds": 3}}).status_code == 200
    assert cl.post("/detect").status_code == 200
    landed = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"][0]
    assert landed["score"] == "D10"
    assert landed["on_track"] is True
    assert landed["hit"] is None
    assert landed["outcome"] == "scored"
    body = cl.get("/status").json()
    assert body.get("held_hits") == [None]
