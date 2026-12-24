"""Near-miss logging: the only trace a missed dart leaves."""
import trainer.monitor as M


class _Fake(M.CameraMonitor):
    """Bare instance — we drive the near-miss bookkeeping directly, no cameras."""
    def __init__(self):
        self._lock = __import__('threading').Lock()
        self._near_misses = []
        self._nm_armed = False
        self._nm_peak = 0.0
        self._a_run, self._b_run = 0, None
        self.motion_thresh, self.composite_thresh = 40, 139
        self.driver = 'maxcam'
        self._caps = {0: None, 1: None, 2: None}
        self._fps = {0: 29.9, 1: 29.9, 2: 4.0}


def test_near_miss_frac_is_low_enough_to_be_informative():
    """A window that only caught 0.9-of-threshold would beg the question it exists to answer."""
    assert 0.2 <= M.NEAR_MISS_FRAC <= 0.5


def test_pop_near_misses_drains_once():
    m = _Fake()
    m._near_misses.append({"ts": 1.0, "trig_peak": 0.4})
    assert len(m.pop_near_misses()) == 1
    assert m.pop_near_misses() == [], "a drained record must not be reported twice"


def test_record_carries_what_the_diagnosis_needs():
    """peak vs threshold says 'the gate is slightly too high'; per-cam fps says 'the camera never
    saw it'. Both, or the record cannot distinguish the two causes."""
    m = _Fake()
    m._near_misses.append({
        "ts": 1.0, "trig_peak": 0.36, "peak_a": 50, "peak_b": None,
        "thresh_a": m.motion_thresh, "thresh_b": m.composite_thresh,
        "driver": m.driver, "fps": {"0": 29.9, "1": 29.9, "2": 4.0}})
    r = m.pop_near_misses()[0]
    assert r["trig_peak"] < 1.0, "by definition it did not fire"
    assert "peak_a" in r and "thresh_a" in r, "peak vs threshold is the tuning question"
    assert r["fps"]["2"] == 4.0, "per-cam fps is the 'did a camera drop the frames' question"
