"""Flight (motion-peak) frames are persisted beside the throw; training globs ignore them."""
from trainer.monitor_port import MonitorBase
import numpy as np
from fastapi.testclient import TestClient

from trainer import throw_store
from trainer.throw_source import Proposal


def _frames(v=0):
    f = np.full((720, 1280, 3), v, np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def test_save_flight_writes_files(tmp_path):
    throw_store.save_flight(tmp_path, _frames(50))
    assert sorted(p.name for p in tmp_path.glob("flight_cam*.png")) == \
        ["flight_cam0.png", "flight_cam1.png", "flight_cam2.png"]


class Model:
    source = "model"
    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 103.0}, source="model")


class FakeMonitor(MonitorBase):
    """Emits one throw event with flight frames, then goes quiet."""
    motion = 0
    def __init__(self):
        self._ev, self._fl = _frames(200), _frames(120)
    def poll_event(self):
        ev, self._ev = self._ev, None
        return ev
    def pop_flight(self):
        fl, self._fl = self._fl, None
        return fl
    def fps(self): return {0: 30.0, 1: 30.0, 2: 30.0}
    def suppress(self, seconds): pass
    def snapshot(self): return _frames()


def test_poll_persists_flight_frames(tmp_path, mk_app):
    app = mk_app(_frames,
                     throw_source=Model(), monitor=FakeMonitor())
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    d = cl.get("/poll").json()
    assert d["event"] is True
    flights = list(tmp_path.glob("session-*/round-*/throw-01/flight_cam0.png"))
    assert flights, "flight frames not persisted with the committed throw"
