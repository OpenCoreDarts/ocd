"""Generic opening-phase routing & handover (Killer weak-hand claim + Bull-Off).

Assign=claim opens killer_claim; throws hand over to Killer with
exact claimed numbers; stats.db opens only on handover; resume keeps those numbers.
"""
import math

import numpy as np
from fastapi.testclient import TestClient

from calibration.board_geometry import score_parts
from trainer.pipeline.opening import opening_phase_for
from trainer.server import create_app
from trainer.stats.store import StatsStore


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _mm(score):
    for r in (10, 60, 103, 130, 166):
        for deg in range(0, 360, 3):
            x, y = r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg))
            if score_parts(x, y)[0] == score:
                return {"x": x, "y": y}
    raise AssertionError("no point scores %s" % score)


def _cl(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 telemetry_start=False))


def _start_claim(cl, players, **extra):
    cfg = {"players": list(players), "lives": 3, "assign": "claim", **extra}
    return cl.post("/game/new", json={
        "mode": "killer", "player": players[0], "config": cfg})


def _throw(cl, score):
    return cl.post("/throw", json={"confirmed_mm": _mm(score)})


# --- opening_phase_for -----------------------------------------------------------------


def test_opening_phase_for_killer_claim():
    out = opening_phase_for("killer", {"players": ["a", "b", "c"], "assign": "claim"})
    assert out is not None
    name, cfg = out
    assert name == "killer_claim"
    assert cfg == {"players": ["a", "b", "c"]}


def test_opening_phase_for_skips_when_numbers_already_set():
    assert opening_phase_for(
        "killer",
        {"players": ["a", "b", "c"], "assign": "claim", "numbers": [1, 2, 3]},
    ) is None


def test_opening_phase_for_skips_random_assign():
    assert opening_phase_for(
        "killer", {"players": ["a", "b", "c"], "assign": "random"}
    ) is None
    assert opening_phase_for("killer", {"players": ["a", "b", "c"]}) is None


def test_opening_phase_for_bulloff_match501():
    out = opening_phase_for(
        "match501",
        {"players": ["ann", "bob"], "legs": 2, "starter_mode": "bulloff_official"},
    )
    assert out is not None
    name, cfg = out
    assert name == "bulloff"
    assert cfg["mode"] == "bulloff_official"
    assert cfg["players"] == ["ann", "bob"]
    assert "first" in cfg and cfg["first"] in (0, 1)


# --- HTTP: claim → Killer handover ----------------------------------------------------


def test_killer_assign_claim_starts_opening_not_killer(tmp_path):
    cl = _cl(tmp_path)
    r = _start_claim(cl, ["ann", "bob", "cat"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"]["game"] == "killer_claim"
    assert body["state"].get("opening_phase") is True
    st = cl.app.state.test_hooks["st"]
    assert st.pending_match and st.pending_match["mode"] == "killer"
    assert st.pending_match["config"].get("assign") == "claim"
    # No stats row until handover.
    store = StatsStore(str(tmp_path))
    assert store.games(include_untracked=True) == []
    store.close()


def test_three_player_claim_hands_over_with_exact_numbers(tmp_path):
    cl = _cl(tmp_path)
    _start_claim(cl, ["ann", "bob", "cat"])
    run_before = cl.app.state.test_hooks["st"].run_id

    _throw(cl, "S14")
    _throw(cl, "D7")
    r = _throw(cl, "T20")
    assert r.status_code == 200, r.text

    v = cl.get("/status").json()
    assert v["state"]["game"] == "killer", v["state"]
    assert v["state"]["numbers"] == [14, 7, 20], v["state"]
    st = cl.app.state.test_hooks["st"]
    assert st.run_id == run_before
    assert st.pending_match is None
    assert st.config.get("assign") == "claim"
    assert st.config.get("numbers") == [14, 7, 20]
    # stats.db opened on handover with the claimed numbers.
    store = StatsStore(str(tmp_path))
    rows = store.games(include_untracked=True)
    assert len(rows) == 1
    assert rows[0]["mode"] == "killer"
    assert rows[0]["config"].get("numbers") == [14, 7, 20]
    assert rows[0]["config"].get("assign") == "claim"
    store.close()


def test_four_player_claim_three_plus_one_batch(tmp_path):
    cl = _cl(tmp_path)
    _start_claim(cl, ["ann", "bob", "cat", "dan"])
    assert cl.get("/status").json()["visit_cap"] == 3

    _throw(cl, "S1")
    _throw(cl, "S2")
    r3 = _throw(cl, "S3")
    assert r3.status_code == 200
    v = cl.get("/status").json()
    assert v["state"]["game"] == "killer_claim", v["state"]
    assert v["state"]["claimed"] == [1, 2, 3, None], v["state"]
    assert v["throw_in_visit"] == 3

    pull = cl.post("/visit/new")
    assert pull.status_code == 200, pull.text
    assert cl.get("/status").json()["visit_cap"] == 1

    r4 = _throw(cl, "S4")
    assert r4.status_code == 200, r4.text
    v = cl.get("/status").json()
    assert v["state"]["game"] == "killer"
    assert v["state"]["numbers"] == [1, 2, 3, 4], v["state"]


def test_stats_off_respected_on_handover(tmp_path):
    cl = _cl(tmp_path)
    _start_claim(cl, ["ann", "bob", "cat"], stats_off=[True, True, True])
    store = StatsStore(str(tmp_path))
    assert store.games(include_untracked=True) == []
    store.close()

    _throw(cl, "S10")
    _throw(cl, "S11")
    _throw(cl, "S12")

    store = StatsStore(str(tmp_path))
    rows = store.games(include_untracked=True)
    assert len(rows) == 1
    assert rows[0]["tracked"] == 0
    assert store.games() == []  # default reader hides untracked
    store.close()


def test_game_resume_keeps_claimed_numbers(tmp_path):
    cl = _cl(tmp_path)
    _start_claim(cl, ["ann", "bob", "cat"])
    _throw(cl, "S5")
    _throw(cl, "S6")
    _throw(cl, "S7")
    st = cl.app.state.test_hooks["st"]
    run_id = st.run_id
    assert st.mode == "killer"
    assert st.config["numbers"] == [5, 6, 7]

    # One Killer dart so resume has work to replay.
    _throw(cl, "D5")  # ann's number → arms killer for ann (double of own)

    # Claimed numbers are on the stats.db row (what resume rebuilds from).
    store = StatsStore(str(tmp_path))
    row = next(g for g in store.games(include_untracked=True) if g["run_id"] == run_id)
    assert row["config"].get("numbers") == [5, 6, 7]
    store.close()

    # New process — resume from stats.db
    cl2 = _cl(tmp_path)
    res = cl2.get("/game/resumable").json()
    assert res["ok"] and res["resumable"], res
    assert res["resumable"]["run_id"] == run_id
    assert res["resumable"]["mode"] == "killer"

    out = cl2.post("/game/resume", json={"run_id": run_id}).json()
    assert out.get("resumed") is True
    assert out["state"]["game"] == "killer"
    assert out["state"]["numbers"] == [5, 6, 7], out["state"]


def test_handover_from_bulloff_still_exported():
    from trainer.pipeline import bulloff as pb
    from trainer.pipeline import opening as po
    assert pb.handover_from_bulloff is po.handover_from_opening or callable(
        pb.handover_from_bulloff)
    # Re-exports used by existing tests / imports.
    for name in ("flush_visit", "handle_decider", "merge_flushed",
                 "journal_starter_resolved", "handover_from_bulloff"):
        assert hasattr(pb, name), name
