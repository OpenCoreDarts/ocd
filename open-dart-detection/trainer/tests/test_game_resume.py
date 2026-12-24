"""Free-play resume after service restart — replay stats.db onto a fresh process (0.9.25)."""
import time

import numpy as np
from fastapi.testclient import TestClient

from trainer.game_resume import replay_game, base_run_id, family_run_ids
from trainer.server import create_app
from trainer.stats.store import StatsStore


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


def _app(tmp_path):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1")


def test_replay_game_match501_rebuilds_remaining_and_turn():
    """Three full visits of S20×3 (=60 each): A→B→A, then B to throw at 441/441."""
    cfg = {"players": ["A", "B"], "legs": 2, "ranked": False, "leg_starter": 0,
           "starter_mode": "off", "start": 501}
    throws = []
    for rnd in (1, 2, 3):
        for i in range(1, 4):
            throws.append({"round_idx": rnd, "dart_in_visit": i, "score": "S20",
                           "sector": 20, "ring": "single",
                           "x_mm": 0.0, "y_mm": 0.0, "voided": 0})
    g = replay_game("match501", cfg, throws)
    st = g.state()
    # A took visits 1 and 3 → −120; B took visit 2 → −60
    assert st["remaining"] == [381, 441], st["remaining"]
    assert st["current_player"] == "B", st
    assert not g.is_over


def test_replay_two_player_x01_keeps_both_players():
    """a casual 2-player 501 is mode=x01 + config.players.

    Live /game/new wraps that in MultiPlayer. Resume used make_game('x01') and
    piled every dart onto one remaining — a 2-player game came back as solo.
    """
    cfg = {"players": ["ann", "leftie"], "start": 501}
    throws = []
    for rnd, score in ((1, "T20"), (1, "T20"), (1, "T20"),   # ann −180
                       (2, "S20"), (2, "S20"), (2, "S20")):  # leftie −60
        throws.append({"round_idx": rnd, "dart_in_visit": 1, "score": score,
                       "sector": 20, "ring": "triple" if score.startswith("T") else "single",
                       "x_mm": 0.0, "y_mm": 0.0, "voided": 0})
    g = replay_game("x01", cfg, throws)
    assert list(getattr(g, "players", [])) == ["ann", "leftie"], g
    st = g.state()
    assert st.get("multiplayer") is True, st
    scores = [p.get("score") for p in st.get("per_player") or []]
    assert scores == [321, 441], scores


def test_replay_skips_voided_throws():
    # Solo x01 via make_game — use x01 mode
    throws = [
        {"round_idx": 1, "dart_in_visit": 1, "score": "T20", "sector": 20, "ring": "triple",
         "x_mm": 0, "y_mm": 0, "voided": 1},  # voided — ignore
        {"round_idx": 1, "dart_in_visit": 1, "score": "S5", "sector": 5, "ring": "single",
         "x_mm": 0, "y_mm": 0, "voided": 0},
    ]
    g = replay_game("x01", {"start": 501}, throws)
    assert g.score == 496  # only S5 counted


def test_find_resumable_and_http_resume_keeps_run_id(tmp_path):
    """Seed an active match via /game/new + throws, drop process state by new app,
    resume → same run_id, scores reconstructed."""
    app = _app(tmp_path)
    cl = TestClient(app)
    r = cl.post("/game/new", json={
        "mode": "match501", "player": "leftie",
        "config": {"players": ["leftie", "ann"], "legs": 2, "ranked": False,
                   "starter_mode": "off", "leg_starter": 0},
    })
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    # Committing one visit of three T20 for leftie through the correction path is heavy — write throws
    # directly into stats like a prior process did, then new app instance.
    store = StatsStore(str(tmp_path))
    # One visit: S20×3 = 60 for leftie (leg_starter 0)
    for i in range(1, 4):
        store.add_throw(
            run_id=run_id, round_idx=1, dart_in_visit=i, captured_ts=time.time() + i,
            score="S20", sector=20, ring="single", x_mm=1.0, y_mm=2.0, proposed_mm=None,
            source="model", corrected=False, late_add=False,
            context={"thrower": "leftie", "remaining_after": 501 - 20 * i},
        )
    store.close()

    # New process (new app) — no live game, stats still on disk
    app2 = _app(tmp_path)
    cl2 = TestClient(app2)
    assert cl2.get("/status").json().get("state") is None
    res = cl2.get("/game/resumable").json()
    assert res["ok"] and res["resumable"], res
    assert res["resumable"]["run_id"] == run_id
    assert res["resumable"]["throws_n"] == 3

    out = cl2.post("/game/resume", json={"run_id": run_id}).json()
    assert out.get("resumed") is True
    assert out["run_id"] == run_id
    st = out["state"]
    assert st["remaining"][0] == 441, st  # leftie −60
    assert st["remaining"][1] == 501, st
    assert st["current_player"] == "ann", st
    # Still active in DB
    store2 = StatsStore(str(tmp_path))
    act = [g for g in store2.games() if g["run_id"] == run_id]
    assert act and act[0]["status"] == "active"
    store2.close()


def test_abandon_marks_db_and_clears_live(tmp_path):
    cl = TestClient(_app(tmp_path))
    r = cl.post("/game/new", json={
        "mode": "x01", "player": "solo",
        "config": {"start": 501},
    })
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    ab = cl.post("/game/abandon", json={"reason": "new_game"}).json()
    assert ab["ok"] is True
    assert cl.get("/status").json().get("state") is None
    store = StatsStore(str(tmp_path))
    g = [x for x in store.games() if x["run_id"] == run_id][0]
    assert g["status"] == "abandoned"
    store.close()
    # nothing to resume
    assert cl.get("/game/resumable").json()["resumable"] is None


def test_resumable_empty_when_no_active(tmp_path):
    cl = TestClient(_app(tmp_path))
    d = cl.get("/game/resumable").json()
    assert d["ok"] and d["resumable"] is None


def test_base_run_id_and_family():
    assert base_run_id("seat-n1-session-1-p0") == "seat-n1-session-1"
    assert base_run_id("seat-n1-session-1") == "seat-n1-session-1"
    act = [
        {"run_id": "abc-p0", "started_ts": 1},
        {"run_id": "abc-p1", "started_ts": 1},
        {"run_id": "other", "started_ts": 2},
    ]
    assert set(family_run_ids(act, "abc")) == {"abc-p0", "abc-p1"}


def test_killer_random_numbers_pinned_and_resumed_identically(tmp_path):
    """F-B3: Killer with random numbers pins `numbers` in stats.db so resume deals the same board."""
    cl = TestClient(_app(tmp_path))
    r = cl.post("/game/new", json={
        "mode": "killer", "player": "alice",
        "config": {"players": ["alice", "bob", "cara"], "assign": "random", "lives": 3},
    })
    assert r.status_code == 200, r.text
    body = r.json()
    run_id = body["run_id"]
    dealt = list(body["state"]["numbers"])
    assert len(dealt) == 3

    store = StatsStore(str(tmp_path))
    rows = [g for g in store.games() if base_run_id(g["run_id"]) == run_id]
    assert rows and rows[0]["config"].get("numbers") == dealt, rows
    store.close()

    # Restart app and resume repeatedly — dealt numbers must never re-roll.
    for _ in range(3):
        cl2 = TestClient(_app(tmp_path))
        res = cl2.post("/game/resume", json={"run_id": run_id}).json()
        assert res.get("resumed") is True, res
        assert res["state"]["numbers"] == dealt


def test_tictactoe_random_grid_pinned_and_resumed_identically(tmp_path):
    """F-B4: Tic-Tac-Toe with randomize=True pins `grid` in stats.db so resume deals the same grid."""
    cl = TestClient(_app(tmp_path))
    r = cl.post("/game/new", json={
        "mode": "tictactoe", "player": "alice",
        "config": {"players": ["alice", "bob"], "randomize": True},
    })
    assert r.status_code == 200, r.text
    body = r.json()
    run_id = body["run_id"]
    dealt = list(body["state"]["grid"])
    assert len(dealt) == 9

    store = StatsStore(str(tmp_path))
    rows = [g for g in store.games() if base_run_id(g["run_id"]) == run_id]
    assert rows and rows[0]["config"].get("grid") == dealt, rows
    store.close()

    for _ in range(3):
        cl2 = TestClient(_app(tmp_path))
        res = cl2.post("/game/resume", json={"run_id": run_id}).json()
        assert res.get("resumed") is True, res
        assert res["state"]["grid"] == dealt


def test_replay_game_match501_honors_pinned_decider_starter():
    """F-B5: match501 replay applies pinned `decider_starter` at level match point (1-1 in first-to-2).

    Leg 1 started by seat 0 (A wins 170 with T20, T20, BULL); leg 2 started by seat 1 (B wins 170
    with T20, T20, BULL). Plain alternation would give leg 3 to seat 0; `decider_starter=1` must
    override to seat 1 both immediately at 1-1 and for subsequent darts in leg 3.
    """
    checkout_170 = [
        ("T20", 20, "triple"),
        ("T20", 20, "triple"),
        ("BULL", 25, "bull"),
    ]
    throws_to_decider = []
    for rnd in (1, 2):
        for i, (sc, sec, ring) in enumerate(checkout_170, 1):
            throws_to_decider.append({
                "round_idx": rnd, "dart_in_visit": i, "score": sc,
                "sector": sec, "ring": ring, "x_mm": 0.0, "y_mm": 0.0, "voided": 0,
            })

    base_cfg = {"players": ["A", "B"], "legs": 2, "ranked": True, "leg_starter": 0,
                "starter_mode": "random", "start": 170}

    # Without decider_starter (legacy rows): plain alternation hands leg 3 to seat 0 (A).
    g_legacy = replay_game("match501", base_cfg, throws_to_decider)
    assert g_legacy.state()["legs"] == [1, 1]
    assert g_legacy.leg_starter == 0 and g_legacy.state()["current_player"] == "A"

    # With decider_starter=1: overrides alternation so seat 1 (B) starts leg 3.
    g_dec = replay_game("match501", {**base_cfg, "decider_starter": 1}, throws_to_decider)
    assert g_dec.state()["legs"] == [1, 1]
    assert g_dec.leg_starter == 1 and g_dec.state()["current_player"] == "B"

    # A dart thrown in leg 3 (round 3) deducts from B (seat 1), not A (seat 0).
    leg3_throws = throws_to_decider + [{
        "round_idx": 3, "dart_in_visit": 1, "score": "T20",
        "sector": 20, "ring": "triple", "x_mm": 0.0, "y_mm": 0.0, "voided": 0,
    }]
    g_dec_mid = replay_game("match501", {**base_cfg, "decider_starter": 1}, leg3_throws)
    assert g_dec_mid.state()["remaining"] == [170, 110], g_dec_mid.state()
    assert g_dec_mid.state()["current_player"] == "B"
