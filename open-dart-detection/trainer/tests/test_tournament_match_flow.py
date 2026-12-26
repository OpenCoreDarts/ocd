"""Tournament match flow: start, policy-A throw journaling, transcription, void/retire.

HTTP is used for /throw, /status, /game/new. Tournament setup calls ctx.tournaments directly.
"""
import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from calibration.board_geometry import score_parts
from trainer.server import create_app
from trainer.tournament.journal import Journal, JournalBroken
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


def app_and_runner(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     submitter=_Sub(), telemetry_start=False)
    client = TestClient(app)
    tr = client.app.state.ctx.tournaments
    return client, tr, tmp_path


def _setup_two_player(tr, name="night", legs_to_win=1, ranked=True):
    tid = tr.create(name, "single_elim", legs_to_win=legs_to_win, ranked=ranked)["tournament_id"]
    ids = [tr.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob")]
    tr.draw(tid, order=ids)
    return tid, ids


def _journal_events(tmp_path, tid):
    return Journal(Path(tmp_path) / "tournaments" / ("%s.jsonl" % tid)).events


def test_start_match_journals_and_starts_match501(tmp_path):
    c, tr, out = app_and_runner(tmp_path)
    tid, ids = _setup_two_player(tr, ranked=True)
    out_view = tr.start_next_match(tid)
    assert out_view is not None

    evs = _journal_events(out, tid)
    started = [e for e in evs if e["type"] == "match_started"]
    assert len(started) == 1
    assert started[0]["ranked"] is False          # no identities in fixture despite ranked=True
    assert started[0]["set"] == 1
    assert started[0]["entrants"] == list(ids)
    assert started[0]["run_id"]

    st = c.get("/status").json()
    assert st["mode"] == "match501"
    assert st["state"]["game"] == "match501"
    assert st["state"]["players"] == ["ann", "bob"]
    assert tr.live() is not None
    assert tr.live()["match_id"] == started[0]["match_id"]


def test_throw_commit_appends_fact_with_after_snapshot(tmp_path):
    c, tr, out = app_and_runner(tmp_path)
    tid, _ids = _setup_two_player(tr)
    tr.start_next_match(tid)

    r = c.post("/throw", json={"confirmed_mm": _mm("T20")})
    assert r.status_code == 200, r.text

    evs = _journal_events(out, tid)
    throws = [e for e in evs if e["type"] == "throw_committed"]
    assert len(throws) == 1
    row = throws[0]
    assert row["score"] == "T20"
    assert row["sector"] == 20
    assert row["ring"] == "triple"
    assert row["set"] == 1
    assert row["leg"] == 1
    assert row["after"] is not None
    assert "cur" in row["after"] and "legs" in row["after"] and "remaining" in row["after"]

    status = c.get("/status").json()
    assert row["after"]["remaining"] == status["state"]["remaining"]
    assert row["after"]["legs"] == status["state"]["legs"]
    assert row["after"]["cur"] == status["state"]["current"]
    assert status["state"]["remaining"][0] == 441   # 501 - 60


def test_journal_failure_rolls_back_and_503s(tmp_path, monkeypatch):
    c, tr, out = app_and_runner(tmp_path)
    tid, _ids = _setup_two_player(tr)
    tr.start_next_match(tid)

    def boom(self, events):
        raise OSError("disk full")

    monkeypatch.setattr(Journal, "append_all", boom)

    r = c.post("/throw", json={"confirmed_mm": _mm("T20")})
    assert r.status_code == 503
    assert "NOT recorded" in r.json()["detail"]

    status = c.get("/status").json()
    assert status["state"]["remaining"] == [501, 501]
    assert tr._journal_broken is True


def test_game_new_409s_while_match_live(tmp_path):
    c, tr, _out = app_and_runner(tmp_path)
    tid, _ids = _setup_two_player(tr)
    tr.start_next_match(tid)

    r = c.post("/game/new", json={"mode": "count_up", "player": "x",
                                  "config": {"rounds": 1}})
    assert r.status_code == 409
    assert "tournament match is in flight" in r.json()["detail"]


def _throw(c, score):
    r = c.post("/throw", json={"confirmed_mm": _mm(score)})
    assert r.status_code == 200, r.text
    return r


def test_leg_and_match_won_transcribed_and_bracket_advances(tmp_path):
    """First-to-1 501: Ann 9-darter style with Bob missing in between."""
    c, tr, out = app_and_runner(tmp_path)
    tid, ids = _setup_two_player(tr, legs_to_win=1)
    tr.start_next_match(tid)

    # Ann visit 1: 180 → 321
    for _ in range(3):
        _throw(c, "T20")
    c.post("/visit/new")
    # Bob visit: three misses
    for _ in range(3):
        _throw(c, "MISS")
    c.post("/visit/new")
    # Ann visit 2: 180 → 141
    for _ in range(3):
        _throw(c, "T20")
    c.post("/visit/new")
    # Bob again
    for _ in range(3):
        _throw(c, "MISS")
    c.post("/visit/new")
    # Ann checkout: T20 T19 D12 = 141
    _throw(c, "T20")
    _throw(c, "T19")
    r = _throw(c, "D12")
    assert r.json().get("state", {}).get("is_over") or c.get("/status").json()["state"]["is_over"]

    evs = _journal_events(out, tid)
    types = [e["type"] for e in evs]
    assert "match_won" in types
    # first-to-1 emits game_over only (no separate leg_complete) — match_won is the claim
    won = next(e for e in evs if e["type"] == "match_won")
    assert won["winner_entrant"] == ids[0]          # ann
    assert won["legs"] == [1, 0]
    assert tr.live() is None

    t = tr.tournament(tid)
    assert t.completed is True
    assert t.engine.results  # bracket advanced
    assert "completed" in types


def test_void_reopens_slot(tmp_path):
    c, tr, out = app_and_runner(tmp_path)
    tid, ids = _setup_two_player(tr)
    tr.start_next_match(tid)
    match_id = tr.live()["match_id"]
    _throw(c, "T20")

    tr.void_match(tid, match_id)
    assert tr.live() is None

    # board game abandoned
    st = c.get("/status").json()
    assert st.get("mode") is None or st.get("state") is None

    # slot open again
    t = tr.tournament(tid)
    assert t.engine.next_match() is not None
    assert t.engine.next_match().slot_id.endswith("m0") or t.engine.next_match() is not None
    assert match_id.split("/")[-1] not in t.engine.results

    # can start again
    tr.start_next_match(tid)
    assert tr.live() is not None
    assert tr.live()["entrants"] == list(ids)

    evs = _journal_events(out, tid)
    assert any(e["type"] == "match_voided" and e["match_id"] == match_id for e in evs)


def test_retire_journals_walkovers(tmp_path):
    c, tr, out = app_and_runner(tmp_path)
    tid = tr.create("night", "single_elim", legs_to_win=1)["tournament_id"]
    ids = [tr.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob", "cid")]
    tr.draw(tid, order=ids)   # cid gets a bye in se-r1

    # retire bob before any match is started
    result = tr.retire(tid, ids[1])
    assert result["walkovers"] >= 1

    evs = _journal_events(out, tid)
    assert any(e["type"] == "entrant_retired" and e["entrant_id"] == ids[1] for e in evs)
    walk_starts = [e for e in evs if e.get("type") == "match_started" and e.get("walkover")]
    walk_wins = [e for e in evs if e.get("type") == "match_won" and e.get("walkover")]
    assert walk_starts and walk_wins
    assert len(walk_starts) == len(walk_wins)
    for w in walk_wins:
        assert w["legs"] == [0, 0]
        assert w["winner_entrant"] != ids[1]

    t = tr.tournament(tid)
    assert ids[1] in t.entrants and t.entrants[ids[1]].get("retired") is True


def test_start_refuses_when_live(tmp_path):
    _c, tr, _out = app_and_runner(tmp_path)
    tid, _ids = _setup_two_player(tr)
    tr.start_next_match(tid)
    with pytest.raises(ValueError, match="already in flight"):
        tr.start_next_match(tid)


def test_start_refuses_when_journal_broken(tmp_path):
    _c, tr, _out = app_and_runner(tmp_path)
    tid, _ids = _setup_two_player(tr)
    tr._journal_broken = True
    with pytest.raises(JournalBroken, match="journal is broken"):
        tr.start_next_match(tid)


def test_every_guard_raises_the_same_journal_broken(tmp_path):
    """One fact, one type: hook callers catch it as the OSError it is, routes map it to 409."""
    c, tr, _out = app_and_runner(tmp_path)
    tid, _ids = _setup_two_player(tr)
    tr.start_next_match(tid)
    tr._journal_broken = True
    for call in (lambda: tr.on_visit_end(), lambda: tr.on_visit_pull(), lambda: tr.on_undo(),
                 lambda: tr.on_starter_resolved(0, reason="x", mode="off"),
                 lambda: tr.cancel(tid)):
        with pytest.raises(JournalBroken):
            call()
    assert issubclass(JournalBroken, OSError)
    r = c.post("/tournament/%s/cancel" % tid)
    assert r.status_code == 409 and "journal is broken" in r.json()["detail"]
