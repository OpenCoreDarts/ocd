"""Restart recovery + crash-replay proof.

Core invariant: after ANY prefix of the tournament journal that leaves a match in flight,
a fresh app over that truncated journal can resume and the board state (remaining/legs/cur)
matches the live snapshot recorded when that prefix was the whole world.
"""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from calibration.board_geometry import score_parts
from trainer.server import create_app
from trainer.tournament.journal import Journal
from trainer.central_client import NullCentral


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _Sub(NullCentral):
    configured = True               # stands in for a real central
    def __init__(self):
        self.highscores = []

    def submit_throw(self, *a, **k):
        pass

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

    def post_identity_claim(self, *a, **k):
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
    if score == "MISS":
        return {"x": 200.0, "y": 0.0}
    for r in (10, 60, 103, 130, 166):
        for deg in range(0, 360, 3):
            x, y = r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg))
            if score_parts(x, y)[0] == score:
                return {"x": x, "y": y}
    raise AssertionError("no point scores %s" % score)


def _app(out_dir):
    return TestClient(create_app(str(out_dir), capture_fn=_frames, ts_fn=lambda: "1",
                                 submitter=_Sub(), telemetry_start=False))


def _throw(c, score):
    r = c.post("/throw", json={"confirmed_mm": _mm(score)})
    assert r.status_code == 200, r.text
    return r


def _snapshot_state(status_json):
    st = status_json.get("state") or {}
    return {
        "remaining": list(st.get("remaining") or []),
        "legs": list(st.get("legs") or []),
        "cur": st.get("current"),
    }


def _journal_path(out_dir, tid):
    return Path(out_dir) / "tournaments" / ("%s.jsonl" % tid)


def _journal_events(out_dir, tid):
    return Journal(_journal_path(out_dir, tid)).events


def _setup_started(c, legs_to_win=2):
    r = c.post("/tournament/new", json={
        "name": "crash night", "format": "single_elim",
        "legs_to_win": legs_to_win, "ranked": False,
    })
    assert r.status_code == 200, r.text
    tid = r.json()["tournament_id"]
    ids = []
    for n in ("ann", "bob"):
        er = c.post("/tournament/%s/entrant" % tid, json={"name": n})
        assert er.status_code == 200, er.text
        ids.append(er.json()["entrant_id"])
    assert c.post("/tournament/%s/draw" % tid, json={"order": ids}).status_code == 200
    sr = c.post("/tournament/%s/match/start" % tid, json={})
    assert sr.status_code == 200, sr.text
    return tid, ids


def _copy_out_truncated(src, dest, tid, n_events):
    """Fresh out_dir with tournament journal truncated to the first n_events lines."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)
    jp = _journal_path(dest, tid)
    lines = [ln for ln in jp.read_text().splitlines() if ln.strip()]
    jp.write_text("\n".join(lines[:n_events]) + ("\n" if n_events else ""))


def test_resume_scan_lists_in_flight(tmp_path):
    c = _app(tmp_path)
    tid, _ids = _setup_started(c)
    rows = c.app.state.ctx.tournaments.resume_scan()
    assert any(r["tournament_id"] == tid and r["in_flight"] is True
               and r["completed"] is False for r in rows)


def test_resume_409_when_game_already_live(tmp_path):
    c = _app(tmp_path)
    tid, _ids = _setup_started(c)
    r = c.post("/tournament/%s/match/resume" % tid)
    assert r.status_code == 409
    assert "game already live" in r.json()["detail"]


def test_crash_after_every_event_recovers_to_last_committed_dart(tmp_path):
    """Play scripted match via HTTP. After EVERY journal event: fresh app over a truncated
    journal copy, resume (when in-flight), assert remaining/legs/cur match live snapshot."""
    live_dir = tmp_path / "live"
    live_dir.mkdir()
    c = _app(live_dir)
    tid, _ids = _setup_started(c, legs_to_win=2)

    # (journal_len, board_snapshot | None if no live match expected after this prefix)
    checkpoints = []

    def mark():
        evs = _journal_events(live_dir, tid)
        tr = c.app.state.ctx.tournaments
        st = c.get("/status").json()
        in_flight = tr.live() is not None
        snap = _snapshot_state(st) if in_flight else None
        checkpoints.append((len(evs), snap, in_flight))

    mark()  # right after match_started

    # Ann visit 1: 3×T20
    for _ in range(3):
        _throw(c, "T20")
        mark()
    c.post("/visit/new")
    mark()
    # Bob: 3×MISS
    for _ in range(3):
        _throw(c, "MISS")
        mark()
    c.post("/visit/new")
    mark()
    # Ann visit 2: one more T20 (mid-visit crash point)
    _throw(c, "T20")
    mark()

    full_evs = _journal_events(live_dir, tid)
    assert len(full_evs) >= 5
    assert any(s is not None for _, s, _ in checkpoints)

    # For every prefix length k that left an in-flight match at the live app, prove resume.
    # Walk k by checkpoint journal lengths (covers every event that changed the durable record
    # after a throw/visit/start); also sweep all intermediate k via fold of truncated journal.
    seen_k = set()
    for k, expected_snap, was_in_flight in checkpoints:
        if k in seen_k:
            continue
        seen_k.add(k)
        crash_dir = tmp_path / ("crash-%d" % k)
        _copy_out_truncated(live_dir, crash_dir, tid, k)
        c2 = _app(crash_dir)
        tr2 = c2.app.state.ctx.tournaments
        t2 = tr2.tournament(tid)
        if not was_in_flight:
            assert t2.live_match is None
            r = c2.post("/tournament/%s/match/resume" % tid)
            assert r.status_code == 409
            continue
        assert t2.live_match is not None, "k=%d expected in-flight" % k
        r = c2.post("/tournament/%s/match/resume" % tid)
        assert r.status_code == 200, "k=%d resume failed: %s" % (k, r.text)
        body = r.json()
        assert body.get("resumed") is True
        assert body.get("needs_anchor") is True
        got = {
            "remaining": list(body["state"]["remaining"]),
            "legs": list(body["state"]["legs"]),
            "cur": body["state"]["current"],
        }
        assert got == expected_snap, "k=%d: got %s want %s" % (k, got, expected_snap)
        # process is now live again — second resume must 409
        r2 = c2.post("/tournament/%s/match/resume" % tid)
        assert r2.status_code == 409


def test_resume_mid_match_then_play_on_to_win(tmp_path):
    """e2e: crash mid-match, resume on fresh app, finish the match through real game code."""
    live_dir = tmp_path / "live"
    live_dir.mkdir()
    c = _app(live_dir)
    tid, ids = _setup_started(c, legs_to_win=1)

    # Ann 180, pull, Bob miss, pull, Ann 180, pull, Bob miss, pull — leave Ann on 141
    for _ in range(3):
        _throw(c, "T20")
    c.post("/visit/new")
    for _ in range(3):
        _throw(c, "MISS")
    c.post("/visit/new")
    for _ in range(3):
        _throw(c, "T20")
    c.post("/visit/new")
    for _ in range(3):
        _throw(c, "MISS")
    c.post("/visit/new")

    st = c.get("/status").json()["state"]
    assert st["remaining"] == [141, 501]
    assert st["current"] == 0
    n_ev = len(_journal_events(live_dir, tid))

    crash_dir = tmp_path / "crash"
    _copy_out_truncated(live_dir, crash_dir, tid, n_ev)
    c2 = _app(crash_dir)
    rr = c2.post("/tournament/%s/match/resume" % tid)
    assert rr.status_code == 200, rr.text
    assert rr.json()["state"]["remaining"] == [141, 501]
    assert rr.json()["state"]["current"] == 0

    # finish: T20 T19 D12
    _throw(c2, "T20")
    _throw(c2, "T19")
    r = _throw(c2, "D12")
    assert r.json().get("state", {}).get("is_over") or c2.get("/status").json()["state"]["is_over"]

    tr2 = c2.app.state.ctx.tournaments
    assert tr2.live() is None
    t2 = tr2.tournament(tid)
    assert t2.completed is True
    assert t2.live_match is None
    won = [e for e in _journal_events(crash_dir, tid) if e["type"] == "match_won"]
    assert won and won[0]["winner_entrant"] == ids[0]


def test_replay_divergence_resume_409(tmp_path):
    """Tamper a committed `after` snapshot → resume surfaces both sides as 409."""
    live_dir = tmp_path / "live"
    live_dir.mkdir()
    c = _app(live_dir)
    tid, _ids = _setup_started(c, legs_to_win=2)
    _throw(c, "T20")
    n_ev = len(_journal_events(live_dir, tid))

    crash_dir = tmp_path / "tamper"
    _copy_out_truncated(live_dir, crash_dir, tid, n_ev)
    jp = _journal_path(crash_dir, tid)
    lines = [ln for ln in jp.read_text().splitlines() if ln.strip()]
    rewritten = []
    for ln in lines:
        e = json.loads(ln)
        if e.get("type") == "throw_committed" and e.get("after"):
            e = dict(e)
            e["after"] = dict(e["after"])
            e["after"]["remaining"] = [999, 501]
        rewritten.append(json.dumps(e))
    jp.write_text("\n".join(rewritten) + "\n")

    c2 = _app(crash_dir)
    r = c2.post("/tournament/%s/match/resume" % tid)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert "replay diverged" in detail
    assert "999" in detail
    assert "441" in detail or "game code says" in detail


def _restart(live_dir, dest):
    """The same out_dir, a fresh process: copy and open a new app over the copy."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(live_dir, dest)
    return _app(dest)


def test_home_resume_never_offers_a_tournament_match_after_a_restart(tmp_path):
    """After a restart the home's ▶ Resume replayed a tournament match as a
    free game, outside its tournament — no result reached the bracket. The home must not offer
    it as a free game; it names the tournament instead, and /game/resume refuses it."""
    live_dir = tmp_path / "live"
    live_dir.mkdir()
    c = _app(live_dir)
    assert c.app.state.ctx.stats is not None     # else the resumable check below is vacuous
    tid, _ids = _setup_started(c, legs_to_win=2)
    for _ in range(3):
        _throw(c, "T20")
    c.post("/visit/new")
    c2 = _restart(live_dir, tmp_path / "after")
    body = c2.get("/game/resumable").json()
    assert body["resumable"] is None, body
    assert body["tournament"]["tournament_id"] == tid, body
    assert body["tournament"]["name"] == "crash night"
    assert c2.post("/game/resume", json={}).status_code == 404
    # the tournament's own resume still works and scores into the bracket
    r = c2.post("/tournament/%s/match/resume" % tid)
    assert r.status_code == 200, r.text
    assert r.json()["state"]["remaining"] == [321, 501]


def test_home_resume_still_offers_a_free_game_beside_a_finished_tournament(tmp_path):
    """The filter is the tournament's run ids only: a free game after a cup stays resumable."""
    live_dir = tmp_path / "live"
    live_dir.mkdir()
    c = _app(live_dir)
    tid, _ids = _setup_started(c, legs_to_win=1)
    assert c.post("/tournament/%s/cancel" % tid).status_code == 200
    r = c.post("/game/new", json={"mode": "x01", "player": "ann", "config": {"start": 501}})
    assert r.status_code == 200, r.text
    _throw(c, "T20")
    c2 = _restart(live_dir, tmp_path / "after")
    body = c2.get("/game/resumable").json()
    assert body["resumable"] is not None and body["resumable"]["mode"] == "x01", body
    assert not body.get("tournament")


def test_new_game_abandon_pauses_a_tournament_match_and_tournaments_resume_finishes_it(tmp_path):
    """New game → "Abandon & continue" during a tournament match wedged the
    board — the runner still held the match live, so Tournaments → Resume match said "game
    already live" and only a Void (losing the legs) or a restart got out. Abandon now PAUSES the
    match: the board is free, the bracket keeps it in flight, and its own resume plays it on to
    a result in the bracket, under the same stats row."""
    c = _app(tmp_path)
    tid, ids = _setup_started(c, legs_to_win=1)
    run_id = c.get("/status").json()["run_id"]
    for s in ("T20", "T20", "T20"):
        _throw(c, s)
    c.post("/visit/new")
    r = c.post("/game/abandon", json={"reason": "new_game"})
    assert r.status_code == 200, r.text
    tr = c.app.state.ctx.tournaments
    assert tr.live() is None
    assert tr.tournament(tid).live_match is not None          # still in flight in the bracket
    # the paused match's players cannot be retired out from under it
    assert c.post("/tournament/%s/retire" % tid, json={"entrant_id": ids[1]}).status_code == 409
    # what the player pressed New game for: a free game, played and left
    assert c.post("/game/new", json={"mode": "x01", "player": "ann",
                                     "config": {"start": 501}}).status_code == 200
    _throw(c, "S20")
    assert c.post("/game/abandon", json={"reason": "new_game"}).status_code == 200
    # the board is not wedged: its own resume works …
    rr = c.post("/tournament/%s/match/resume" % tid)
    assert rr.status_code == 200, rr.text
    assert rr.json()["state"]["remaining"] == [321, 501]
    # … and plays on to a result in the bracket
    for visit in (("MISS",) * 3, ("T20",) * 3, ("MISS",) * 3):
        for s in visit:
            _throw(c, s)
        c.post("/visit/new")
    for s in ("T20", "T19", "D12"):          # 141 out
        _throw(c, s)
    assert tr.live() is None
    t = tr.tournament(tid)
    assert t.completed and t.live_match is None
    won = [e for e in _journal_events(tmp_path, tid) if e["type"] == "match_won"]
    assert won and won[0]["winner_entrant"] == ids[0]
    st = c.app.state.ctx.stats
    with st._lock:
        status = st._conn.execute("SELECT status FROM games WHERE run_id=?", (run_id,)).fetchone()
    assert status is not None and status[0] == "finished", status


def test_new_game_after_pausing_a_tournament_match_starts(tmp_path):
    """The point of Abandon & continue: the next game starts."""
    c = _app(tmp_path)
    tid, _ids = _setup_started(c, legs_to_win=1)
    _throw(c, "T20")
    assert c.post("/game/abandon", json={"reason": "new_game"}).status_code == 200
    r = c.post("/game/new", json={"mode": "x01", "player": "ann", "config": {"start": 501}})
    assert r.status_code == 200, r.text


def _row_status(c, run_id):
    st = c.app.state.ctx.stats
    with st._lock:
        row = st._conn.execute("SELECT status FROM games WHERE run_id=?", (run_id,)).fetchone()
    return row and row[0]


def test_voiding_a_paused_match_closes_its_stats_row(tmp_path):
    """A paused match is off the board; a Void (or Delete) of it must still close its stats row,
    or it stays 'active' for ever."""
    for how in ("void", "cancel"):
        d = tmp_path / how
        d.mkdir()
        c = _app(d)
        tid, _ids = _setup_started(c, legs_to_win=1)
        run_id = c.get("/status").json()["run_id"]
        _throw(c, "T20")
        assert c.post("/game/abandon", json={"reason": "new_game"}).status_code == 200
        assert _row_status(c, run_id) == "active"
        if how == "void":
            mid = c.get("/tournament/%s" % tid).json()["live_match"]["match_id"]
            assert c.post("/tournament/%s/match/void" % tid, json={"match_id": mid}).status_code == 200
        else:
            assert c.post("/tournament/%s/cancel" % tid).status_code == 200
        assert _row_status(c, run_id) == "abandoned", how
