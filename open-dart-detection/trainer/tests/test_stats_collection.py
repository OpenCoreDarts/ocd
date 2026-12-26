"""Every dart's game context is captured — locally
in stats.db (the source of truth) and on the central meta (the backup). Nothing is lost: undo
VOIDS instead of deleting, and a stats.db failure never costs the dart."""
import json
import math

import numpy as np
from fastapi.testclient import TestClient

from calibration.board_geometry import score_parts
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.central_client import NullCentral


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _RecordingSubmitter(NullCentral):
    configured = True               # stands in for a real central
    def __init__(self):
        self.throws = []            # (meta, throw_dir)
        self.highscores = []

    def submit_throw(self, meta, throw_dir):
        self.throws.append((meta, str(throw_dir)))

    def post_highscore(self, payload):
        self.highscores.append(payload)

    def post_elo(self, *a, **k):
        pass

    def post_events(self, *a, **k):
        pass

    def post_feedback(self, *a, **k):
        pass

    def post_calibration(self, *a, **k):
        pass

    def pending(self):
        return 0

    def get_leaderboard(self, *a, **k):
        return None

    def get_insights(self, *a, **k):
        return None

    def get_profile(self, *a, **k):
        return None


def _mm(score):
    """A board-mm point that score_parts() reads as `score` — found by search, so the test does
    not hardcode the geometry's sign/angle conventions."""
    for r in (3, 10, 60, 103, 130, 166, 190):
        for deg in range(0, 360, 3):
            x = r * math.cos(math.radians(deg))
            y = r * math.sin(math.radians(deg))
            if score_parts(x, y)[0] == score:
                return {"x": x, "y": y}
    raise AssertionError("no point scores %s" % score)


def _app(tmp_path):
    sub = _RecordingSubmitter()
    app = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                submitter=sub, telemetry_start=False))
    return app, sub, StatsStore(str(tmp_path))     # a second WAL connection for reading


def _game_metas(sub):
    return [m for m, _ in sub.throws if m.get("dart_index", 0) > 0]   # skip references


def test_target_is_stamped_pre_apply(tmp_path):
    """THE off-by-one: _throw_meta used to read current_target AFTER apply_throw, so a HIT in a
    target mode recorded the NEXT dart's target. The dart that cleared 1 must say target=1."""
    c, sub, store = _app(tmp_path)
    c.post("/game/new", json={"mode": "around_the_clock"})
    c.post("/throw", json={"confirmed_mm": _mm("S1")})     # hits the current target (1)
    c.post("/visit/new")                                   # flush the visit to central
    assert _game_metas(sub)[0]["target"] == 1              # NOT 2

    run = store.games()[0]["run_id"]
    assert store.throws(run)[0]["context"]["target"] == 1


def _leave_40(c):
    """Drive a 170 DO game to 40 remaining (/game/new forbids start=40)."""
    c.post("/throw", json={"confirmed_mm": _mm("T20")})   # 110
    c.post("/throw", json={"confirmed_mm": _mm("T20")})   # 50
    c.post("/throw", json={"confirmed_mm": _mm("S10")})   # 40
    c.post("/visit/new")


def test_x01_context_win_and_lifecycle(tmp_path):
    c, sub, store = _app(tmp_path)
    c.post("/game/new", json={"mode": "x01", "config": {"start": 170}})
    g = store.games()[0]
    assert g["status"] == "active" and g["mode"] == "x01"
    stored = g["config"]
    marks = {"clock_synced_at_start", "not_on_global"}       # what the start writes beside the settings
    assert {k: v for k, v in stored.items() if k not in marks} == {"start": 170}
    assert type(stored.get("clock_synced_at_start")) is bool
    _leave_40(c)

    r = c.post("/throw", json={"confirmed_mm": _mm("D20")})    # 40 out -> game over
    assert r.status_code == 200

    # the checkout dart is the 4th throw of the run
    ctx = store.throws(g["run_id"])[3]["context"]
    assert ctx["remaining_before"] == 40 and ctx["at_double"] is True
    assert ctx["double_target"] == "D20" and ctx["route"] == ["D20"]
    assert ctx["intent_rule"]["label"] == "D20" and ctx["intent_rule"]["source"] == "route"
    assert ctx["won"] is True and ctx["game_over"] is True and ctx["remaining_after"] == 0

    assert store.games()[0]["status"] == "finished"
    assert store.games()[0]["metric"] == 4.0                   # darts to finish

    # the same context rode to central with the game-over flush, with the true throw time
    meta = _game_metas(sub)[-1]
    assert meta["context"]["at_double"] is True and meta["context"]["won"] is True
    assert isinstance(meta["captured_ts"], float) and meta["captured_ts"] > 0
    assert meta["run_id"] == g["run_id"]                   # uploads carry the run (restore joins on it)


def test_x01_bust_and_dead_visit_darts(tmp_path):
    c, _, store = _app(tmp_path)
    c.post("/game/new", json={"mode": "x01", "config": {"start": 170}})
    _leave_40(c)
    c.post("/throw", json={"confirmed_mm": _mm("T20")})    # 60 > 40 -> bust
    c.post("/throw", json={"confirmed_mm": _mm("S5")})     # dead-visit dart

    run = store.games()[0]["run_id"]
    t1, t2 = store.throws(run)[3], store.throws(run)[4]
    assert t1["context"]["bust"] is True and t1["context"]["counted"] is True
    assert t1["context"]["remaining_after"] == 40          # the bust reverted the score
    assert t2["context"]["visit_busted"] is True
    assert t2["context"]["counted"] is False and t2["context"]["intent_rule"] is None


def test_undo_voids_not_deletes_and_is_logged(tmp_path):
    c, _, store = _app(tmp_path)
    c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 2}})
    c.post("/throw", json={"confirmed_mm": _mm("T20")})
    assert c.post("/undo").status_code == 200

    run = store.games()[0]["run_id"]
    rows = store.throws(run)
    assert len(rows) == 1 and rows[0]["voided"] == 1       # marked, NOT deleted

    # undo used to be invisible even in the event log — now it is a first-class event
    logs = [json.loads(l) for p in tmp_path.glob("events-*.jsonl")
            for l in p.read_text().splitlines()]
    assert any(e["type"] == "undo" for e in logs)


def test_correct_updates_the_row_and_its_outcome(tmp_path):
    c, _, store = _app(tmp_path)
    c.post("/game/new", json={"mode": "x01", "config": {"start": 170}})
    _leave_40(c)
    c.post("/throw", json={"confirmed_mm": _mm("T20")})    # misread -> bust
    c.post("/correct", json={"contact_mm": _mm("D20")})    # actually the winning double

    run = store.games()[0]["run_id"]
    row = store.throws(run)[3]
    assert row["score"] == "D20" and row["corrected"] == 1
    assert row["context"]["bust"] is False and row["context"]["won"] is True
    assert store.games()[0]["status"] == "finished"


def test_new_game_abandons_the_active_run(tmp_path):
    c, _, store = _app(tmp_path)
    c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 2}})
    c.post("/throw", json={"confirmed_mm": _mm("S5")})
    c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 2}})

    g1, g2 = store.games()
    assert g1["status"] == "abandoned" and g2["status"] == "active"
    assert len(store.throws(g1["run_id"])) == 1            # the abandoned dart is kept


def test_stats_failure_never_costs_the_dart(tmp_path, monkeypatch):
    """stats.db is ADDITIVE. If it breaks, the throw still scores, still lands in label.json,
    and still ships to central."""
    c, sub, _ = _app(tmp_path)
    c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 2}})

    import trainer.stats.store as store_mod

    def _boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(store_mod.StatsStore, "add_throw", _boom)
    r = c.post("/throw", json={"confirmed_mm": _mm("T20")})
    assert r.status_code == 200 and r.json()["score"] == "T20"
    c.post("/visit/new")
    assert _game_metas(sub), "central submission must survive a stats.db failure"


def test_stats_db_lands_on_out_dir_not_stage(tmp_path, mk_app):
    stage = tmp_path / "stage"
    c = TestClient(mk_app(_frames,
                              stage_dir=str(stage), telemetry_start=False))
    c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 2}})
    assert (tmp_path / "stats.db").exists()                # durable data -> the SD, never tmpfs
    assert not (stage / "stats.db").exists()


def test_raising_throw_context_never_costs_the_dart(tmp_path, monkeypatch):
    """throw_context() is pure game code, but its output is stats data — if it raises, the
    dart must still score, persist, and ship (with an empty pre-apply context)."""
    c, sub, store = _app(tmp_path)
    c.post("/game/new", json={"mode": "x01", "config": {"start": 170}})
    _leave_40(c)

    from trainer.games.x01 import X01

    def _boom(self):
        raise RuntimeError("context exploded")

    monkeypatch.setattr(X01, "throw_context", _boom)
    r = c.post("/throw", json={"confirmed_mm": _mm("D20")})
    assert r.status_code == 200 and r.json()["score"] == "D20"

    run = store.games()[0]["run_id"]
    row = store.throws(run)[3]
    assert row["context"]["won"] is True          # outcome facts still merged
    assert "remaining_before" not in row["context"]   # pre-apply half degraded to empty
    metas = [m for m, _ in sub.throws if m.get("dart_index", 0) > 0]
    assert metas and metas[-1]["captured_ts"] > 0  # game-over flush still shipped it
