"""Stats OFF pipeline: tracked writes, exit gates, /stats/run recap fields."""
import json
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from calibration.board_geometry import score_parts
from trainer.central_client import NullCentral
from trainer.game_resume import replay_game
from trainer.server import create_app
from trainer.stats.store import StatsStore


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _Sub(NullCentral):
    configured = True

    def __init__(self):
        self.highscores = []
        self.elos = []
        self.throws = []

    def submit_throw(self, meta, throw_dir):
        self.throws.append((meta, throw_dir))

    def post_highscore(self, payload):
        self.highscores.append(payload)

    def post_elo(self, payload):
        self.elos.append(payload)

    def post_events(self, *a, **k):
        pass

    def post_feedback(self, *a, **k):
        pass

    def post_calibration(self, *a, **k):
        pass

    def post_identity_claim(self, *a, **k):
        pass

    def pending(self):
        return 0

    def get_leaderboard(self, *a, **k):
        return None

    def get_profile(self, *a, **k):
        return None


def _mm(score):
    import math
    for r in (10, 60, 103, 130, 166):
        for deg in range(0, 360, 3):
            x, y = r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg))
            if score_parts(x, y)[0] == score:
                return {"x": x, "y": y}
    raise AssertionError("no point scores %s" % score)


def _app(tmp_path, sub=None):
    sub = sub or _Sub()
    return TestClient(create_app(
        str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
        submitter=sub, telemetry_start=False)), sub


def test_all_off_game_writes_tracked_zero_and_recap_serves(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "x01", "player": "ann",
        "config": {"start": 501, "stats_off": [True]},
    })
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]

    store = StatsStore(str(tmp_path))
    rows = store.games(include_untracked=True)
    assert len(rows) == 1
    assert rows[0]["run_id"] == run_id
    assert rows[0]["tracked"] == 0
    assert store.games() == []  # default reader hides it
    store.add_throw(
        run_id=run_id, round_idx=1, dart_in_visit=1, captured_ts=2.0,
        score="S20", sector=20, ring="single", x_mm=0.0, y_mm=0.0,
        proposed_mm=None, source="model", corrected=False, late_add=False,
        context={}, model_version="m1")
    store.finish_game(run_id, 3.0, 15.0, "lower_better",
                      {"game": "x01", "darts": 15, "start": 501})
    store.close()

    body = c.get("/stats/run/%s" % run_id)
    assert body.status_code == 200, body.text
    payload = body.json()
    assert payload["tracked"] is False
    assert payload.get("stats_off") == [True]
    assert "ann" in payload["by_player"]


def test_mixed_multipass_writes_per_seat_tracked(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "count_up", "player": "Ann",
        "config": {"rounds": 1, "players": ["Ann", "Bob"], "stats_off": [False, True]},
    })
    assert r.status_code == 200, r.text
    base = r.json()["run_id"]

    store = StatsStore(str(tmp_path))
    by = {g["run_id"]: g for g in store.games(include_untracked=True)}
    assert by["%s-p0" % base]["tracked"] == 1
    assert by["%s-p1" % base]["tracked"] == 0
    assert by["%s-p1" % base]["config"].get("stats_off") == [False, True]
    # Default games() only sees the ON seat
    assert {g["run_id"] for g in store.games()} == {"%s-p0" % base}
    store.close()


def test_mixed_match501_tracked_one_keeps_stats_off_on_row(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "match501", "player": "ann",
        "config": {"players": ["ann", "bob"], "legs": 2, "start": 501,
                   "stats_off": [False, True], "starter_mode": "off", "leg_starter": 0},
    })
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    store = StatsStore(str(tmp_path))
    row = next(g for g in store.games(include_untracked=True) if g["run_id"] == run_id)
    assert row["tracked"] == 1  # not all-off
    assert row["config"]["stats_off"] == [False, True]
    store.close()


def test_record_highscore_skips_board_for_stats_off_seat():
    from trainer.pipeline.score import record_highscore

    posted = []
    finished = []

    class Sub:
        is_over = True
        won = True
        darts = 9
        finish = 40
        out = "double"
        start = 301
        metric = 9.0
        metric_kind = "lower_better"
        board_key = None
        board_metric = 9.0
        variant = None

        def state(self):
            return {"darts": 9}

    class G:
        name = "x01"
        base = "x01"
        per_player_stats = True
        players = ["Ann", "Bob"]
        games = [Sub(), Sub()]
        standings = True

    st = SimpleNamespace(
        game=G(), run_id="run-x", player="Ann",
        config={"players": ["Ann", "Bob"], "stats_off": [False, True], "start": [501, 301]})
    stats = SimpleNamespace(finish_game=lambda **kw: finished.append(kw))
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=posted.append,
        stats_safe=lambda fn: fn(), stats=stats, submitter=None,
        player_is_guest=lambda n: False)))
    # Both seats still finish in stats.db
    assert {f["run_id"] for f in finished} == {"run-x-p0", "run-x-p1"}
    # Only the ON seat posts a board row
    assert len(posted) >= 1
    assert all(p["player"] == "ann" for p in posted)
    # Board key uses sub.start (301 for Bob would be x01_301 — Bob is OFF so absent;
    # Ann's sub.start is 301 in this stub — both Sub share start=301; the point is
    # post_x01_fn must not crash on list config["start"]).
    assert any(p.get("game_mode") == "x01_301" for p in posted)


def test_post_x01_fn_uses_sub_start_not_config_list():
    """Handicapped multipass: each seat's board key / averages use sub.start."""
    from trainer.pipeline.score import record_highscore

    posted = []

    class SubAnn:
        is_over = True
        won = True
        darts = 15
        finish = 40
        out = "double"
        start = 501
        metric = 15.0
        metric_kind = "lower_better"
        board_key = None
        board_metric = 15.0
        variant = None

        def state(self):
            return {}

    class SubBob:
        is_over = True
        won = True
        darts = 9
        finish = 40
        out = "double"
        start = 301
        metric = 9.0
        metric_kind = "lower_better"
        board_key = None
        board_metric = 9.0
        variant = None

        def state(self):
            return {}

    class G:
        name = "x01"
        base = "x01"
        per_player_stats = True
        players = ["Ann", "Bob"]
        games = [SubAnn(), SubBob()]
        standings = True

    st = SimpleNamespace(
        game=G(), run_id="run-h", player="Ann",
        config={"players": ["Ann", "Bob"], "start": [501, 301]})
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=posted.append,
        stats_safe=lambda fn: None, stats=None, submitter=None,
        player_is_guest=lambda n: False)))
    modes = sorted(p["game_mode"] for p in posted if not str(p.get("run_id", "")).endswith("-fin"))
    # 501 DO is the bare "x01" board key; 301 keeps the start in the key.
    assert modes == ["x01", "x01_301"]


def test_flush_visit_skips_central_when_seat_stats_off(tmp_path):
    from trainer.pipeline.bulloff import flush_visit

    rd = tmp_path / "round-01"
    rd.mkdir()
    t1 = rd / "throw-01"
    t1.mkdir()
    submitted = []

    class Sub:
        def submit_throw(self, meta, td):
            submitted.append(td)

    st = SimpleNamespace(
        visit_buf=[{"td": str(t1), "meta": {"score": "S20", "player_id": "Bob", "corrected": False}}],
        session_dir=SimpleNamespace(name="sess-1"),
        player="Ann",
        mode="count_up",
        calibration_id="cal-1",
        last_flushed=None,
        config={"players": ["Ann", "Bob"], "stats_off": [False, True]},
        game=SimpleNamespace(players=["Ann", "Bob"]),
    )
    flush_visit(st, "rig-z", Sub())
    assert st.visit_buf == []
    assert st.last_flushed[str(t1)]["score"] == "S20"
    assert st.last_flushed[str(t1)].get("central_skipped") is True
    assert submitted == []  # no reference, no throws to central


def test_correct_after_flush_skips_central_when_seat_stats_off(tmp_path):
    """POST /correct on a flushed Stats OFF dart must not be the first central upload."""
    c, sub = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "count_up", "player": "bob",
        "config": {"rounds": 1, "stats_off": [True]},
    })
    assert r.status_code == 200, r.text
    for _ in range(3):
        assert c.post("/throw", json={
            "confirmed_mm": {"x": 0.0, "y": 110.0},
            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
        }).status_code == 200
    st = c.app.state.ctx.st
    assert st.finished
    assert st.last_flushed  # local flush happened
    assert sub.throws == []  # flush skipped central
    assert all(m.get("central_skipped") for m in st.last_flushed.values())
    r = c.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}})
    assert r.status_code == 200, r.text
    assert sub.throws == []  # correction must not invent the first upload


def test_undo_after_flush_skips_central_when_seat_stats_off(tmp_path):
    """POST /undo of a flushed Stats OFF dart must not void a throw central never got."""
    c, sub = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "count_up", "player": "bob",
        "config": {"rounds": 1, "stats_off": [True]},
    })
    assert r.status_code == 200, r.text
    for _ in range(3):
        assert c.post("/throw", json={
            "confirmed_mm": {"x": 0.0, "y": 110.0},
            "proposed_mm": {"x": 0.0, "y": 110.0}, "source": "model",
        }).status_code == 200
    assert sub.throws == []
    r = c.post("/undo")
    assert r.status_code == 200, r.text
    assert sub.throws == []  # no removed_dart void to central


def test_flush_visit_still_submits_when_seat_stats_on(tmp_path):
    from trainer.pipeline.bulloff import flush_visit

    rd = tmp_path / "round-02"
    rd.mkdir()
    t1 = rd / "throw-01"
    t1.mkdir()
    submitted = []

    class Sub:
        def submit_throw(self, meta, td):
            submitted.append(meta.get("ring") or meta.get("score"))

    st = SimpleNamespace(
        visit_buf=[{"td": str(t1), "meta": {"score": "T20", "player_id": "Ann", "corrected": False}}],
        session_dir=SimpleNamespace(name="sess-1"),
        player="Ann",
        mode="count_up",
        calibration_id="cal-1",
        last_flushed=None,
        config={"players": ["Ann", "Bob"], "stats_off": [False, True]},
        game=SimpleNamespace(players=["Ann", "Bob"]),
    )
    flush_visit(st, "rig-z", Sub())
    assert submitted[0] == "reference"
    assert "T20" in submitted


def test_leg_complete_skips_board_for_stats_off_winner(tmp_path):
    c, sub = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "match501", "player": "ann",
        "config": {
            "players": ["ann", "bob"], "legs": 2, "start": 40,
            "stats_off": [True, False], "starter_mode": "off", "leg_starter": 0,
        },
    })
    assert r.status_code == 200, r.text
    # ann (OFF) starts and checkouts D20 → leg_complete must NOT post
    d = c.post("/throw", json={"confirmed_mm": _mm("D20")}).json()
    assert any(e["type"] == "leg_complete" for e in d["events"])
    assert sub.highscores == []


def test_leg_complete_posts_for_stats_on_winner(tmp_path):
    c, sub = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "match501", "player": "ann",
        "config": {
            "players": ["ann", "bob"], "legs": 2, "start": 40,
            "stats_off": [False, True], "starter_mode": "off", "leg_starter": 0,
        },
    })
    assert r.status_code == 200, r.text
    d = c.post("/throw", json={"confirmed_mm": _mm("D20")}).json()
    assert any(e["type"] == "leg_complete" for e in d["events"])
    legs1 = [p for p in sub.highscores if str(p.get("run_id", "")).endswith("-l1")]
    assert legs1 and legs1[0]["player"] == "ann"
    assert legs1[0]["game_mode"] == "x01_40"


def test_resume_replays_mixed_stats_off_match501(tmp_path):
    """Mixed match501 (tracked=1 + stats_off) still resumes after restart."""
    c, _ = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "match501", "player": "leftie",
        "config": {
            "players": ["leftie", "ann"], "legs": 2, "ranked": False,
            "starter_mode": "off", "leg_starter": 0, "start": 501,
            "stats_off": [False, True],
        },
    })
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]

    store = StatsStore(str(tmp_path))
    for i in range(1, 4):
        store.add_throw(
            run_id=run_id, round_idx=1, dart_in_visit=i, captured_ts=float(i),
            score="S20", sector=20, ring="single", x_mm=1.0, y_mm=2.0,
            proposed_mm=None, source="model", corrected=False, late_add=False,
            context={"thrower": "leftie", "remaining_after": 501 - 20 * i},
        )
    store.close()

    app2 = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                      telemetry_start=False)
    cl2 = TestClient(app2)
    res = cl2.get("/game/resumable").json()
    assert res["ok"] and res["resumable"], res
    assert res["resumable"]["run_id"] == run_id

    out = cl2.post("/game/resume", json={"run_id": run_id}).json()
    assert out.get("resumed") is True
    st = out["state"]
    assert st["remaining"][0] == 441
    assert st["remaining"][1] == 501
    assert app2.state.test_hooks["st"].config["stats_off"] == [False, True]


def test_replay_game_keeps_stats_off_in_config():
    cfg = {"players": ["A", "B"], "legs": 2, "start": 501, "stats_off": [True, False],
           "leg_starter": 0, "starter_mode": "off", "ranked": False}
    throws = []
    for rnd in (1, 2):
        for i in range(1, 4):
            throws.append({"round_idx": rnd, "dart_in_visit": i, "score": "S20",
                           "sector": 20, "ring": "single",
                           "x_mm": 0.0, "y_mm": 0.0, "voided": 0})
    g = replay_game("match501", cfg, throws)
    assert not g.is_over
    # Config must survive for later gates / resume UI
    assert cfg["stats_off"] == [True, False]


# --- 2v2 teams: never solo highscores / Elo; per-seat stats_off still gates central throws ---

TEAMS = [["Ann", "Cat"], ["Bob", "Dan"]]
TEAM_PLAYERS = ["Ann", "Bob", "Cat", "Dan"]  # canonical throw order A1→B1→A2→B2


def test_record_highscore_skips_board_for_party_modes():
    """Gotcha/Killer/Tic-Tac-Toe write stats.db finish rows but never post_board."""
    from trainer.games.gotcha import Gotcha
    from trainer.pipeline.score import record_highscore

    posted, finished = [], []
    g = Gotcha.init({"players": ["Ann", "Bob"], "target": 301})
    g._over = True
    g._winner = 0
    g.scores = [301, 120]
    st = SimpleNamespace(
        game=g, run_id="run-gotcha", player="Ann",
        config={"players": ["Ann", "Bob"], "target": 301})
    stats = SimpleNamespace(finish_game=lambda **kw: finished.append(kw))
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=posted.append,
        stats_safe=lambda fn: fn(), stats=stats, submitter=None,
        player_is_guest=lambda n: False, elog=lambda *a, **k: None)))
    assert finished  # per-seat stats.db finish
    assert posted == []


def test_record_highscore_skips_board_for_golf_solo_and_multiplayer():
    """Golf is NO_BOARD (not shared-state): MultiPlayer wrap, stats.db only, never boards."""
    from trainer.games.golf import Golf
    from trainer.games.multiplayer import MultiPlayer
    from trainer.pipeline.score import record_highscore

    posted, finished = [], []
    solo = Golf.init({"holes": 1})
    solo._over = True
    solo.total = 4
    solo.hole_scores = [4]
    st = SimpleNamespace(
        game=solo, run_id="run-golf-solo", player="Ann",
        config={"holes": 1})
    stats = SimpleNamespace(finish_game=lambda **kw: finished.append(kw))
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=posted.append,
        stats_safe=lambda fn: fn(), stats=stats, submitter=None,
        player_is_guest=lambda n: False, elog=lambda *a, **k: None)))
    assert finished and posted == []

    posted.clear()
    finished.clear()
    mp = MultiPlayer.init_from("golf", ["Ann", "Bob"], {"holes": 1})
    for sub in mp.games:
        sub._over = True
        sub.total = 3
        sub.hole_scores = [3]
    st = SimpleNamespace(
        game=mp, run_id="run-golf-mp", player="Ann",
        config={"players": ["Ann", "Bob"], "holes": 1})
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=posted.append,
        stats_safe=lambda fn: fn(), stats=stats, submitter=None,
        player_is_guest=lambda n: False, elog=lambda *a, **k: None)))
    assert {f["run_id"] for f in finished} == {"run-golf-mp-p0", "run-golf-mp-p1"}
    assert posted == []


def test_record_highscore_skips_board_and_elo_when_teams():
    """config.teams ⇒ never post_board / post_elo even if ranked somehow slipped through."""
    from trainer.pipeline.score import record_highscore

    posted, elos, finished = [], [], []

    class G:
        name = "match501"
        ranked = True  # would otherwise Elo — teams must still refuse
        result = (["Ann", "Cat"], ["Bob", "Dan"])
        legs_to_win = 2
        legs = [2, 0]
        games = []
        players = list(TEAM_PLAYERS)
        per_player_stats = False
        metric = 0.0
        metric_kind = "higher_better"

        def state(self):
            return {"legs": self.legs}

    st = SimpleNamespace(
        game=G(), run_id="run-2v2", player="Ann",
        config={"players": TEAM_PLAYERS, "teams": TEAMS, "legs": 2})
    stats = SimpleNamespace(finish_game=lambda **kw: finished.append(kw),
                            patch_summary=lambda *a, **k: None)
    sub = SimpleNamespace(post_elo=lambda payload: elos.append(payload))
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=posted.append,
        stats_safe=lambda fn: fn(), stats=stats, submitter=sub,
        player_is_guest=lambda n: False, elog=lambda *a, **k: None)))
    assert finished  # local stats.db finish still happens
    assert posted == []
    assert elos == []


def test_record_highscore_skips_cricket_board_when_teams():
    """Real Cricket 2v2: side arrays length 2; seats 2–3 must finish without IndexError."""
    from trainer.games.cricket import Cricket
    from trainer.pipeline.score import record_highscore

    posted, finished = [], []
    g = Cricket.init({
        "players": TEAM_PLAYERS, "teams": TEAMS, "variant": "score",
    })
    assert len(g.players) == 4
    assert len(g.points) == 2  # side rows — not one per seat
    assert g.teams is not None
    # Seats Cat/Dan (2/3) must resolve via _side before any finish_game call.
    for seat in range(4):
        g.player_metric(seat)
        g.player_view(seat)

    st = SimpleNamespace(
        game=g, run_id="run-cricket-2v2", player="Ann",
        config={"players": list(g.players), "teams": [list(t) for t in g.teams],
                "variant": "score"})
    stats = SimpleNamespace(finish_game=lambda **kw: finished.append(kw))
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=posted.append,
        stats_safe=lambda fn: fn(), stats=stats, submitter=None,
        player_is_guest=lambda n: False)))
    runs = {f["run_id"] for f in finished}
    assert runs == {
        "run-cricket-2v2",
        "run-cricket-2v2-p0", "run-cricket-2v2-p1",
        "run-cricket-2v2-p2", "run-cricket-2v2-p3",
    }
    assert posted == []


def test_record_highscore_skips_cricket_board_for_random_and_hidden():
    """Random/Hidden Cricket writes stats.db finish rows but never post_board."""
    from trainer.games.cricket import Cricket
    from trainer.pipeline.score import record_highscore

    posted, finished = [], []
    targets = [18, 14, 11, 9, 5, 2, "Bull"]
    g = Cricket.init({
        "players": ["Ann", "Bob"], "variant": "score",
        "targets_mode": "random", "targets": targets,
    })
    g._over = True
    g._winner = 0
    for ti in range(7):
        g.marks[0][ti] = 3
    g.points[0] = 40
    st = SimpleNamespace(
        game=g, run_id="run-cricket-random", player="Ann",
        config={"players": ["Ann", "Bob"], "variant": "score",
                "targets_mode": "random", "targets": targets})
    stats = SimpleNamespace(finish_game=lambda **kw: finished.append(kw))
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=posted.append,
        stats_safe=lambda fn: fn(), stats=stats, submitter=None,
        player_is_guest=lambda n: False)))
    assert finished  # shared + per-seat stats.db finish
    assert posted == []

    # Hidden likewise.
    posted.clear()
    finished.clear()
    h = Cricket.init({
        "players": ["Ann", "Bob"], "variant": "noscore",
        "targets_mode": "hidden", "targets": targets,
    })
    h._over = True
    h._winner = 0
    for ti in range(7):
        h.marks[0][ti] = 3
    st.game = h
    st.config = {"players": ["Ann", "Bob"], "variant": "noscore",
                 "targets_mode": "hidden", "targets": targets}
    st.run_id = "run-cricket-hidden"
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=posted.append,
        stats_safe=lambda fn: fn(), stats=stats, submitter=None,
        player_is_guest=lambda n: False)))
    assert finished
    assert posted == []


def test_leg_complete_skips_board_when_teams(tmp_path):
    """Mid-match 2v2 leg win must never post_x01_finish onto solo boards."""
    c, sub = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "match501", "player": "Ann",
        "config": {
            "players": TEAM_PLAYERS, "teams": TEAMS, "legs": 2, "start": 40,
            "ranked": False, "starter_mode": "off", "leg_starter": 0,
        },
    })
    assert r.status_code == 200, r.text
    # Ann (team 0) checkouts D20 → leg_complete, match not over
    d = c.post("/throw", json={"confirmed_mm": _mm("D20")}).json()
    assert any(e["type"] == "leg_complete" for e in d["events"]), d["events"]
    assert sub.highscores == []
    assert sub.elos == []


def test_teams_deciding_game_over_skips_board(tmp_path):
    """First-to-1 2v2 checkout is game_over (legged) — still no solo board row."""
    c, sub = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "match501", "player": "Ann",
        "config": {
            "players": TEAM_PLAYERS, "teams": TEAMS, "legs": 1, "start": 40,
            "ranked": False, "starter_mode": "off", "leg_starter": 0,
        },
    })
    assert r.status_code == 200, r.text
    d = c.post("/throw", json={"confirmed_mm": _mm("D20")}).json()
    assert any(e["type"] == "game_over" for e in d["events"]), d["events"]
    assert sub.highscores == []
    assert sub.elos == []


def _shared_leg(tmp_path, mode, **cfg):
    """Ann and Cat take 501 in nine darts, six of them Ann's. Returns (client, store, run id)."""
    c, _sub = _app(tmp_path)
    r = c.post("/game/new", json={"mode": mode, "player": "Ann", "config": {
        "players": TEAM_PLAYERS, "teams": TEAMS, "start": 501, **cfg}})
    assert r.status_code == 200, r.text
    low = ["S1"] * 3
    for visit in (["T20"] * 3, low, ["T20"] * 3, low, ["T20", "T19", "D12"]):
        for bed in visit:
            d = c.post("/throw", json={"confirmed_mm": _mm(bed)}).json()
        c.post("/visit/new")
    assert d["state"]["is_over"] and d["state"]["winner_team"] == 0
    return c, StatsStore(str(tmp_path)), r.json()["run_id"]


ONE_GAME = ("x01", {})
WITH_LEGS = ("match501", {"legs": 1, "ranked": False, "starter_mode": "off"})


@pytest.mark.parametrize("mode,cfg", [ONE_GAME, WITH_LEGS], ids=["one game", "with legs"])
def test_a_finished_two_against_two_is_finished_in_the_statistics(tmp_path, mode, cfg):
    """The rows of one game without legs stayed open, and the next game made them `abandoned`."""
    c, store, run = _shared_leg(tmp_path, mode, **cfg)
    c.post("/game/new", json={"mode": "count_up", "player": "Ann", "config": {}})
    rows = [g for g in store.games(include_untracked=True) if g["run_id"].startswith(run)]
    assert rows and {g["status"] for g in rows} == {"finished"}
    assert all(g["summary"]["teams"] == TEAMS and g["summary"]["winner_team"] == 0 for g in rows)
    store.close()


@pytest.mark.parametrize("mode,cfg", [ONE_GAME, WITH_LEGS], ids=["one game", "with legs"])
def test_a_leg_two_players_share_is_nobodys_best_leg(tmp_path, mode, cfg):
    """Ann threw six of the pair's nine darts: no "501 in 6 darts" on her page or her result. What
    she threw herself counts: her average, and her finish."""
    c, store, run = _shared_leg(tmp_path, mode, **cfg)
    page = c.get("/stats/player", params={"player": "ann", "mode": mode + ":501_do"}).json()
    said = json.dumps(page)
    assert "best leg" not in said and "high checkout 141" in said
    darts = [t for s in page["sections"] for b in s["blocks"] if b["kind"] == "tiles"
             for t in b["items"] if t["label"] == "Darts / leg"]
    assert darts and darts[0]["value"] is None
    from trainer.stats import recap
    body = recap.build_recap(store, run)
    hero = body["by_player"]["ann"]["hero"]
    assert hero["value"] == 160.5                              # 180 + 141 in six darts
    assert "perfect" not in json.dumps(body) and "won in" not in json.dumps(body)
    if body.get("match"):
        assert {p["fastest_leg"] for p in body["match"]["players"]} == {None}
    store.close()


def test_flush_visit_teams_mixed_stats_off_skips_only_off_seat(tmp_path):
    """Inside 2v2, Stats OFF skips central; Stats ON still submit_throw."""
    from trainer.pipeline.bulloff import flush_visit

    rd_off = tmp_path / "round-01"
    rd_on = tmp_path / "round-02"
    for rd in (rd_off, rd_on):
        rd.mkdir()
        (rd / "throw-01").mkdir()

    submitted = []

    class Sub:
        def submit_throw(self, meta, td):
            submitted.append((meta.get("player_id"), meta.get("score") or meta.get("ring")))

    cfg = {
        "players": TEAM_PLAYERS, "teams": TEAMS,
        # canonical: Ann ON, Bob ON, Cat OFF, Dan ON
        "stats_off": [False, False, True, False],
    }
    game = SimpleNamespace(players=list(TEAM_PLAYERS))

    # Cat (OFF) visit — skip central
    st_off = SimpleNamespace(
        visit_buf=[{"td": str(rd_off / "throw-01"),
                    "meta": {"score": "S20", "player_id": "Cat", "corrected": False}}],
        session_dir=SimpleNamespace(name="sess-t"),
        player="Ann", mode="match501", calibration_id="cal-1", last_flushed=None,
        config=cfg, game=game,
    )
    flush_visit(st_off, "rig-z", Sub())
    assert submitted == []
    assert st_off.last_flushed[str(rd_off / "throw-01")].get("central_skipped") is True

    # Ann (ON) visit — still uploads
    st_on = SimpleNamespace(
        visit_buf=[{"td": str(rd_on / "throw-01"),
                    "meta": {"score": "T20", "player_id": "Ann", "corrected": False}}],
        session_dir=SimpleNamespace(name="sess-t"),
        player="Ann", mode="match501", calibration_id="cal-1", last_flushed=None,
        config=cfg, game=game,
    )
    flush_visit(st_on, "rig-z", Sub())
    assert submitted[0][1] == "reference"
    assert ("Ann", "T20") in submitted


def test_teams_mixed_stats_off_preserves_config_on_row(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/game/new", json={
        "mode": "match501", "player": "Ann",
        "config": {
            "players": TEAM_PLAYERS, "teams": TEAMS, "legs": 2, "start": 501,
            "stats_off": [False, False, True, False],  # Cat OFF
            "starter_mode": "off", "leg_starter": 0, "ranked": False,
        },
    })
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    store = StatsStore(str(tmp_path))
    row = next(g for g in store.games(include_untracked=True) if g["run_id"] == run_id)
    assert row["tracked"] == 1
    assert row["config"]["teams"] == TEAMS
    assert row["config"]["stats_off"] == [False, False, True, False]
    store.close()
