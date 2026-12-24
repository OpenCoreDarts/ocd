"""Closest to the Pin scores a hand-corrected dart from the spot the player tapped.

"a dart you corrected by hand has no position, so it always
loses" was asked as a defect, and the answer was "tap the spot". Checked against the code: every
correction verb that puts a dart IN the board (/review/correct, /correct) carries the tapped
contact_mm, and the game reads it (pipeline/hold.py, routes/throws.py). Only the two verbs that
say "no dart in the board" (bounce-out, missed-board) have no position, and Pin gives that seat a
rethrow for them (games/tests/test_pin_sniper.py::test_bounce_rethrows_same_seat). This test pins
the corrected case through the real routes, not through a hand-built Throw.
"""
import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.throw_source import Proposal
from trainer.games.board_coords import bed_center_mm

PIN = "D20"


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _Model:
    source = "model"

    def propose(self, frames, prev=None):
        # Far from the pin: a dart left where the model put it would lose the round.
        return Proposal(contact_mm={"x": 0.0, "y": -120.0}, source="model")


def _cl(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=_Model(), batch_review=True, telemetry_start=False)
    cl = TestClient(app)
    r = cl.post("/game/new", json={"mode": "pin_sniper", "player": "ann",
                                   "config": {"players": ["ann", "bob"], "rounds": 1,
                                              "targets": [PIN]}})
    assert r.status_code == 200, r.text
    return cl


def _results(cl):
    return {r["player"]: r for r in cl.get("/status").json()["state"]["last_round"]}


def test_a_corrected_dart_scores_from_its_tapped_spot(tmp_path):
    cl = _cl(tmp_path)
    tx, ty = bed_center_mm(PIN)
    first = cl.get("/status").json()["state"]["current_player"]
    second = "bob" if first == "ann" else "ann"
    d1 = cl.post("/detect").json()
    cl.post("/review/correct", json={"idx": d1["held_idx"], "contact_mm": {"x": tx + 3.0, "y": ty}})
    cl.post("/detect")                                   # the second dart stays where the model put it
    cl.post("/visit/commit")
    res = _results(cl)
    assert res[first]["dist_mm"] == 3.0                  # measured from the tap, not the model's spot
    assert res[first]["won"] is True
    assert res[second]["won"] is False

