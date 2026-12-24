"""Finishing 50 through the server: a pull that ends the game (160 -> 159 bogey) must mark the
run finished and post ONE highscore row on the `finishing50` board — never on `checkout`."""
import json

import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.central_client import NullCentral


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _Sub(NullCentral):
    configured = True               # stands in for a real central
    def __init__(self):
        self.highscores = []
    def post_highscore(self, payload, *a, **k): self.highscores.append(payload)
    def submit_throw(self, *a, **k): pass
    def post_elo(self, *a, **k): pass
    def post_events(self, *a, **k): pass
    def post_feedback(self, *a, **k): pass
    def post_calibration(self, *a, **k): pass
    def post_identity_claim(self, *a, **k): pass
    def pending(self): return 0
    def get_leaderboard(self, *a, **k): return None
    def get_insights(self, *a, **k): return None
    def get_profile(self, *a, **k): return None


def test_pull_into_a_bogey_finishes_and_posts_to_its_own_board(tmp_path):
    sub = _Sub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub)
    cl = TestClient(app)
    st = app.state.test_hooks["st"]
    assert cl.post("/game/new", json={"mode": "finishing50", "player": "cat",
                                      "config": {}}).status_code == 200
    g = st.game
    g.current = g.remaining = 160                     # one checkout short of a bogey
    assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}}).status_code == 200  # S20
    assert g.remaining == 140 and not g.is_over
    assert cl.post("/visit/new").status_code == 200   # pulled mid-attempt = miss -> 159
    assert g.is_over and g.reason == "bogey" and st.finished
    board = json.loads((tmp_path / "highscores.json").read_text())
    assert "checkout" not in board                    # Checkout 121's board untouched
    rows = board["finishing50"]
    assert len(rows) == 1 and rows[0]["metric"] == 159.0 and rows[0]["metric_kind"] == "higher_better"
    assert [h["game_mode"] for h in sub.highscores] == ["finishing50"]
