"""Per-camera CHROMA residual, observe-only.

`board_change_per_cam` counts changed pixels on GRAYSCALE frames — blind to a
chroma-only change, so a rainbow-lit anchor compared under a different LED phase
can pass the gray content check while the colour has shifted. The companion
`chroma_change_per_cam` (LAB a/b channels, same downscale/threshold/open) is
computed ONLY at the low-cadence takeout-recheck site — never per-frame — and
logged alongside `residual_at`/`drift`. No thresholds, no actions.
"""
from trainer.monitor_port import MonitorBase
import json

import numpy as np
from fastapi.testclient import TestClient

from trainer.monitor import board_change_per_cam, chroma_change_per_cam
from trainer.server import create_app
from trainer.pipeline import decide as pipeline_decide
from trainer.tests._clock import FakeClock
from trainer.throw_source import Proposal


def _uniform(bgr):
    f = np.zeros((720, 1280, 3), np.uint8)
    f[:, :] = bgr
    return {c: f.copy() for c in (0, 1, 2)}


# Luma-matched pair: gray(200,200,200) = 200; BGR (0,255,168) -> 0.299*168 +
# 0.587*255 + 0.114*0 ≈ 200 as well. Same grayscale, wildly different chroma —
# the rainbow-poisoned-anchor signature.
_GRAY = (200, 200, 200)
_GREEN_SAME_LUMA = (0, 255, 168)


def test_gray_identical_chroma_shift_is_visible_only_to_chroma():
    a, b = _uniform(_GRAY), _uniform(_GREEN_SAME_LUMA)
    gray = board_change_per_cam(a, b)
    chroma = chroma_change_per_cam(a, b)
    assert set(gray) == set(chroma) == {0, 1, 2}
    assert all(v == 0 for v in gray.values())          # the gray path is blind
    assert all(v > 1000 for v in chroma.values())      # the chroma path sees it


def test_identical_frames_have_zero_chroma_residual():
    a = _uniform(_GREEN_SAME_LUMA)
    assert all(v == 0 for v in chroma_change_per_cam(a, _uniform(_GREEN_SAME_LUMA)).values())


def test_luma_only_change_stays_out_of_the_chroma_count():
    # brightness step, no colour change: gray fires, chroma stays quiet
    a, b = _uniform((60, 60, 60)), _uniform((200, 200, 200))
    assert all(v > 1000 for v in board_change_per_cam(a, b).values())
    assert all(v == 0 for v in chroma_change_per_cam(a, b).values())


# --- integration: the recheck site logs it alongside residual_at ---------------------

class _Mon(MonitorBase):
    motion = 0
    last_peak = 0

    def __init__(self, board_now):
        self.board_now = board_now

    def recent_board(self):
        return self.board_now

    def poll_event_bundle(self):
        return None

    def poll_event(self):
        return None

    def pop_near_misses(self):
        return []

    def pop_flight(self):
        return None

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds):
        pass

    def snapshot(self):
        return _uniform(_GRAY)

    def signals(self, emitted):
        return {}

    def states(self):
        return []

    def reset_states(self):
        pass

    def reset_peak(self):
        pass


class _Model:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")


def test_takeout_recheck_logs_chroma_residual_and_status_exposes_it(tmp_path, monkeypatch):
    """Board reads gray-clean after a takeout (drift 0) while the chroma has
    shifted — exactly the case the gray-only recheck could never see."""
    mon = _Mon(_uniform(_GREEN_SAME_LUMA))
    app = create_app(str(tmp_path), capture_fn=lambda: _uniform(_GRAY),
                     ts_fn=lambda: "1", throw_source=_Model(), monitor=mon,
                     batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    pipe = cl.app.state.test_hooks["pipe"]

    assert cl.get("/status").json()["takeouts"]["chroma_last"] is None
    clock = FakeClock(monkeypatch)
    pipe.do_takeout(_uniform(_GRAY), "test_pull", {"empty_change": 0})
    clock.advance(pipeline_decide._RECHECK_AFTER_S + 0.05)   # the recheck is due, no sleeping
    pipe.decide_once()                                  # quiet tick -> recheck fires

    s = cl.get("/status").json()["takeouts"]
    assert s["rechecks"] == 1
    assert s["poisoned_refs"] == 0                      # gray drift stayed clean...
    assert s["chroma_last"] is not None
    assert all(int(v) > 1000 for v in s["chroma_last"].values())   # ...chroma did not

    logs = list(tmp_path.glob("events-*.jsonl"))
    assert logs
    recs = [json.loads(l) for l in logs[0].read_text().splitlines()]
    rc = [r for r in recs if r["type"] == "takeout_recheck"]
    assert len(rc) == 1
    assert rc[0]["drift"] < 100                         # same record, both instruments
    assert all(int(v) > 1000 for v in rc[0]["chroma_residual"].values())
