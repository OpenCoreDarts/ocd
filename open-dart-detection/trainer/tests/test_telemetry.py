"""Rig observability: the things we will only ever know about another board's rig if it tells us.

Our own rig is debuggable over SSH. another board's is a black box, so every one of these is the ONLY
channel for the thing it carries — if it silently doesn't work, we find out the day someone says
"it's broken" and we have nothing.
"""
import base64
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.central_client import NullCentral


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class Sub(NullCentral):
    """A real-submitter stand-in (NOT NullCentral, so telemetry is wired) that records what ships."""
    configured = True               # stands in for a real central

    def __init__(self):
        self.health, self.events, self.feedback = [], [], []

    def post_health(self, payload): self.health.append(payload)
    def post_events(self, payload): self.events.append(payload)
    def post_feedback(self, payload): self.feedback.append(payload)
    def submit_throw(self, *a, **k): return None
    def post_highscore(self, *a, **k): return None
    def post_elo(self, *a, **k): return None
    def post_calibration(self, *a, **k): return None
    def get_leaderboard(self, *a, **k): return []
    def get_insights(self, *a, **k): return {}
    def get_profile(self, *a, **k): return {}
    def get_elo(self, *a, **k): return []
    def read_orientation(self, *a, **k): return {}
    def flush(self, now=None): return 0
    def pending(self): return 0


def _seed_cal(cal):
    for c in (0, 1, 2):
        d = cal / ("cam%d" % c)
        d.mkdir(parents=True)
        (d / "calibration.json").write_text(json.dumps(
            {"camera": c, "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1],
             "reproj_error_mm": 8.0 + c * 0.1,
             "wires": {"n_detected": 20, "n_interpolated": 0},
             "orientation": {"k": 0, "source": "confirmed", "resolved": True}}))


class FakeModel:
    source = "model"

    def propose(self, frames, prev=None):
        from trainer.throw_source import Proposal
        return Proposal(contact_mm={"x": 0.0, "y": 103.0}, source="model", confidence=0.9)  # T20


@pytest.fixture
def app(tmp_path):
    sub = Sub()
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    # telemetry_start=False: assert on the payloads, not on a background thread's timing
    a = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub,
                   throw_source=FakeModel(), rig_id="friend-1", calibrate_out_root=cal,
                   batch_review=True, telemetry_start=False)
    # raise_server_exceptions=False = behave like a real server: run the app's own 500 handler
    # instead of re-raising into the test. That handler IS the thing under test here.
    return TestClient(a, raise_server_exceptions=False), sub


def test_health_carries_what_you_would_ssh_in_to_find_out(app):
    cl, _ = app
    h = cl.get("/telemetry/health").json()
    assert h["rig_id"] == "friend-1"
    assert h["calibration_id"]                          # which calibration is live
    assert "version" in h and "uptime_s" in h and "free_gb" in h
    assert h["cameras"]["reproj_mm"] == {"0": 8.0, "1": 8.1, "2": 8.2}   # calibration QUALITY
    assert h["cameras"]["wires"] == {"0": 20, "1": 20, "2": 20}
    assert h["detail"]["orientation_confirmed"] is True  # else every score is a sector off
    # camera geometry: the thing that decides whether one model can serve this rig at all
    assert "azimuth_deg" in h["cameras"] and "gaps_deg" in h["cameras"]
    # unpinned onnxruntime installs drift silently across rigs — the beat must expose the version
    assert "ort" in h and (h["ort"] is None or (isinstance(h["ort"], str) and h["ort"]))


def test_errors_are_logged_and_counted_not_just_500d(app, tmp_path, monkeypatch):
    """A crash on another board's rig is invisible — they just see it stop working. Every unhandled
    exception must land in the decision log (which telemetry ships) and bump the error counter."""
    cl, _ = app
    import trainer.pipeline.core as pl

    def boom(*a, **k):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(pl, "score_parts", boom)        # blow up inside a request

    cl.post("/game/new", json={"mode": "x01"})
    cl.post("/detect")                                   # -> score_parts -> RuntimeError

    log = list(tmp_path.glob("events-*.jsonl"))[0].read_text()
    errs = [json.loads(l) for l in log.splitlines() if '"error"' in l]
    assert errs, "an unhandled exception left no trace — it is invisible on a remote rig"
    assert "kaboom" in errs[0]["exc"] and errs[0]["where"] == "/detect"
    assert "traceback" in errs[0]


def test_event_log_ships_and_the_cursor_only_advances_on_success(app, tmp_path):
    """The decision log is the ONLY thing that can explain a detection complaint remotely. A failed
    post must REPLAY, not silently skip the window that explains the problem."""
    cl, sub = app
    from trainer.telemetry import Telemetry

    cl.post("/game/new", json={"mode": "x01"})
    cl.post("/detect")                                    # -> "hold" events in the log
    log = str(list(tmp_path.glob("events-*.jsonl"))[0])

    t = Telemetry(sub, "friend-1", str(tmp_path / "calibration"), log, lambda: {}, data_dir=str(tmp_path))
    assert t.ship_events() > 0
    types = [e["type"] for e in sub.events[0]["events"]]
    assert "hold" in types and sub.events[0]["rig_id"] == "friend-1"
    assert t.ship_events() == 0                           # nothing new -> nothing re-sent

    # a FAILING post must not advance the cursor: the window replays
    class Boom(Sub):
        def post_events(self, payload): raise RuntimeError("offline")
    cl.post("/detect")
    t2 = Telemetry(Boom(), "friend-1", str(tmp_path / "calibration"), log, lambda: {},
                   data_dir=str(tmp_path))
    assert t2.ship_events() == 0                          # failed
    t3 = Telemetry(sub, "friend-1", str(tmp_path / "calibration"), log, lambda: {},
                   data_dir=str(tmp_path))
    assert t3.ship_events() > 0                           # ...and the same lines are still pending


def test_ship_events_does_not_drop_old_lines_when_over_batch(tmp_path, monkeypatch):
    """A backlog bigger than EVENT_BATCH used to post only the RECENT end and advance the cursor
    to EOF — older sampling_ab/commit lines were lost forever. Oldest-first, cursor past shipped."""
    from trainer import telemetry as tel
    monkeypatch.setattr(tel, "EVENT_BATCH", 3)
    log = tmp_path / "events-session-x.jsonl"
    lines = [json.dumps({"ts": float(i), "type": "commit", "n": i}) for i in range(10)]
    log.write_text("\n".join(lines) + "\n")
    sub = Sub()
    t = tel.Telemetry(sub, "r", str(tmp_path), str(log), lambda: {}, data_dir=str(tmp_path))
    n = t.ship_events()
    assert n == 10
    shipped = [e["n"] for batch in sub.events for e in batch["events"]]
    assert shipped == list(range(10)), "every line must ship, oldest first"
    assert t.ship_events() == 0


def test_feedback_ships_the_screen_and_the_rigs_own_context(app):
    """A report has to arrive as EVIDENCE, not as "it was weird earlier"."""
    cl, sub = app
    cl.post("/game/new", json={"mode": "x01"})
    cl.post("/detect")

    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x" * 32).decode()
    r = cl.post("/feedback", json={"text": "scored my T20 as a 5", "player": "mate",
                                   "screenshot_b64": png, "client": {"score": 441}})
    assert r.status_code == 200 and r.json()["screenshot"] is True

    p = sub.feedback[0]
    assert p["rig_id"] == "friend-1" and p["text"] == "scored my T20 as a 5"
    assert p["screenshot_b64"] == png                     # the screen they were looking at
    assert p["context"]["client"]["score"] == 441         # what the UI was showing
    assert p["context"]["health"]["rig_id"] == "friend-1"  # ...and the rig's own state
    assert any(e["type"] == "hold" for e in p["context"]["recent_events"])   # the last moments


def test_feedback_from_a_freshly_restarted_rig_still_carries_its_health(app):
    """A rig that has just restarted has NO event log yet. Reading it raised FileNotFoundError and
    took the WHOLE context down with it — health included — leaving one error string. Found on the
    live rig at deploy. Each piece of evidence must fail independently."""
    cl, sub = app
    assert cl.post("/feedback", json={"text": "broken right after boot"}).status_code == 200
    ctx = sub.feedback[0]["context"]
    assert ctx["recent_events"] == []                     # nothing logged yet — not an error
    assert ctx["health"]["rig_id"] == "friend-1"          # ...and the health survived
    assert "context_error" not in ctx


def test_feedback_without_a_screenshot_still_works(app):
    cl, sub = app
    assert cl.post("/feedback", json={"text": "just a note"}).status_code == 200
    assert "screenshot_b64" not in sub.feedback[0]


def test_a_local_only_rig_does_not_phone_home(tmp_path, mk_app):
    """No central configured = nowhere to report to. We do not invent a reason to phone home."""
    cl = TestClient(mk_app(_frames))  # NullCentral
    assert cl.get("/telemetry/health").json()["ok"] is False


def test_thermal_reads_sysfs_and_survives_missing_hardware(monkeypatch, tmp_path):
    """temp comes from sysfs (no subprocess, no video group). On a non-Pi box both reads fail and
    the beat must still go out — telemetry never costs a heartbeat."""
    from trainer.telemetry import Telemetry
    temp, throttled = Telemetry._thermal()
    assert temp is None or isinstance(temp, float)          # no sysfs: None; a Pi: a real reading
    assert throttled is None or isinstance(throttled, str)


def test_thermal_parses_a_sysfs_millidegree_value(monkeypatch):
    from trainer.telemetry import Telemetry
    import builtins
    real_open = builtins.open

    def fake_open(path, *a, **k):
        if str(path) == "/sys/class/thermal/thermal_zone0/temp":
            import io
            return io.StringIO("71345\n")
        return real_open(path, *a, **k)

    monkeypatch.setattr(builtins, "open", fake_open)
    temp, _ = Telemetry._thermal()
    assert temp == 71.3                                     # millidegrees -> °C, 1dp


def test_the_runtime_and_where_it_came_from_ride_in_detail_which_central_stores(app):
    """Central's /v1/rig-health keeps `detail` but drops unknown top-level keys, so `ort` alone
    never reached it. `ort_from` says where the runtime came from: "deps" is the packaged
    build with telemetry compiled out, "system" is whatever else is installed. The PyPI
    wheel works for development."""
    cl, _ = app
    h = cl.get("/telemetry/health").json()
    d = h["detail"]
    assert d["ort"] == h["ort"] and d["ort_from"] == h["ort_from"]
    assert d["ort_from"] in ("deps", "system", None)


def test_the_wire_refiner_rides_the_beat_top_level_and_in_detail(app):
    """Which second-look model and which mode each board runs. Top level for the new
    central's columns; `detail` too, because an old central drops unknown top-level keys but keeps
    `detail` — so the board can ship before central and nothing is lost."""
    cl, _ = app
    h = cl.get("/telemetry/health").json()
    wr = h["wire_refiner"]
    import os
    card = os.path.join(os.path.dirname(__file__), "..", "..", "data", "wire_refiner.json")
    with open(card) as f:
        version = json.load(f)["version"]
    assert wr == {"mode": "shadow", "model": version}  # the default mode; named from the file before any dart
    assert h["detail"]["wire_refiner"] == wr


def test_health_survives_a_board_without_a_refiner_or_a_broken_state():
    from trainer.telemetry import Telemetry
    for st in ({}, {"wire_refiner": None}, {"wire_refiner": "garbage"}):
        t = Telemetry(Sub(), rig_id="r", cal_dir="/nonexistent", event_log="/nonexistent",
                      state_fn=lambda st=st: st, data_dir="/tmp")
        h = t.health()
        assert h["wire_refiner"] == {"mode": "off", "model": None}
        assert h["detail"]["wire_refiner"] == h["wire_refiner"]

    def boom():
        raise RuntimeError("x")
    t = Telemetry(Sub(), rig_id="r", cal_dir="/nonexistent", event_log="/nonexistent", state_fn=boom,
                  data_dir="/tmp", refiner_fn=boom)
    assert t.health()["wire_refiner"]["mode"] == "off"


def test_a_central_that_ignores_the_new_fields_does_not_break_the_beat():
    """An old central answers 200 and drops the fields; the board must neither raise nor retry."""
    from trainer.telemetry import Telemetry

    class OldCentral(Sub):
        def post_health(self, payload):
            known = {"rig_id", "ts", "version", "model_version", "detail"}
            self.health.append({k: v for k, v in payload.items() if k in known})
    sub = OldCentral()
    t = Telemetry(sub, rig_id="r", cal_dir="/nonexistent", event_log="/nonexistent",
                  state_fn=lambda: {"wire_refiner": {"mode": "serve", "model": "wr-x"}},
                  data_dir="/tmp")
    assert t.beat() is True
    assert sub.health[0]["detail"]["wire_refiner"]["model"] == "wr-x"


def test_a_sleeping_board_sends_no_camera_rate(app):
    """Camera standby: central's fps distributions (rig_stats) would read a sleeping board's zeros
    as three slow cameras, so the beat carries no rate while the cameras are off or starting."""
    from trainer.tests.test_release_cooldown import _SpyMon
    cl, _ = app
    pipe = cl.app.state.test_hooks["pipe"]
    pipe.ctx.monitor = _SpyMon()                       # reports 30 fps on three cameras
    pipe.camera_status = lambda: {"camera_state": "on", "camera_idle_s": 0.0, "camera_sleep_in_s": None}
    assert cl.get("/telemetry/health").json()["fps"], "awake: the rate rides the beat"
    for state in ("asleep", "waking"):
        pipe.camera_status = lambda s=state: {"camera_state": s, "camera_idle_s": 0.0,
                                              "camera_sleep_in_s": None}
        assert cl.get("/telemetry/health").json()["fps"] == {}, state
