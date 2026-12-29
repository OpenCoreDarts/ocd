"""Camera standby through the trainer.

A fake monitor stands in for the cameras (the real sleep/wake is test_camera_sleep_wake.py); these
drive the routes, the decision loop and the standby timer."""
import pytest

from trainer.camera_standby import CameraStandby
from trainer.tests.test_match_port import _Port
from trainer.tests.test_release_cooldown import _SpyMon, _dart, _rig

JSON = {"Content-Type": "application/json"}


class _SleepyMon(_SpyMon):
    """The spy monitor with a camera state. `auto_ready`: a wake finishes when waited for."""

    def __init__(self, auto_ready=True):
        super().__init__()
        self.state, self.auto_ready = "on", auto_ready
        self.calls: list = []
        self.on_wake_done = None

    @property
    def camera_state(self):
        return self.state

    def sleep(self, reason="timer"):
        self.calls.append(("sleep", reason))
        if self.state == "asleep":
            return False
        self.state = "asleep"
        return True

    def wake(self, trigger="request"):
        self.calls.append(("wake", trigger))
        if self.state not in ("asleep", "failed"):
            return False
        self.state = "waking"
        return True

    def wait_ready(self, timeout_s=None):
        if self.state == "waking" and self.auto_ready:
            self.state = "on"
            if self.on_wake_done:
                self.on_wake_done({"result": "ready", "trigger": "x", "ms": 1200, "reopens": 0})
        return self.state

    def wake_info(self):
        return {}


class _Clock:
    def __init__(self):
        self.t = 5000.0

    def __call__(self):
        return self.t


def _app(tmp_path, minutes=15, auto_ready=True):
    mon = _SleepyMon(auto_ready=auto_ready)
    seen = []
    cl, st, pipe = _rig(tmp_path, mon)
    clk = _Clock()
    pipe.standby = CameraStandby(minutes, 30, clock=clk)
    mon.on_wake_done = pipe._on_wake_done
    real_capture = pipe.ctx.capture_fn

    def capture():
        seen.append(mon.state)                # what state the cameras were in at each capture
        return real_capture()
    pipe.ctx.capture_fn = capture
    return cl, st, pipe, mon, clk, seen


def _end_game(cl, st):
    st.game = None                           # no game in progress (the start screen)


def test_a_start_screen_left_open_still_falls_asleep(tmp_path):
    """A screen left on the start screen polls /status and /poll forever — that
    must not keep the cameras awake (neither renews a lease nor touches the timer)."""
    cl, st, pipe, mon, clk, _ = _app(tmp_path, minutes=15)
    _end_game(cl, st)
    for _ in range(16):
        clk.t += 60
        cl.get("/status")
        cl.get("/poll")
    assert mon.state == "asleep", mon.calls
    assert cl.get("/status").json()["camera_state"] == "asleep"


def test_game_new_wakes_the_cameras_before_its_reference_capture(tmp_path):
    cl, st, pipe, mon, clk, seen = _app(tmp_path)
    _end_game(cl, st)
    mon.state = "asleep"
    seen.clear()
    r = cl.post("/game/new", json={"mode": "count_up", "player": "ann", "config": {"rounds": 3}})
    assert r.status_code == 200, r.text
    assert ("wake", "game_new") in mon.calls
    assert seen and seen[0] == "on", "the reference was captured from awake cameras"


def test_detect_wakes_and_waits_and_refuses_while_not_ready(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path, auto_ready=False)
    mon.state = "asleep"
    r = cl.post("/detect")
    assert r.status_code == 503 and ("wake", "detect") in mon.calls
    mon.auto_ready = True
    mon.state = "asleep"
    assert cl.post("/detect").status_code == 200


def test_an_online_seat_wakes_the_cameras(tmp_path):
    from trainer.games.registry import make_game
    cl, st, pipe, mon, clk, seen = _app(tmp_path)
    _end_game(cl, st)
    mon.state = "asleep"
    seen.clear()
    pipe.resume_board(make_game("match501", {"players": ["a", "b"], "legs": 1}), "online-m1")
    assert ("wake", "online_seat") in mon.calls and seen[0] == "on"


def test_a_calibration_request_wakes_and_holds_the_cameras(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    _end_game(cl, st)
    mon.state = "asleep"
    cl.post("/calibrate/drift")              # whatever it answers without a calibration
    assert ("wake", "calibrating") in mon.calls
    with pipe.cameras_busy("calibrating"):
        assert pipe.camera_busy() == "calibrating"
        r = cl.post("/cameras/sleep", headers=JSON)
        assert r.status_code == 409 and r.json()["reason"] == "calibrating"
    assert pipe.camera_busy() is None


def test_no_dart_scores_while_the_cameras_are_waking(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    mon.state = "waking"
    mon.arm(_dart(), landed_at=7.0, peak=300)
    out = pipe.decide_once()
    assert out["event"] is False and out.get("camera_state") == "waking"
    assert st.held == []


def test_a_sleep_forgets_the_pre_sleep_board(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    _end_game(cl, st)
    st.empty_anchor = {"0": "old"}
    assert cl.post("/cameras/sleep", headers=JSON).status_code == 200
    assert st.empty_anchor is None and st.ref_frames is None, "a woken board starts like a booted one"


def test_status_reports_the_state_and_keeps_the_per_camera_dict(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    _end_game(cl, st)
    j = cl.get("/status").json()
    assert j["camera_state"] == "on" and isinstance(j["cameras"], dict)
    assert j["camera_sleep_in_s"] == 15 * 60
    cl.post("/cameras/sleep", headers=JSON)
    assert cl.get("/status").json()["camera_state"] == "asleep"
    mon.auto_ready = False
    assert cl.post("/cameras/wake", headers=JSON).json()["camera_state"] == "waking"


@pytest.mark.parametrize("path", ["/camera/0.jpg", "/camera/0/overlay.jpg"])
def test_a_missing_picture_says_what_the_cameras_are_doing(tmp_path, path):
    """The Cameras page tells a sleeping camera from a dead one by this."""
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    _end_game(cl, st)
    mon.latest = lambda cam=None: {}
    cl.post("/cameras/sleep", headers=JSON)
    r = cl.get(path)
    assert r.status_code == 503 and r.headers["x-camera-state"] == "asleep"
    mon.auto_ready = False
    cl.post("/cameras/wake", headers=JSON)
    assert cl.get(path).headers["x-camera-state"] == "waking"


@pytest.mark.parametrize("busy", ["game", "held", "online"])
def test_the_button_is_refused_while_a_game_is_on(tmp_path, busy):
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    if busy != "game":
        _end_game(cl, st)
    if busy == "held":
        st.held.append({"proposed": None})
    if busy == "online":
        pipe.ctx.match_port = _Port()
    r = cl.post("/cameras/sleep", headers=JSON)
    assert r.status_code == 409 and r.json()["reason"] == busy and r.json()["detail"] == "a game is on"
    assert mon.state == "on"


def test_the_button_works_with_the_timer_off_and_over_a_passive_lease(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path, minutes=0)
    _end_game(cl, st)
    cl.get("/motion.jpg")                    # a picture a moment ago: a lease, not a refusal
    r = cl.post("/cameras/sleep", headers=JSON)
    assert r.status_code == 200 and r.json()["camera_state"] == "asleep"
    assert pipe.standby.live_leases() == []
    assert r.json()["camera_sleep_in_s"] is None


def test_the_buttons_need_a_json_post(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    _end_game(cl, st)
    assert cl.request("POST", "/cameras/sleep", raw=True).status_code == 415
    assert cl.request("POST", "/cameras/wake", content=b"x",
                      headers={"Content-Type": "text/plain"}, raw=True).status_code == 415
    assert mon.state == "on"


def test_a_picture_never_wakes_sleeping_cameras(tmp_path):
    """The relay can ask for /camera/<n>.jpg from outside the room: it keeps awake cameras awake,
    it never opens an idle board's cameras."""
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    _end_game(cl, st)
    mon.state = "asleep"
    cl.get("/camera/0.jpg")
    cl.get("/camera/0/overlay.jpg")
    cl.get("/motion.jpg")
    assert not [c for c in mon.calls if c[0] == "wake"]


def test_the_wake_is_logged_with_its_time_to_ready(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    _end_game(cl, st)
    rows = []
    real = pipe.ctx.elog
    pipe.ctx.elog = lambda ev, **k: (rows.append((ev, k)), real(ev, **k))
    mon.state = "asleep"
    pipe.ensure_cameras("button")
    kinds = [r[0] for r in rows]
    assert "camera_wake_start" in kinds and "camera_wake" in kinds
    assert dict(rows)["camera_wake"]["ms"] == 1200
