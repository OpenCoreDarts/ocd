"""↩ Revert pull shows only when the tap will work.

Offline a pull snapshot is enough. In a live online match the hub must say the rewind is open
for this board — until then the slot stays as it is without a snapshot (the
button showed after every pull of a match and always answered 409)."""
from __future__ import annotations

import numpy as np
from fastapi.testclient import TestClient

from trainer.central_client import NullCentral
from trainer.server import create_app


def _empty():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _Port:
    def __init__(self, status):
        self._status = status

    def live(self): return True
    def allows_scoring(self): return True

    def public_status(self): return self._status


def _pipe(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_empty, ts_fn=lambda: "1",
                     submitter=NullCentral(), batch_review=True)
    TestClient(app).post("/game/new", json={"mode": "count_up", "player": "ann",
                                            "config": {"rounds": 3}})
    st, pipe = app.state.test_hooks["st"], app.state.test_hooks["pipe"]
    st.takeout_snapshot = {"any": "snapshot"}
    return st, pipe


def test_offline_resumable_follows_snapshot(tmp_path):
    st, pipe = _pipe(tmp_path)
    assert pipe.game_view()["resumable"] is True
    st.takeout_snapshot = None
    assert pipe.game_view()["resumable"] is False


def test_online_resumable_false_without_rewind_open(tmp_path):
    st, pipe = _pipe(tmp_path)
    pipe.ctx.match_port = _Port({"bound": True})
    assert pipe.game_view()["resumable"] is False


def test_online_resumable_true_with_rewind_open(tmp_path):
    st, pipe = _pipe(tmp_path)
    pipe.ctx.match_port = _Port({"bound": True, "rewind_open": True})
    assert pipe.game_view()["resumable"] is True

