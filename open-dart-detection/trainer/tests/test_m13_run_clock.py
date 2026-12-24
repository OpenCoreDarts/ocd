"""New games mint an opaque run id and record clock_synced() at start, including resume."""
import json
import re
import time

import numpy as np
from fastapi.testclient import TestClient

from trainer.games.registry import make_game
from trainer.server import create_app
from trainer.stats.store import StatsStore

_RUN = re.compile(r"^r-[0-9a-f]{24}$")


def _frames():
    frame = np.zeros((720, 1280, 3), np.uint8)
    return {0: frame, 1: frame.copy(), 2: frame.copy()}


def _app(tmp_path):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1")


def test_start_game_mints_an_opaque_id_and_records_the_probe(tmp_path, monkeypatch) -> None:
    seen = {"v": True}
    monkeypatch.setattr("trainer.pipeline.core.clock_synced", lambda: seen["v"])
    app = _app(tmp_path)
    pipe = app.state.test_hooks["pipe"]
    st = app.state.test_hooks["st"]
    store = app.state.ctx.stats
    store.new_game("pub-pi-session-9", "x01", {}, "ann", "rig", 1.0)
    pipe.start_game("x01", "ann", {"start": 501})
    first = st.run_id
    assert _RUN.fullmatch(first)
    assert st.clock_synced_at_start is True
    assert st.clock_synced_run == first
    seen["v"] = False
    pipe.start_game("x01", "ann", {"start": 501})
    assert _RUN.fullmatch(st.run_id)
    assert st.run_id != first
    assert st.clock_synced_at_start is False
    assert st.clock_synced_run == st.run_id
    rows = {g["run_id"]: g["status"] for g in store.games()}
    assert rows["pub-pi-session-9"] == "abandoned"
    assert rows[st.run_id] == "active"


def test_resume_after_restart_keeps_the_run_id_and_the_stored_clock_sample(
        tmp_path, monkeypatch) -> None:
    # The probe stays True. The resumed process reads the sample stored at the start.
    monkeypatch.setattr("trainer.pipeline.core.clock_synced", lambda: True)
    app = _app(tmp_path)
    cl = TestClient(app)
    started = cl.post("/game/new", json={
        "mode": "match501", "player": "leftie",
        "config": {"players": ["leftie", "ann"], "legs": 2, "ranked": False,
                   "starter_mode": "off", "leg_starter": 0},
    })
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    assert _RUN.fullmatch(run_id)
    st = app.state.test_hooks["st"]
    assert st.clock_synced_at_start is True and st.clock_synced_run == run_id
    store = StatsStore(str(tmp_path))
    stored = [g for g in store.games() if g["run_id"] == run_id
              or str(g["run_id"]).startswith(run_id + "-")]
    assert stored
    assert all(g["config"].get("clock_synced_at_start") is True for g in stored)
    for i in range(1, 4):
        store.add_throw(
            run_id=run_id, round_idx=1, dart_in_visit=i, captured_ts=time.time() + i,
            score="S20", sector=20, ring="single", x_mm=1.0, y_mm=2.0, proposed_mm=None,
            source="model", corrected=False, late_add=False,
            context={"thrower": "leftie", "remaining_after": 501 - 20 * i},
        )
    store.close()

    app2 = _app(tmp_path)
    cl2 = TestClient(app2)
    out = cl2.post("/game/resume", json={"run_id": run_id})
    assert out.status_code == 200, out.text
    assert out.json()["run_id"] == run_id
    st2 = app2.state.test_hooks["st"]
    assert st2.run_id == run_id
    assert st2.clock_synced_run == run_id
    assert st2.clock_synced_at_start is True


def _drop_clock_sample(store, run_id: str) -> None:
    with store._lock, store._db:
        rows = store._db.execute("SELECT run_id, config FROM games").fetchall()
        for rid, raw in rows:
            if rid != run_id and not str(rid).startswith(run_id + "-"):
                continue
            cfg = json.loads(raw or "{}")
            cfg.pop("clock_synced_at_start", None)
            store._db.execute(
                "UPDATE games SET config=? WHERE run_id=?", (json.dumps(cfg), rid))


def test_resume_of_an_unsynced_start_stays_unsynced(tmp_path, monkeypatch) -> None:
    seen = {"v": False}
    monkeypatch.setattr("trainer.pipeline.core.clock_synced", lambda: seen["v"])
    app = _app(tmp_path)
    cl = TestClient(app)
    started = cl.post("/game/new", json={
        "mode": "x01", "player": "ann", "config": {"start": 501},
    })
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    store = StatsStore(str(tmp_path))
    store.add_throw(
        run_id=run_id, round_idx=1, dart_in_visit=1, captured_ts=time.time(),
        score="S20", sector=20, ring="single", x_mm=1.0, y_mm=2.0, proposed_mm=None,
        source="model", corrected=False, late_add=False,
        context={"thrower": "ann", "remaining_after": 481},
    )
    row = next(g for g in store.games() if g["run_id"] == run_id)
    assert row["config"].get("clock_synced_at_start") is False
    store.close()
    seen["v"] = True
    app2 = _app(tmp_path)
    out = TestClient(app2).post("/game/resume", json={"run_id": run_id})
    assert out.status_code == 200, out.text
    st2 = app2.state.test_hooks["st"]
    assert st2.clock_synced_at_start is False


def test_resume_of_a_row_without_the_clock_sample_is_not_synced(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("trainer.pipeline.core.clock_synced", lambda: True)
    app = _app(tmp_path)
    cl = TestClient(app)
    started = cl.post("/game/new", json={
        "mode": "x01", "player": "ann", "config": {"start": 501},
    })
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    store = StatsStore(str(tmp_path))
    store.add_throw(
        run_id=run_id, round_idx=1, dart_in_visit=1, captured_ts=time.time(),
        score="S20", sector=20, ring="single", x_mm=1.0, y_mm=2.0, proposed_mm=None,
        source="model", corrected=False, late_add=False,
        context={"thrower": "ann", "remaining_after": 481},
    )
    _drop_clock_sample(store, run_id)
    store.close()
    app2 = _app(tmp_path)
    out = TestClient(app2).post("/game/resume", json={"run_id": run_id})
    assert out.status_code == 200, out.text
    assert app2.state.test_hooks["st"].clock_synced_at_start is False


def test_resume_board_keeps_a_covering_stamp_and_fail_closes_a_different_run(tmp_path, monkeypatch) -> None:
    seen = {"v": True}
    monkeypatch.setattr("trainer.pipeline.core.clock_synced", lambda: seen["v"])
    app = _app(tmp_path)
    pipe = app.state.test_hooks["pipe"]
    st = app.state.test_hooks["st"]
    game = make_game("match501", {"players": ["ann", "bob"], "legs": 1})
    pipe.resume_board(game, "online-m1", fresh=True)
    assert st.clock_synced_at_start is True and st.clock_synced_run == "online-m1"
    seen["v"] = False
    pipe.resume_board(
        make_game("match501", {"players": ["ann", "bob"], "legs": 1}),
        "online-m1", fresh=False)
    assert st.clock_synced_at_start is True and st.clock_synced_run == "online-m1"
    seen["v"] = True
    pipe.resume_board(
        make_game("match501", {"players": ["ann", "bob"], "legs": 1}),
        "online-other", fresh=False)
    assert st.run_id == "online-other"
    assert st.clock_synced_run == "online-other"
    assert st.clock_synced_at_start is False


def test_bull_off_and_the_match_share_one_stamp(tmp_path, monkeypatch) -> None:
    calls = {"n": 0}

    def probe() -> bool:
        calls["n"] += 1
        return calls["n"] == 1

    monkeypatch.setattr("trainer.pipeline.core.clock_synced", probe)
    app = _app(tmp_path)
    pipe = app.state.test_hooks["pipe"]
    st = app.state.test_hooks["st"]
    cfg = {"players": ["ann", "bob"], "legs": 1}
    pipe.resume_board(make_game("match501", cfg), "online-m1-bull", mode="bulloff", fresh=True)
    assert st.clock_synced_at_start is True and calls["n"] == 1
    pipe.resume_board(make_game("match501", cfg), "online-m1", fresh=True)
    assert st.run_id == "online-m1"
    assert st.clock_synced_at_start is True
    assert st.clock_synced_run == "online-m1"
    assert calls["n"] == 1
    pipe.resume_board(make_game("match501", cfg), "online-other", fresh=True)
    assert st.clock_synced_at_start is False and calls["n"] == 2
