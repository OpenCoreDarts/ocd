"""Camera standby in the monitor.

Real reader / FSM / waker threads against fake devices: the first time the cameras stop and start
inside one live process, so the lifecycle itself is what these tests drive."""
import threading
import time

import numpy as np
import pytest

from trainer import monitor as monitor_mod
from trainer.monitor import CameraMonitor


class _FakeCap:
    """A camera delivering `fps` frames a second (0 = a dead device: read() fails)."""
    opened: list = []

    def __init__(self, dev, fps):
        self.dev, self.fps, self.released = dev, fps, False
        self.reads = 0
        _FakeCap.opened.append(self)

    def read(self):
        if self.released:
            raise AssertionError("read() after release()")
        if self.fps <= 0:
            time.sleep(0.03)
            return False, None
        time.sleep(1.0 / self.fps)
        self.reads += 1
        return True, np.full((180, 320, 3), 60, np.uint8)

    def release(self):
        self.released = True

    def set(self, *a):
        return True


@pytest.fixture
def cams(monkeypatch):
    """rates[dev] is a list: the fps of each successive open of that device (last one repeats)."""
    rates: dict = {}
    _FakeCap.opened = []

    def _open(self, dev, raw=False):
        seq = rates[dev]
        n = sum(1 for c in _FakeCap.opened if c.dev == dev)
        return _FakeCap(dev, seq[min(n, len(seq) - 1)])
    monkeypatch.setattr(CameraMonitor, "_open_cap", _open)
    return rates


def _mon(rates, fps=(30, 30, 30), settle=0.3, timeout=6.0):
    devs = {0: "cam0", 1: "cam1", 2: "cam2"}
    for c, d in devs.items():
        rates.setdefault(d, [fps[c]])
    m = CameraMonitor(devs, raw_capture=False)
    m.wake_settle_s, m.wake_timeout_s = settle, timeout
    return m


def _alive(m):
    return [t.name for t in threading.enumerate()
            if t.name.startswith(("reader-cam", "motion-fsm", "cam-watchdog", "cam-waker"))
            and t in m._threads]


def test_sleep_releases_every_device_and_stops_every_thread(cams):
    m = _mon(cams)
    m.start()
    try:
        time.sleep(1.2)
        first = list(_FakeCap.opened)
        assert m.sleep("button") is True
        assert all(c.released for c in first), "each reader released its own device"
        assert m._threads == [] and not [t for t in threading.enumerate()
                                         if t.name.startswith("reader-cam") and t.is_alive()]
        assert m.camera_state == "asleep"
        health = m.camera_health()
        assert {health[k]["status"] for k in ("0", "1", "2")} == {"asleep"}, "never no_frames"
        assert m.snapshot() in ({}, None) or not any(m._buf[c] for c in m.devices)
        assert m.fps() == {0: 0.0, 1: 0.0, 2: 0.0} or all(v == 0.0 for v in m.fps().values())
        assert m.sleep() is False, "asleep is asleep"
    finally:
        m.stop()


def test_wake_reopens_through_open_cap_and_is_ready_after_fps_and_settle(cams):
    m = _mon(cams, settle=0.3)
    m.start()
    try:
        time.sleep(1.2)
        m.sleep()
        n_before = len(_FakeCap.opened)
        t0 = time.time()
        assert m.wake("game_new") is True
        assert m.camera_state == "waking"
        assert m.wait_ready(5.0) == "on"
        took = time.time() - t0
        assert len(_FakeCap.opened) == n_before + 3, "one fresh open per camera"
        # the fps window (1 s) and the settle (0.3 s) run together: about 1 s, never their sum + ticks
        assert took < 2.2, took
        info = m.wake_info()
        assert info["result"] == "ready" and info["trigger"] == "game_new" and info["reopens"] == 0
        assert all(v >= monitor_mod.WAKE_READY_FPS for v in info["fps"].values())
        assert {m.camera_health()[k]["status"] for k in ("0", "1", "2")} == {"ok"}
    finally:
        m.stop()


def test_a_camera_latched_at_half_rate_on_wake_is_reopened_at_once(cams, monkeypatch):
    monkeypatch.setattr(monitor_mod, "WAKE_LATCH_S", 0.5)
    cams["cam1"] = [30, 14, 30]           # boot fine, latched on the wake's open, fine after a re-open
    m = _mon(cams, settle=0.3)
    m.start()
    try:
        time.sleep(1.2)
        m.sleep()
        t0 = time.time()
        m.wake()
        assert m.wait_ready(8.0) == "on"
        info = m.wake_info()
        assert info["reopens"] == 1, info
        assert time.time() - t0 < 5.0, "the wake's own check, not the watchdog's 10 s"
    finally:
        m.stop()


def test_a_dead_camera_ends_the_wake_as_failed_and_try_again_wakes_again(cams, monkeypatch):
    monkeypatch.setattr(monitor_mod, "WAKE_LATCH_S", 0.3)
    cams["cam2"] = [30, 0]                # unplugged while asleep
    done = []
    m = _mon(cams, settle=0.2, timeout=2.5)
    m.on_wake_done = done.append
    m.start()
    try:
        time.sleep(1.2)
        m.sleep()
        m.wake()
        assert m.wait_ready(6.0) == "failed"
        info = m.wake_info()
        assert info["result"] == "failed" and info["cameras"] == ["2"], info
        assert info["reopens"] <= m.wake_max_reopens
        assert done and done[-1]["result"] == "failed"
        cams["cam2"] = [30]               # plugged back in
        assert m.wake("try_again") is True
        assert m.wait_ready(5.0) == "on"
    finally:
        m.stop()


def test_the_watchdog_leaves_a_waking_or_sleeping_monitor_alone(cams, monkeypatch):
    m = _mon(cams)
    m._watchdog_period = 0.05
    m.start()
    try:
        time.sleep(1.2)
        m.sleep()
        assert m.camera_health()["1"]["stuck_count"] == 0
        cams["cam1"] = [5]                # very slow on wake: only the waker may act on it
        monkeypatch.setattr(monitor_mod, "WAKE_LATCH_S", 99)
        m.wake()
        time.sleep(1.5)
        assert m._cam_stuck_n.get(1, 0) == 0, "the watchdog counted a camera that is still waking"
    finally:
        m.stop()


def test_sleep_and_wake_never_race(cams):
    """A button and a game start at the same moment: one wake, one set of open devices."""
    m = _mon(cams)
    m.start()
    try:
        time.sleep(1.2)
        m.sleep()
        n_before = len(_FakeCap.opened)
        res = []
        ts = [threading.Thread(target=lambda: res.append(m.wake("x"))) for _ in range(4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert sorted(res) == [False, False, False, True]
        assert len(_FakeCap.opened) == n_before + 3
        assert m.wait_ready(5.0) == "on"
    finally:
        m.stop()
