"""Per-leg board posting, tagged payloads, won-only casual, ranked-only Elo."""
import math

import numpy as np
from fastapi.testclient import TestClient

from calibration.board_geometry import score_parts
from trainer.server import create_app
from trainer.central_client import NullCentral


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _Sub(NullCentral):
    configured = True               # stands in for a real central
    def __init__(self):
        self.highscores = []
        self.elos = []

    def submit_throw(self, *a, **k): pass
    def post_highscore(self, payload): self.highscores.append(payload)
    def post_elo(self, payload):
        self.elos.append(payload)
    def post_events(self, *a, **k): pass
    def post_feedback(self, *a, **k): pass
    def post_calibration(self, *a, **k): pass
    def post_identity_claim(self, *a, **k): pass
    def pending(self): return 0
    def get_leaderboard(self, *a, **k): return None
    def get_insights(self, *a, **k): return None
    def get_profile(self, *a, **k): return None


def _mm(score):
    for r in (10, 60, 103, 130, 166):
        for deg in range(0, 360, 3):
            x, y = r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg))
            if score_parts(x, y)[0] == score:
                return {"x": x, "y": y}
    raise AssertionError("no point scores %s" % score)


def _app(tmp_path, sub=None):
    sub = sub or _Sub()
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 submitter=sub, telemetry_start=False)), sub


def _drive_301_checkout(c):
    """301 DO -> checkout in 6 darts: 3xT20 (rem 121), T20+T7+D20 (checkout)."""
    for _ in range(3):
        c.post("/throw", json={"confirmed_mm": _mm("T20")})
    c.post("/visit/new")
    c.post("/throw", json={"confirmed_mm": _mm("T20")})
    c.post("/throw", json={"confirmed_mm": _mm("T7")})
    return c.post("/throw", json={"confirmed_mm": _mm("D20")})


def test_solo_301_posts_combo_key_and_finish(tmp_path):
    c, sub = _app(tmp_path)
    c.post("/game/new", json={"mode": "x01", "player": "ann",
                              "config": {"start": 301}})
    r = _drive_301_checkout(c)
    assert r.status_code == 200
    assert r.json()["is_over"] is True

    keys = [p["game_mode"] for p in sub.highscores]
    assert "x01_301" in keys
    fin = [p for p in sub.highscores if p["game_mode"] == "x01_finish"]
    assert len(fin) == 1 and fin[0]["metric_kind"] == "higher_better"
    assert fin[0]["run_id"].endswith("-fin")
    assert fin[0]["metric"] == 121.0             # visit_start of the checkout visit
    # v23: the darts-to-finish row carries the leg's averages, read from the board's
    # own stats (the last dart included).
    row = next(p for p in sub.highscores if p["game_mode"] == "x01_301")
    darts = row["metric"]
    assert row["details"]["avg"] == round(301 / darts * 3, 1)
    assert row["details"]["first9"] > 0
    assert row["details"]["avg_to_170"] > 0
    assert row["details"]["finish"] == 121 and row["details"]["out"] == "double"
    assert all("board:" in ",".join(p.get("tags", [])) for p in sub.highscores)


def test_shanghai_win_boards_darts_not_points(tmp_path):
    """A Shanghai wins INSTANTLY, so its points total is truncated — a round-1 Shanghai banks 6
    where a played-out game reaches 252. Points can never rank it, so the achievement goes on its
    own board ranked by darts (best = 3), and does NOT land on the points board. Same split as
    x01's darts-to-finish vs Highest Finish."""
    c, sub = _app(tmp_path)
    c.post("/game/new", json={"mode": "shanghai", "player": "ann", "config": {"rounds": 7}})
    for s in ("S1", "D1", "T1"):                       # round 1: single + double + triple of 1
        r = c.post("/throw", json={"confirmed_mm": _mm(s)})
    assert r.json()["is_over"] is True
    keys = [p["game_mode"] for p in sub.highscores]
    assert keys == ["shanghai_hit"]                    # NOT the points board
    hit = sub.highscores[0]
    assert hit["metric"] == 3.0 and hit["metric_kind"] == "lower_better"
    assert hit["details"]["round"] == 1 and hit["details"]["score"] == 6


def test_played_out_shanghai_still_boards_points(tmp_path):
    c, sub = _app(tmp_path)
    c.post("/game/new", json={"mode": "shanghai", "player": "ann", "config": {"rounds": 2}})
    for n in (1, 2):                                   # 3 trebles a round: no S+D+T, no Shanghai
        for _ in range(3):
            c.post("/throw", json={"confirmed_mm": _mm("T%d" % n)})
    assert c.get("/status").json()["is_over"] is True
    assert [p["game_mode"] for p in sub.highscores] == ["shanghai"]
    assert sub.highscores[0]["metric"] == 27.0 and sub.highscores[0]["metric_kind"] == "higher_better"


def test_match_leg_posts_immediately_and_ranked_elo_on_end(tmp_path):
    c, sub = _app(tmp_path)
    from trainer.tests.test_identity_endpoints import tapped
    for p in ("ann", "bob"):
        assert tapped(c, c.post("/identity/new", json={"player": p})).status_code == 200
    r = c.post("/game/new", json={"mode": "match501", "player": "ann",
                                  "config": {"players": ["ann", "bob"],
                                             "legs": 2, "ranked": True, "start": 40}})
    assert r.status_code == 200
    # Ranked coerces starter_mode off → random — drive whoever actually starts.
    # Top-level status.player is the session owner, not the thrower; use state.
    players = ["ann", "bob"]
    starter = c.get("/status").json()["state"]["current_player"]
    assert starter in players
    other = players[1 - players.index(starter)]

    # Leg 1: starter D20 checkout — leg posts before match end
    d = c.post("/throw", json={"confirmed_mm": _mm("D20")}).json()
    assert any(e["type"] == "leg_complete" for e in d["events"])
    assert d["is_over"] is False
    legs1 = [p for p in sub.highscores if p.get("run_id", "").endswith("-l1")]
    assert legs1 and legs1[0]["game_mode"] == "x01_40"
    assert legs1[0]["player"] == starter
    assert legs1[0]["details"]["avg"] == 120.0        # 40 in one dart; the winning dart counts
    assert "avg_to_170" not in legs1[0]["details"]    # a leg from 40 has no scoring phase
    assert sub.elos == []

    # Leg 2: other starts (leg_starter alternates). 3x S1 then starter D20.
    for _ in range(3):
        c.post("/throw", json={"confirmed_mm": _mm("S1")})
    d2 = c.post("/throw", json={"confirmed_mm": _mm("D20")}).json()
    assert any(e["type"] == "game_over" for e in d2["events"])
    assert d2["is_over"] is True

    legs2 = [p for p in sub.highscores if p.get("run_id", "").endswith("-l2")]
    assert legs2
    assert legs2[0]["details"]["avg"] == 120.0        # leg 2 alone, not the match so far
    assert len(sub.elos) == 1
    elo = sub.elos[0]
    assert elo["winner"] == starter and elo["loser"] == other
    # The match was played from 40, and the Elo record says so (it used to hardcode 501).
    assert elo["legs_to_win"] == 2 and elo["start"] == 40
    # legs is slot-order (players list), not throw-order
    expected_legs = [2, 0] if starter == "ann" else [0, 2]
    assert elo["legs"] == expected_legs


def test_friendly_match_posts_no_elo(tmp_path):
    c, sub = _app(tmp_path)
    c.post("/game/new", json={"mode": "match501", "player": "ann",
                              "config": {"players": ["ann", "bob"], "legs": 2, "start": 40}})
    c.post("/throw", json={"confirmed_mm": _mm("D20")})       # leg 1 ann
    for _ in range(3):
        c.post("/throw", json={"confirmed_mm": _mm("S1")})    # bob visit
    d = c.post("/throw", json={"confirmed_mm": _mm("D20")}).json()
    assert d["is_over"] is True
    assert sub.elos == []
    assert any("-l" in p.get("run_id", "") for p in sub.highscores)


def test_unfinished_casual_player_posts_nothing(tmp_path):
    """Only the player who checked out posts a darts-to-finish highscore."""
    c, sub = _app(tmp_path)
    # start must be one of 170/301/501/701; SO so ann finishes on BULL
    r = c.post("/game/new", json={
        "mode": "x01", "player": "ann",
        "config": {"start": 170, "double_out": False, "players": ["ann", "bob"]},
    })
    assert r.status_code == 200
    # ann: T20+T20+BULL = 170 checkout; bob equalizes a visit without finishing (race mode)
    c.post("/throw", json={"confirmed_mm": _mm("T20")})
    c.post("/throw", json={"confirmed_mm": _mm("T20")})
    c.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})   # BULL
    c.post("/visit/new")
    for _ in range(3):
        c.post("/throw", json={"confirmed_mm": _mm("S1")})
    c.post("/visit/new")
    assert c.get("/status").json()["is_over"] is True

    board_posts = [p for p in sub.highscores if p["game_mode"].startswith("x01_170")]
    assert [p["player"] for p in board_posts] == ["ann"]
    assert board_posts[0]["game_mode"] == "x01_170_so"
    assert board_posts[0]["details"]["avg"] == 170.0
    # bob must not appear on any board row
    assert all(p["player"] == "ann" for p in sub.highscores)


def test_game_new_validates_x01_start(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/game/new", json={"mode": "x01", "player": "ann",
                                  "config": {"start": 999}})
    assert r.status_code == 400
    assert "start" in r.json()["detail"]


def test_game_new_ranked_needs_bound_players(tmp_path):
    c, _ = _app(tmp_path)
    # ann signed in; a seat placeholder is not (a typed name now gets an ID)
    assert c.post("/identity/new", json={"player": "ann"}).status_code == 200
    r = c.post("/game/new", json={"mode": "match501", "player": "ann",
                                  "config": {"players": ["ann", "Player 2"],
                                             "legs": 2, "ranked": True}})
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert "Player 2" in detail or "crypto unavailable" in detail


def test_settings_groups_roundtrip(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/settings/groups", json={"passphrase": "nia-league-2026",
                                         "name": "Nia"})
    assert r.status_code == 200
    h = r.json()["hash"]
    assert c.get("/settings/groups").json()["groups"] == [{"hash": h, "name": "Nia"}]
    assert c.post("/settings/groups/remove", json={"hash": h}).json()["removed"] is True


def test_leaderboard_scope_board_serves_local(tmp_path, mk_app):
    # board scope is local-first (no central); global marks offline when no central configured
    app = mk_app(_frames,
                     telemetry_start=False)
    c = TestClient(app)
    r = c.get("/leaderboard", params={"mode": "x01", "scope": "board"})
    assert r.status_code == 200
    assert r.json()["scope"] == "board"
    r2 = c.get("/leaderboard", params={"mode": "x01", "scope": "global"})
    assert r2.json().get("offline") is True
