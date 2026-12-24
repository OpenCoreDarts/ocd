"""State-based acceptance in shadow: DT_ACCEPT_MODE=state_shadow.

The shadow watches the board beside the motion path and LOGS what it would have done (`state_look`,
`state_visit`). It must drive nothing: the same play gives the same /poll answers and the same game
in both modes. It keeps its own board state, so a dart the motion path committed first is still a
shadow THROW (otherwise every dart would log as motion-only and the field comparison would be void).
"""
import json
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import params
from trainer.server import create_app
from trainer.state_watch import WatchConfig
from trainer.tests.test_poll_gate import _Model, _Monitor, _Sub

SPOTS = [(300, 150), (600, 150), (900, 150)]


def board(n=0, blotch=None):
    """A light board with n thin dark darts (16×200 px — a line on every camera), and optionally a
    round brighter patch of radius `blotch` (lighting: shapeless)."""
    f = {c: np.full((720, 1280, 3), 120, np.uint8) for c in (0, 1, 2)}
    for c in (0, 1, 2):
        for i in range(n):
            x, y = SPOTS[i]
            cv2.rectangle(f[c], (x, y), (x + 16, y + 200), (20, 20, 20), -1)
        if blotch:
            cv2.circle(f[c], (640, 500), blotch, (200, 200, 200), -1)
    return f


class _ShadowMon(_Monitor):
    """The fake monitor plus the watcher's three hooks. `still` is the next marker pop_still hands
    out; `still_board` is what still_frames returns for it."""

    def __init__(self):
        super().__init__()
        self.watch = None
        self.still = None
        self.still_board = None

    def enable_watch(self, config, lights_quiet_fn=None):
        self.watch = (config, lights_quiet_fn)

    def pop_still(self):
        s, self.still = self.still, None
        return s

    def still_frames(self, still, single=False):
        self.singles = getattr(self, "singles", []) + [single]
        return self.still_board


def _client(tmp_path, monkeypatch, mode):
    monkeypatch.setattr(params, "ACCEPT_MODE", mode)
    mon = _ShadowMon()
    app = create_app(str(tmp_path), capture_fn=lambda: board(0), ts_fn=lambda: "1",
                     submitter=_Sub(), throw_source=_Model(), monitor=mon)
    tc = TestClient(app)
    tc.mon = mon
    tc.pipe = app.state.test_hooks.get("pipe")
    return tc


def _rows(tmp_path, kind):
    out = []
    for p in sorted(tmp_path.glob("events-*.jsonl")):
        for line in p.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                if r.get("event") == kind or r.get("type") == kind:
                    out.append(r)
    return out


def _still(client, frames):
    client.mon.still = {"since": time.time(), "waited": 0.25}
    client.mon.still_board = frames
    return client.get("/poll").json()


def _settle(client, frames):
    client.mon._ev = frames
    return client.get("/poll").json()


@pytest.fixture
def shadow(tmp_path, monkeypatch):
    tc = _client(tmp_path, monkeypatch, "state_shadow")
    tc.post("/game/new", json={"mode": "count_up", "player": "ann"})
    tc.get("/poll")                          # first quiet tick: the shadow syncs to the live state
    return tc


def _shadow_obj(client):
    st_pipe = client.app.state.test_hooks
    pipe = st_pipe.get("pipe")
    if pipe is None:                         # older hook dicts: reach it through the monitor's owner
        raise AssertionError("test_hooks has no 'pipe'")
    return pipe.state_shadow


# ---- modes --------------------------------------------------------------------------------------

def test_motion_mode_builds_nothing_and_never_enables_the_watcher(tmp_path, monkeypatch):
    tc = _client(tmp_path, monkeypatch, "motion")
    assert tc.mon.watch is None
    assert _shadow_obj(tc) is None


def test_state_shadow_enables_the_watcher_with_the_params(shadow):
    cfg, quiet = shadow.mon.watch
    assert isinstance(cfg, WatchConfig)
    assert cfg.still_s == params.STATE_STILL_S and cfg.look_px == params.STATE_LOOK_PX
    assert quiet() is True                    # no flash, no celebration, no turn flip pending


def test_unbuilt_state_mode_reads_as_shadow(monkeypatch):
    import importlib
    monkeypatch.setenv("DT_ACCEPT_MODE", "state")
    try:
        importlib.reload(params)
        assert params.ACCEPT_MODE == "state_shadow"
    finally:
        monkeypatch.delenv("DT_ACCEPT_MODE")
        importlib.reload(params)


def test_shape_floor_is_the_live_geometry_floor():
    from model.geometry_tip import MIN_LINE_CONF
    assert params.STATE_SHAPE_CONF == MIN_LINE_CONF


# ---- what it logs -------------------------------------------------------------------------------

def test_a_dart_the_motion_path_committed_first_is_still_a_shadow_throw(shadow, tmp_path):
    r = _settle(shadow, board(1))
    assert r.get("event") is True              # the live path committed it
    _still(shadow, board(1))
    looks = _rows(tmp_path, "state_look")
    assert [(x["action"], x["final"]) for x in looks] == [("look", "throw")]
    assert looks[0]["shape_cams"] == 3 and looks[0]["state_darts"] == 0
    # the takeout closes the visit; the next quiet tick compares the two paths
    _settle(shadow, board(0))
    shadow.get("/poll")
    visits = _rows(tmp_path, "state_visit")
    assert visits and visits[-1]["both"] == 1
    assert visits[-1]["look_ms_p50"] is not None and visits[-1]["look_ms_sum"] > 0
    assert visits[-1]["motion_only"] == 0 and visits[-1]["state_only"] == 0


def test_a_dart_without_a_burst_is_a_state_only_throw(shadow, tmp_path):
    _still(shadow, board(1))                   # no settle ever fired
    looks = _rows(tmp_path, "state_look")
    assert looks and looks[-1]["final"] == "throw"
    assert _shadow_obj(shadow).state_ts and not _shadow_obj(shadow).live_ts


def test_one_look_per_state(shadow, tmp_path):
    _still(shadow, board(1))
    _still(shadow, board(1))                   # the same board on the next recheck: NONE, no row
    assert len(_rows(tmp_path, "state_look")) == 1
    sh = _shadow_obj(shadow)
    assert sh.counts["none"] == 1 and len(sh.look_ms) == 2       # the NONE look is timed too


def test_a_big_shapeless_change_is_looked_at_but_never_a_throw(shadow, tmp_path):
    _still(shadow, board(0, blotch=160))
    look = _rows(tmp_path, "state_look")[-1]
    assert look["action"] == "look" and look["shape_cams"] == 0
    assert look["final"] != "throw"
    if look["verdict"] == "throw":
        assert look["reason"] == "no_shape"


def test_a_small_shapeless_change_is_adopted(shadow, tmp_path):
    _still(shadow, board(0, blotch=22))
    look = _rows(tmp_path, "state_look")[-1]
    assert look["action"] == "adopt" and look["diff_state"] <= params._REF_ADOPT_MAX
    _still(shadow, board(0, blotch=22))        # adopted: the same picture is nothing new
    assert len(_rows(tmp_path, "state_look")) == 1


def test_a_flash_makes_the_lights_not_quiet(shadow):
    st = shadow.app.state.test_hooks["st"]
    _, quiet = shadow.mon.watch
    st.verdict_flash_at = time.time()
    assert quiet() is False
    st.verdict_flash_at = 0.0
    st.turn_pub_due = (time.time() + 1.0, "ann", st.run_id)
    assert quiet() is False


def test_a_failing_shadow_costs_the_tick_nothing(shadow, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("shape blew up")
    _shadow_obj(shadow).shape_fn = boom
    out = _still(shadow, board(1))
    assert out["event"] is False
    errs = [r for r in _rows(tmp_path, "error") if r.get("where") == "state_shadow"]
    assert errs and "shape blew up" in errs[0]["err"]


# ---- drives nothing -----------------------------------------------------------------------------

def _script(tc):
    out = [tc.post("/game/new", json={"mode": "count_up", "player": "ann"}).json().get("ok")]
    steps = [("still", board(1)), ("settle", board(1)), ("still", board(1)), ("settle", board(2)),
             ("still", board(2, blotch=22)), ("still", board(2)), ("settle", board(3)),
             ("still", board(3)), ("settle", board(0)), ("still", board(0)), ("quiet", None)]
    for kind, frames in steps:
        if kind == "settle":
            r = _settle(tc, frames)
        elif kind == "still":
            r = _still(tc, frames)
        else:
            r = tc.get("/poll").json()
        # Clock and disk readings, not behaviour: they differ between two runs whenever a
        # second boundary or a disk write falls between them.
        # run_id is minted per start and is opaque, so two boards playing the same script
        # do not share one.
        for volatile in ("fps", "camera_idle_s", "free_gb", "run_id"):
            r.pop(volatile, None)
        out.append(r)
    st = tc.app.state.test_hooks["st"]
    view = json.loads(json.dumps(tc.pipe.game_view(), default=str))
    for volatile in ("fps", "camera_idle_s", "free_gb", "run_id"):
        view.pop(volatile, None)
    out.append((st.throw_in_visit, len(st.held), st.rev, st.disputed, view))
    return out


def test_the_shadow_drives_nothing(tmp_path, monkeypatch):
    a = _script(_client(tmp_path / "m", monkeypatch, "motion"))
    b = _script(_client(tmp_path / "s", monkeypatch, "state_shadow"))
    diff = [(i, sorted(k for k in set(x) | set(y) if x.get(k) != y.get(k)) if isinstance(x, dict) else "tuple")
            for i, (x, y) in enumerate(zip(a, b)) if x != y]
    assert a == b, "steps differ (index, keys): %s" % diff
    assert _rows(tmp_path / "s", "state_look")          # and the shadow did run



# ---- the monitor's half: the FSM thread leaves a marker, nothing else ---------------------------

def _mon():
    from trainer.monitor import CameraMonitor
    m = CameraMonitor({0: "/dev/null0", 1: "/dev/null1"})     # never started: no camera is opened
    return m


def _run_watch(m, t0, t1, *, motion=0, suppress_until=0.0, img=None):
    """Tick the watcher every 0.05 s; with `img`, each camera buffers that frame at each tick (as
    the camera readers would)."""
    t = t0
    while t <= t1 + 1e-9:
        if img is not None:
            for c in m._caps:
                m._buf[c].append((t, img))
        m._watch_tick({0: (motion, t, 1), 1: (motion, t, 1)}, t, suppress_until)
        t = round(t + 0.05, 6)


def _armed(lights=lambda: True):
    m = _mon()
    m._caps = {0: None, 1: None}                        # what start() would have opened
    m.enable_watch(WatchConfig(), lights_quiet_fn=lights)
    return m


def test_monitor_never_ticks_the_watcher_until_enabled():
    m = _mon()
    assert m._watch_cfg is None and m.pop_still() is None


def test_monitor_leaves_a_still_marker_after_still_s():
    m = _armed()
    img = np.full((72, 128, 3), 90, np.uint8)
    _run_watch(m, 100.0, 100.3, img=img)
    s = m.pop_still()
    assert s is not None and s["since"] == 100.0 and not s["cut"] and not s["recheck"]
    assert set(s["frames"]) == {0, 1} and len(s["frames"][0]) == 3
    assert m.pop_still() is None                        # latest-only, popped once


def test_a_marker_keeps_its_still_frames_after_a_hand_comes_in():
    m = _armed()
    still = np.full((72, 128, 3), 90, np.uint8)
    hand = np.full((72, 128, 3), 10, np.uint8)
    _run_watch(m, 100.0, 100.3, img=still)
    _run_watch(m, 100.35, 100.6, motion=80, img=hand)   # the worker was busy; the buffer moved on
    s = m.pop_still()
    assert s is not None
    assert all(int(f.mean()) == 90 for fr in s["frames"].values() for f in fr)


def test_a_flash_after_a_short_still_leaves_a_cut_marker_with_the_pre_flash_frames():
    lit = {"on": False}
    m = _armed(lambda: not lit["on"])
    dark = np.full((72, 128, 3), 90, np.uint8)
    bright = np.full((72, 128, 3), 200, np.uint8)
    _run_watch(m, 100.0, 100.15, img=dark)              # still 0.15 s: short of still_s, past cut_min_s
    lit["on"] = True                                    # the live path's verdict flash
    _run_watch(m, 100.2, 101.0, img=bright)
    s = m.pop_still()
    assert s is not None and s["cut"] and s["since"] == 100.0
    assert all(int(f.mean()) == 90 for fr in s["frames"].values() for f in fr)
    out = m.still_frames(s)
    assert set(out) == {0, 1} and int(out[0].mean()) == 90


def test_a_flash_before_cut_min_s_leaves_no_marker():
    lit = {"on": False}
    m = _armed(lambda: not lit["on"])
    img = np.full((72, 128, 3), 90, np.uint8)
    _run_watch(m, 100.0, 100.05, img=img)               # still only 0.05 s
    lit["on"] = True
    _run_watch(m, 100.1, 101.0, img=img)
    assert m.pop_still() is None


def test_lit_lights_or_a_suppress_window_leave_no_marker():
    m = _mon()
    m.enable_watch(WatchConfig(), lights_quiet_fn=lambda: False)
    _run_watch(m, 100.0, 101.0)
    assert m.pop_still() is None
    m.enable_watch(WatchConfig(), lights_quiet_fn=lambda: True)
    _run_watch(m, 200.0, 201.0, suppress_until=202.0)
    assert m.pop_still() is None


def test_a_raising_lights_check_counts_as_lit():
    m = _mon()
    def boom():
        raise RuntimeError("st gone")
    m.enable_watch(WatchConfig(), lights_quiet_fn=boom)
    _run_watch(m, 100.0, 101.0)
    assert m.pop_still() is None


def test_still_frames_medians_without_the_burst_ledger(monkeypatch):
    from trainer import burst_ledger
    noted = []
    monkeypatch.setattr(burst_ledger, "active", lambda: True)
    monkeypatch.setattr(burst_ledger, "note", lambda *a, **k: noted.append(a))
    m = _armed()
    img = np.full((72, 128, 3), 90, np.uint8)
    _run_watch(m, 100.0, 100.3, img=img)
    s = m.pop_still()
    out = m.still_frames(s)
    assert set(out) == {0, 1} and noted == []
    one = m.still_frames(s, single=True)                # a recheck's cheap diff: the newest frame
    assert set(one) == {0, 1} and one[0].shape == img.shape
    assert m.still_frames(None) is None


def test_a_recheck_that_finds_nothing_decodes_one_frame_per_camera(shadow):
    shadow.mon.still = {"since": time.time(), "waited": 1.25, "recheck": True}
    shadow.mon.still_board = board(0)
    shadow.mon.singles = []
    shadow.get("/poll")
    assert shadow.mon.singles == [True]                 # never the 9-frame median


def test_a_recheck_that_sees_a_change_redoes_the_full_median(shadow):
    shadow.mon.still = {"since": time.time(), "waited": 1.25, "recheck": True}
    shadow.mon.still_board = board(1)
    shadow.mon.singles = []
    shadow.get("/poll")
    assert shadow.mon.singles == [True, False]


# ---- 0.11.61 diagnostics: was the board still when the lights lit? ------------------------------

def test_a_lights_on_moment_records_how_still_the_board_was():
    lit = {"on": False}
    m = _armed(lambda: not lit["on"])
    img = np.full((72, 128, 3), 90, np.uint8)
    _run_watch(m, 99.9, 99.95, motion=80, img=img)      # the dart lands
    _run_watch(m, 100.0, 100.1, motion=20, img=img)     # settling, never below still_px 12
    lit["on"] = True                                    # the live verdict flash
    _run_watch(m, 100.15, 100.4, motion=60, img=img)    # the flash's own change is not counted
    counters, lits = m.watch_diag()
    assert len(lits) == 1 and lits[0]["still_for"] == 0.0 and lits[0]["min_change"] == 20
    assert m.watch_diag()[1] == []                      # handed out once


def test_a_cut_without_enough_pre_light_frames_is_counted_as_dropped():
    lit = {"on": False}
    m = _armed(lambda: not lit["on"])
    _run_watch(m, 100.0, 100.15)                        # still, but no frame was buffered
    lit["on"] = True
    _run_watch(m, 100.2, 100.3)
    counters, _ = m.watch_diag()
    assert counters["cuts_dropped"] == 1 and m.pop_still() is None


def test_each_live_dart_gets_a_state_dart_row(shadow, tmp_path):
    lit_at = time.time() - 0.2                          # the flash lit just before the commit was seen
    shadow.mon.watch_diag = lambda: ({"cuts_dropped": 0, "markers_dropped": 0},
                                     [{"at": lit_at, "still_for": 0.0, "min_change": 18}])
    _settle(shadow, board(1))
    shadow.get("/poll")
    rows = _rows(tmp_path, "state_dart")
    assert rows and rows[-1]["dart"] == 1 and rows[-1]["min_change"] == 18 and rows[-1]["still_for"] == 0.0


def test_a_marker_dropped_for_too_few_frames_retries_on_the_next_tick():
    # 33 of 54 first looks were dropped and then silenced for recheck_s
    m = _armed()
    img = np.full((72, 128, 3), 90, np.uint8)
    _run_watch(m, 100.0, 100.25)                        # still_s reached, but no frame buffered yet
    assert m.pop_still() is None and m.watch_diag()[0]["markers_dropped"] == 1
    _run_watch(m, 100.3, 100.4, img=img)                # frames arrive: the very next ticks retry
    s = m.pop_still()
    assert s is not None and s["since"] == 100.0 and not s["recheck"]


def test_with_a_calibration_the_shape_is_the_live_geometrys_own_line(monkeypatch):
    import model.geometry_tip as gt
    from trainer.pipeline.state_shadow import shape_per_cam
    seen = []

    class _L:
        conf = 0.42

    def fake(c, cur, prev, H, U, fitters, min_conf, blob, tolerant):
        seen.append((c, fitters, blob, tolerant))
        return _L(), True
    monkeypatch.setattr(gt, "_cam_line", fake)
    f = board(1)
    out = shape_per_cam(f, board(0), geom=({0: 1, 1: 1, 2: 1}, None, 0.0))
    assert out == {0: 0.42, 1: 0.42, 2: 0.42}
    assert seen[0][1] == ("huber", "huber_shaft") and seen[0][2] == params.GEOM_BLOB and seen[0][3] is False
    assert shape_per_cam(f, board(0)) != {}            # no calibration: the plain check still answers


def test_the_pull_counts_the_missing_darts_as_padded_bounce_outs(shadow, tmp_path):
    """In shadow: one dart on the board at the pull of a 3-dart visit that
    nothing closed early is 2 padded bounce-outs, from either path's darts."""
    _settle(shadow, board(1))
    _still(shadow, board(1))
    _settle(shadow, board(0))
    shadow.get("/poll")
    v = _rows(tmp_path, "state_visit")[-1]
    assert v["reason"] == "takeout"
    assert (v["cap"], v["closed_early"], v["auto_bounces"]) == (3, False, 0)
    assert v["padded"] == 2 and v["padded_live"] == 2


def test_a_pull_that_writes_a_new_anchor_on_the_same_tick_is_still_a_takeout(shadow, tmp_path):
    """Field 0.11.70: the live path writes the empty anchor on the pull's own tick, and the
    anchor check ran first — 250 of 254 visits logged reason "anchor" with padded None."""
    _settle(shadow, board(1))
    _still(shadow, board(1))
    pipe = shadow.app.state.test_hooks["pipe"]
    pipe.st.empty_anchor = board(0).copy()               # the anchor write the pull makes
    _settle(shadow, board(0))
    shadow.get("/poll")
    v = _rows(tmp_path, "state_visit")[-1]
    assert v["reason"] == "takeout" and v["padded"] == 2 and v["padded_live"] == 2


def test_a_visit_the_game_closed_early_pads_nothing(shadow, tmp_path, monkeypatch):
    """A checkout, a bust or game over before the cap: the missing darts were never thrown."""
    monkeypatch.setattr(shadow.pipe, "preview", lambda: {"preview_visit_closed": True})
    monkeypatch.setattr(shadow.pipe, "visit_closed", lambda: True)   # no held darts in this harness
    _settle(shadow, board(1))
    _still(shadow, board(1))
    _settle(shadow, board(0))
    shadow.get("/poll")
    v = _rows(tmp_path, "state_visit")[-1]
    assert v["closed_early"] is True and v["padded"] == 0 and v["padded_live"] == 0


def test_a_closed_visit_that_opens_again_pads_again(shadow, tmp_path, monkeypatch):
    """Dart 1 read as a checkout, then corrected: the visit is open again at the pull, so the
    missing darts are padded (the flag must not latch)."""
    state = {"closed": True}
    monkeypatch.setattr(shadow.pipe, "preview", lambda: {"preview_visit_closed": state["closed"]})
    monkeypatch.setattr(shadow.pipe, "visit_closed", lambda: state["closed"])
    _settle(shadow, board(1))
    _still(shadow, board(1))
    state["closed"] = False                        # the correction
    shadow.get("/poll")
    _settle(shadow, board(0))
    shadow.get("/poll")
    v = _rows(tmp_path, "state_visit")[-1]
    assert v["closed_early"] is False and v["padded"] == 2


# ---- the guided shape check beside today's, and the throwing cadence ---------------

@pytest.mark.parametrize("env, want", [(None, "current"), ("guided", "guided"), (" Guided ", "guided"),
                                       ("tolerant", "current"), ("", "current")])
def test_state_shape_param_defaults_to_current_and_falls_back(monkeypatch, env, want):
    import importlib
    if env is None:
        monkeypatch.delenv("DT_STATE_SHAPE", raising=False)
    else:
        monkeypatch.setenv("DT_STATE_SHAPE", env)
    try:
        importlib.reload(params)
        assert params.STATE_SHAPE == want
    finally:
        monkeypatch.delenv("DT_STATE_SHAPE", raising=False)
        importlib.reload(params)


def _fake_lines(monkeypatch, table):
    """model.geometry_tip._cam_line answering table[(cam, tolerant)]; returns the calls made."""
    import model.geometry_tip as gt
    calls = []

    class _L:
        def __init__(self, conf):
            self.conf = conf

    def fake(c, cur, prev, H, U, fitters, min_conf, blob, tolerant):
        calls.append((c, fitters, tolerant))
        return _L(table[(c, tolerant)]), True
    monkeypatch.setattr(gt, "_cam_line", fake)
    return calls


GEOM = ({0: 1, 1: 1, 2: 1}, None, 0.0)


def test_guided_shape_skips_the_tolerant_pass_when_the_plain_one_passes(monkeypatch):
    from model.geometry_tip import GUIDED_FITTERS
    from trainer.pipeline.state_shadow import shape_per_cam_guided
    calls = _fake_lines(monkeypatch, {(0, False): 0.4, (1, False): 0.3, (2, False): 0.02})
    out = shape_per_cam_guided(board(1), board(0), geom=GEOM, shape_conf=0.1, min_shape_cams=2)
    assert out == {0: 0.4, 1: 0.3, 2: 0.02}
    assert [c[2] for c in calls] == [False, False, False]          # no tolerant pass at all
    assert all(c[1] == GUIDED_FITTERS for c in calls)


def test_guided_shape_runs_the_tolerant_pass_only_on_the_failing_cameras(monkeypatch):
    from trainer.pipeline.state_shadow import shape_per_cam_guided
    calls = _fake_lines(monkeypatch, {(0, False): 0.4, (1, False): 0.05, (2, False): 0.0,
                                      (1, True): 0.3, (2, True): 0.0})
    out = shape_per_cam_guided(board(1), board(0), geom=GEOM, shape_conf=0.1, min_shape_cams=2)
    assert out == {0: 0.4, 1: 0.3, 2: 0.0}
    assert [(c[0], c[2]) for c in calls if c[2]] == [(1, True), (2, True)]   # cam 0 already passed


def test_guided_shape_keeps_the_better_of_the_two_passes(monkeypatch):
    from trainer.pipeline.state_shadow import shape_per_cam_guided
    _fake_lines(monkeypatch, {(0, False): 0.08, (1, False): 0.0, (2, False): 0.0,
                              (0, True): 0.01, (1, True): 0.2, (2, True): 0.0})
    out = shape_per_cam_guided(board(1), board(0), geom=GEOM, shape_conf=0.1, min_shape_cams=2)
    assert out == {0: 0.08, 1: 0.2, 2: 0.0}


def test_guided_shape_without_a_calibration_is_the_plain_check_and_never_raises(monkeypatch):
    from trainer.pipeline.state_shadow import shape_per_cam, shape_per_cam_guided
    f, r = board(1), board(0)
    assert shape_per_cam_guided(f, r) == shape_per_cam(f, r)
    assert shape_per_cam_guided(f, r, geom=({}, None, 0.0)) == shape_per_cam(f, r)   # a broken geom: plain


def _shapes(sh, current, guided):
    sh.shape_fn = lambda frames, ref, geom=None: dict(current)
    sh.guided_shape_fn = lambda frames, ref, geom=None, shape_conf=0.1, min_shape_cams=2: dict(guided)


def test_both_shape_answers_are_logged_and_current_still_gates(shadow, tmp_path):
    sh = _shadow_obj(shadow)
    assert sh.shape_mode == "current"
    _shapes(sh, {0: 0.3, 1: 0.0, 2: 0.0}, {0: 0.3, 1: 0.4, 2: 0.0})
    _still(shadow, board(1))
    look = _rows(tmp_path, "state_look")[-1]
    assert look["action"] == "look" and look["shape_mode"] == "current"
    assert look["shape_cams"] == 1 and look["shape_guided_cams"] == 2
    assert look["shape_guided"] == {"0": 0.3, "1": 0.4, "2": 0.0} and look["shape_guided_ms"] >= 0.0
    assert look["final"] != "throw" and look["reason"] == "no_shape"   # today's answer decided


def test_guided_mode_gates_on_the_guided_answer(shadow, tmp_path):
    sh = _shadow_obj(shadow)
    sh.shape_mode = "guided"
    _shapes(sh, {0: 0.3, 1: 0.0, 2: 0.0}, {0: 0.3, 1: 0.4, 2: 0.0})
    _still(shadow, board(1))
    look = _rows(tmp_path, "state_look")[-1]
    assert look["shape_mode"] == "guided" and look["final"] == "throw" and look["reason"] is None
    assert sh.darts == 1


def test_an_adopt_row_carries_the_guided_answer_too(shadow, tmp_path):
    sh = _shadow_obj(shadow)
    _shapes(sh, {0: 0.0, 1: 0.0, 2: 0.0}, {0: 0.0, 1: 0.2, 2: 0.0})
    _still(shadow, board(0, blotch=22))
    look = _rows(tmp_path, "state_look")[-1]
    assert look["action"] == "adopt" and look["shape_cams"] == 0
    assert look["shape_guided_cams"] == 1 and "shape_guided_ms" in look and look["shape_mode"] == "current"


def test_in_guided_mode_a_guided_line_turns_an_adopt_into_a_look(shadow, tmp_path):
    sh = _shadow_obj(shadow)
    sh.shape_mode = "guided"
    _shapes(sh, {0: 0.0, 1: 0.0, 2: 0.0}, {0: 0.0, 1: 0.2, 2: 0.0})
    _still(shadow, board(0, blotch=22))
    look = _rows(tmp_path, "state_look")[-1]
    assert look["action"] == "look"
    assert look["final"] != "throw"                     # one camera is still under min_shape_cams


class _Pipe:
    """Just what StateShadow._observe reads: the live dart count, the visit and its references."""

    class _St:
        run_id = "r1"
        empty_anchor = None
        held: list = []

    def __init__(self):
        self.st = self._St()
        self.live = 0

    def darts_down_now(self):
        return self.live

    def prev_frames(self):
        return {0: 1}

    def frozen_visit_cap(self):
        return 3

    def visit_closed(self):
        return False


def _observe_darts(steps):
    """Feed (time, live darts) steps to a bare StateShadow; return its state_dart rows."""
    from trainer.pipeline.state_shadow import StateShadow
    sh = StateShadow(WatchConfig(), shape_fn=lambda *a, **k: {}, guided_shape_fn=lambda *a, **k: {})
    pipe, rows = _Pipe(), []

    def elog(kind, **kw):
        if kind == "state_dart":
            rows.append(kw)
    for t, live in steps:
        pipe.live = live
        sh._observe(pipe, t, elog)
    return rows


def test_each_live_dart_carries_its_cadence():
    guard = float(params._ANCHOR_FLASH_GUARD_S) + WatchConfig().still_s       # 2.05 s
    rows = _observe_darts([(100.0, 0), (101.0, 1), (101.0 + guard - 0.2, 2), (110.0, 3)])
    assert [(r["dart"], r["prev_dart_dt"], r["flash_blocked"]) for r in rows] == [
        (1, None, False), (2, round(guard - 0.2, 3), True), (3, round(110.0 - (101.0 + guard - 0.2), 3), False)]
    # the existing fields are all still there
    assert {"dart", "live_at", "lit_dt", "still_for", "min_change", "still_px", "cut_min_s"} <= set(rows[0])


def test_cadence_restarts_after_an_undo_and_at_a_new_visit():
    rows = _observe_darts([(100.0, 0), (101.0, 1), (103.5, 2), (104.0, 1),   # dart 2 undone
                           (104.5, 2),                                       # 3.5 s after dart 1
                           (106.0, 0),                                       # the pull: a new visit
                           (107.0, 1)])
    assert [(r["dart"], r["prev_dart_dt"], r["flash_blocked"]) for r in rows] == [
        (1, None, False), (2, 2.5, False), (2, 3.5, False), (1, None, False)]
