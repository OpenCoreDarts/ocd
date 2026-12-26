"""HTTP tournament routes + visit-scoped rewind guards on /correct and /undo."""
import math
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


def _app(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 submitter=_Sub(), telemetry_start=False))


def _throw(c, score):
    r = c.post("/throw", json={"confirmed_mm": _mm(score)})
    assert r.status_code == 200, r.text
    return r


def _journal_events(tmp_path, tid):
    return Journal(Path(tmp_path) / "tournaments" / ("%s.jsonl" % tid)).events


def _create_two(c, name="night", format_name="single_elim", legs_to_win=1, ranked=True):
    r = c.post("/tournament/new", json={
        "name": name, "format": format_name, "legs_to_win": legs_to_win, "ranked": ranked,
    })
    assert r.status_code == 200, r.text
    tid = r.json()["tournament_id"]
    ids = []
    for n in ("ann", "bob"):
        er = c.post("/tournament/%s/entrant" % tid, json={"name": n})
        assert er.status_code == 200, er.text
        ids.append(er.json()["entrant_id"])
    return tid, ids


# -- happy path each endpoint -------------------------------------------------------------------

def test_happy_path_create_list_get_draw_start_void_retire(tmp_path):
    c = _app(tmp_path)

    r = c.post("/tournament/new", json={
        "name": "pub night", "format": "single_elim", "legs_to_win": 2, "ranked": False,
    })
    assert r.status_code == 200, r.text
    tid = r.json()["tournament_id"]
    assert tid

    lst = c.get("/tournaments").json()
    assert any(row["tournament_id"] == tid and row["name"] == "pub night" for row in lst)

    st = c.get("/tournament/%s" % tid).json()
    assert st["tournament_id"] == tid and st["name"] == "pub night"
    assert st["order"] is None and st["completed"] is False

    ids = []
    for n in ("ann", "bob", "cid"):
        er = c.post("/tournament/%s/entrant" % tid, json={"name": n})
        assert er.status_code == 200, er.text
        ids.append(er.json()["entrant_id"])

    dr = c.post("/tournament/%s/draw" % tid, json={"order": ids})
    assert dr.status_code == 200, dr.text
    body = dr.json()
    assert body["order"] == ids
    assert "byes" in body

    st = c.get("/tournament/%s" % tid).json()
    assert st["order"] == ids
    assert st["engine"] is not None

    sr = c.post("/tournament/%s/match/start" % tid, json={})
    assert sr.status_code == 200, sr.text
    assert sr.json().get("mode") == "match501" or sr.json().get("state", {}).get("game") == "match501"
    match_id = c.app.state.ctx.tournaments.live()["match_id"]

    vr = c.post("/tournament/%s/match/void" % tid, json={"match_id": match_id})
    assert vr.status_code == 200, vr.text
    assert vr.json() == {"ok": True}
    assert c.app.state.ctx.tournaments.live() is None

    # retire after void (no live match holding entrants)
    rr = c.post("/tournament/%s/retire" % tid, json={"entrant_id": ids[1]})
    assert rr.status_code == 200, rr.text
    assert "walkovers" in rr.json()


def test_match_resume_409_when_no_in_flight(tmp_path):
    c = _app(tmp_path)
    tid, _ids = _create_two(c)
    c.post("/tournament/%s/draw" % tid, json={"order": _ids})
    r = c.post("/tournament/%s/match/resume" % tid)
    assert r.status_code == 409
    assert "no in-flight match" in r.json()["detail"]


def test_404_unknown_tid(tmp_path):
    c = _app(tmp_path)
    r = c.get("/tournament/does-not-exist")
    assert r.status_code == 404
    r = c.post("/tournament/does-not-exist/entrant", json={"name": "ann"})
    assert r.status_code == 404
    r = c.post("/tournament/does-not-exist/draw", json={})
    assert r.status_code == 404


def test_409_double_draw(tmp_path):
    c = _app(tmp_path)
    tid, ids = _create_two(c)
    assert c.post("/tournament/%s/draw" % tid, json={"order": ids}).status_code == 200
    r = c.post("/tournament/%s/draw" % tid, json={"order": ids})
    assert r.status_code == 409
    assert "draw already made" in r.json()["detail"]


def test_entrant_rejects_short_and_reserved(tmp_path):
    c = _app(tmp_path)
    tid, _ = _create_two(c)
    assert c.post("/tournament/%s/entrant" % tid, json={"name": "ab"}).status_code == 400
    assert c.post("/tournament/%s/entrant" % tid, json={"name": "player"}).status_code == 400
    assert c.post("/tournament/%s/entrant" % tid, json={"name": "  Player  "}).status_code == 400


def test_entrant_refuses_a_name_already_entered(tmp_path):
    """One name, one entrant: a match501 refuses two identical names, so two
    "Dave"s could be entered but never play each other. Compared trimmed and case-folded."""
    c = _app(tmp_path)
    tid, _ = _create_two(c)                           # ann, bob
    for dup in ("ann", "  Ann ", "BOB"):
        r = c.post("/tournament/%s/entrant" % tid, json={"name": dup})
        assert r.status_code == 422, r.text
        assert r.json()["detail"] == "already entered"
    assert len(c.get("/tournament/%s" % tid).json()["entrants"]) == 2
    assert c.post("/tournament/%s/entrant" % tid, json={"name": "cid"}).status_code == 200


def test_cancel_open_tournament_pre_draw(tmp_path):
    c = _app(tmp_path)
    tid, _ids = _create_two(c)
    r = c.post("/tournament/%s/cancel" % tid)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "cancelled": True}
    st = c.get("/tournament/%s" % tid).json()
    assert st["cancelled"] is True and st["completed"] is True and st["in_flight"] is False
    lst = c.get("/tournaments").json()
    row = next(x for x in lst if x["tournament_id"] == tid)
    assert row["cancelled"] is True and row["completed"] is True
    # no longer mutable
    assert c.post("/tournament/%s/entrant" % tid, json={"name": "cid"}).status_code == 409
    r2 = c.post("/tournament/%s/cancel" % tid)
    assert r2.status_code == 409
    assert "already finished" in r2.json()["detail"]
    types = [e["type"] for e in _journal_events(tmp_path, tid)]
    assert types[-1] == "cancelled"


def test_cancel_voids_in_flight_match(tmp_path):
    c = _app(tmp_path)
    tid, ids = _create_two(c)
    assert c.post("/tournament/%s/draw" % tid, json={"order": ids}).status_code == 200
    sr = c.post("/tournament/%s/match/start" % tid, json={})
    assert sr.status_code == 200, sr.text
    assert c.app.state.ctx.tournaments.live() is not None
    r = c.post("/tournament/%s/cancel" % tid)
    assert r.status_code == 200, r.text
    assert c.app.state.ctx.tournaments.live() is None
    st = c.get("/tournament/%s" % tid).json()
    assert st["cancelled"] is True and st["completed"] is True and st["live_match"] is None
    types = [e["type"] for e in _journal_events(tmp_path, tid)]
    assert "match_voided" in types
    assert types[-1] == "cancelled"


# -- rewind guard -------------------------------------------------------------------------------

def _play_ann_leg_checkout(c):
    """Drive Ann to a 501 double-out checkout once (Bob misses in between).

    Ann darts: 6×T20 + T20 + T19 + D12.
    """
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
    _throw(c, "D12")


def test_409_correct_behind_leg(tmp_path):
    """first-to-2: after one leg is won the match continues; /correct is blocked.

    first-to-1 ends the match on checkout so guard_rewind sees match_won cleared live;
    legs_to_win=2 keeps _live set with last journal event leg_won. Friendly, so ann throws first: a
    ranked match draws its starter, and a new entrant's ID is made by the start itself.
    """
    c = _app(tmp_path)
    tid, ids = _create_two(c, legs_to_win=2, ranked=False)
    assert c.post("/tournament/%s/draw" % tid, json={"order": ids}).status_code == 200
    sr = c.post("/tournament/%s/match/start" % tid, json={})
    assert sr.status_code == 200, sr.text

    _play_ann_leg_checkout(c)

    tr = c.app.state.ctx.tournaments
    assert tr.live() is not None
    status = c.get("/status").json()
    assert status["state"]["legs"] == [1, 0]
    assert not status["state"].get("is_over")

    # last journal event on the live match must be leg_won for the guard to fire
    lm = tr.tournament(tid).live_match
    assert lm and lm["events"] and lm["events"][-1]["type"] == "leg_won"

    r = c.post("/correct", json={"contact_mm": _mm("S20")})
    assert r.status_code == 409, r.text
    assert "void the match" in r.json()["detail"]


def test_undo_before_leg_boundary_journals_throw_voided(tmp_path):
    c = _app(tmp_path)
    tid, ids = _create_two(c, legs_to_win=2)
    assert c.post("/tournament/%s/draw" % tid, json={"order": ids}).status_code == 200
    assert c.post("/tournament/%s/match/start" % tid, json={}).status_code == 200

    _throw(c, "T20")
    r = c.post("/undo")
    assert r.status_code == 200, r.text

    evs = _journal_events(tmp_path, tid)
    types = [e["type"] for e in evs]
    assert "throw_committed" in types
    assert "throw_voided" in types
    # voided comes after the committed throw for this match
    assert types.index("throw_voided") > types.index("throw_committed")
