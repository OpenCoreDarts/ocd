"""2-3 player games build the MultiPlayer wrapper server-side, attribute throws + stats per
player, and reject bad configs. Solo and match501 are never wrapped."""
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


class _Sub(NullCentral):
    configured = True               # stands in for a real central
    def __init__(self): self.highscores = []
    def submit_throw(self, *a, **k): pass
    def post_highscore(self, payload): self.highscores.append(payload)
    def post_elo(self, *a, **k): pass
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


def test_two_player_builds_wrapper_and_attributes_per_player(tmp_path):
    c, sub = _app(tmp_path)
    c.post("/game/new", json={"mode": "count_up", "player": "Ann",
                              "config": {"rounds": 2, "players": ["Ann", "Bob"]}})
    v = c.get("/status").json()
    assert v["state"]["multiplayer"] is True and v["state"]["players"] == ["Ann", "Bob"]
    assert v["state"]["current_player"] == "Ann"

    c.post("/throw", json={"confirmed_mm": _mm("T20")})     # Ann's dart
    store = StatsStore(str(tmp_path))
    runs = {g["run_id"]: g for g in store.games()}
    p0 = [r for r in runs if r.endswith("-p0")][0]
    assert store.throws(p0)                                 # Ann's throw under her run
    assert runs[p0]["player"] == "ann"


def test_more_than_four_players_422(tmp_path):
    """Play v2 (0.11.78) raised the ceiling to four; five is still refused."""
    c, _ = _app(tmp_path)
    r = c.post("/game/new", json={"mode": "count_up", "player": "a",
                                  "config": {"players": ["a", "b", "c", "d", "e"]}})
    assert r.status_code == 422


def test_duplicate_names_422(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/game/new", json={"mode": "count_up", "player": "Alex",
                                  "config": {"players": ["Alex", "alex"]}})
    assert r.status_code == 422


def test_solo_is_not_wrapped(tmp_path):
    c, _ = _app(tmp_path)
    c.post("/game/new", json={"mode": "count_up", "player": "solo", "config": {"rounds": 2}})
    v = c.get("/status").json()
    assert not v["state"].get("multiplayer")


def test_match501_is_not_double_wrapped(tmp_path):
    c, _ = _app(tmp_path)
    c.post("/game/new", json={"mode": "match501", "player": "Ann",
                              "config": {"players": ["Ann", "Bob"], "legs": 1}})
    v = c.get("/status").json()
    # match501 today reports its own H2H state (players+remaining), NOT the generic wrapper shape
    assert v["state"]["game"] == "match501"
    assert not v["state"].get("multiplayer")                # not the generic wrapper


def test_undo_mid_multiplayer_visit_restores_turn_state(tmp_path):
    # /undo deep-copies st.game (the wrapper), so cur/sub-games roll back automatically.
    c, _ = _app(tmp_path)
    c.post("/game/new", json={"mode": "count_up", "player": "Ann",
                              "config": {"rounds": 2, "players": ["Ann", "Bob"]}})
    c.post("/throw", json={"confirmed_mm": _mm("T20")})     # Ann dart 1
    v = c.get("/status").json()
    assert v["state"]["per_player"][0]["scoreboard"]["value"] == 60
    c.post("/undo")
    v = c.get("/status").json()
    assert v["state"]["current_player"] == "Ann"           # still Ann's turn
    assert v["state"]["per_player"][0]["scoreboard"]["value"] == 0   # dart rolled back


def test_generic_game_over_posts_a_highscore_per_player(tmp_path):
    c, sub = _app(tmp_path)
    c.post("/game/new", json={"mode": "count_up", "player": "Ann",
                              "config": {"rounds": 1, "players": ["Ann", "Bob"]}})
    # 1 round = 3 darts each; drive both players to game over
    for _ in range(3):
        c.post("/throw", json={"confirmed_mm": _mm("T20")})   # Ann
    c.post("/visit/new")
    for _ in range(3):
        c.post("/throw", json={"confirmed_mm": _mm("S1")})    # Bob
    c.post("/visit/new")
    names = sorted(h["player"].lower() for h in sub.highscores)
    assert names == ["ann", "bob"]                          # one highscore per player
    assert all(h["game_mode"] == "count_up" for h in sub.highscores)


def test_race_equalizing_pull_posts_highscores_and_finishes_runs(tmp_path):
    """Race modes flip is_over on the equalizing PULL (new_visit), not on a throw.
    _begin_visit must record results — otherwise the podium shows and nothing is saved.
    Only the winner posts a board row (bob unfinished → no highscore)."""
    c, sub = _app(tmp_path)
    # start must be 170/301/501/701; SO so Ann can finish T20+T20+BULL
    c.post("/game/new", json={
        "mode": "x01", "player": "Ann",
        "config": {"start": 170, "double_out": False, "players": ["Ann", "Bob"]},
    })
    # Ann checkouts in 3 darts — game not over until Bob's equalizing visit
    c.post("/throw", json={"confirmed_mm": _mm("T20")})
    c.post("/throw", json={"confirmed_mm": _mm("T20")})
    c.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})   # BULL
    assert c.get("/status").json()["is_over"] is False
    assert sub.highscores == []
    c.post("/visit/new")                                    # Ann pulls -> Bob
    # Bob's equalizing visit keeps a tie alive to its last dart (170 SO: T20 -> 110, T20 -> 50 =
    # one bull) — a visit that can no longer tie ends the race on the spot.
    for seg in ("T20", "T20", "S1"):
        c.post("/throw", json={"confirmed_mm": _mm(seg)})
    assert sub.highscores == []                             # still not over until Bob pulls
    c.post("/visit/new")                                    # Bob pulls -> equalized, over
    assert c.get("/status").json()["is_over"] is True
    names = [h["player"].lower() for h in sub.highscores]
    assert names == ["ann"]                                 # only a finished run posts
    assert all(h["game_mode"] == "x01_170_so" for h in sub.highscores)
    store = StatsStore(str(tmp_path))
    finished = [g for g in store.games() if g["status"] == "finished"]
    assert len(finished) == 2                               # stats still finish both runs
    assert {g["player"] for g in finished} == {"ann", "bob"}


def test_race_clock_boards_only_players_who_finished(tmp_path):
    """Around the Clock is a RACE: the game ends when the FIRST player goes all the way round —
    1..20 then the BULL on the default config (then visits equalize). The loser never finished,
    so their darts-thrown is not a result — and on a `lower_better` board an unfinished sprint
    outranks the actual winner. Same rule as x01: only a
    FINISHED run carries a board row."""
    c, sub = _app(tmp_path)
    c.post("/game/new", json={"mode": "around_the_clock", "player": "Ann",
                              "config": {"players": ["Ann", "Bob"]}})   # bull_finish defaults ON
    target = 1                                              # Ann hits 1..20, then the Bull
    for _ in range(20):                                     # bounded: Ann needs 7 visits
        if c.get("/status").json()["is_over"]:
            break
        ann = c.get("/status").json()["state"]["current_player"] == "Ann"
        for _ in range(3):
            if not ann:
                c.post("/throw", json={"confirmed_mm": _mm("S19")})   # never Bob's target
            elif target <= 20:
                c.post("/throw", json={"confirmed_mm": _mm("S%d" % target)})
                target += 1
            else:
                c.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})   # BULL finishes
        c.post("/visit/new")                                # the pull rotates / equalizes
    v = c.get("/status").json()
    assert v["is_over"] is True
    per = v["state"]["per_player"]
    assert per[0]["is_over"] is True and per[1]["is_over"] is False   # Ann cleared, Bob did not
    assert [h["player"].lower() for h in sub.highscores] == ["ann"]
    store = StatsStore(str(tmp_path))
    finished = [g for g in store.games() if g["status"] == "finished"]
    assert {g["player"] for g in finished} == {"ann", "bob"}   # stats still finish both runs


def test_shanghai_ends_the_match_and_only_the_winner_boards(tmp_path):
    """A Shanghai wins instantly even from behind on points. The opponent's run stops where it is,
    so it is not a result and never boards; the winner goes on the darts board, not points."""
    c, sub = _app(tmp_path)
    c.post("/game/new", json={"mode": "shanghai", "player": "Bob",
                              "config": {"rounds": 7, "players": ["Bob", "Ann"]}})
    for _ in range(3):                                  # Bob opens with 3 x T1 = 9 points
        c.post("/throw", json={"confirmed_mm": _mm("T1")})
    c.post("/visit/new")
    assert c.get("/status").json()["state"]["current_player"] == "Ann"
    for s in ("S1", "D1", "T1"):                        # Ann shanghais round 1 for 6
        c.post("/throw", json={"confirmed_mm": _mm(s)})
    v = c.get("/status").json()
    assert v["is_over"] is True and v["state"]["winner"] == "Ann"
    assert [(h["player"].lower(), h["game_mode"], h["metric"]) for h in sub.highscores] == [
        ("ann", "shanghai_hit", 3.0)]


def test_cricket_noscore_boards_only_the_player_who_closed_out(tmp_path):
    """cricket `noscore` scores DARTS TO CLOSE ALL SEVEN, `lower_better`. The game ends mid-visit,
    so the loser has spent FEWER darts — boarding them puts a 0/7 run above the winner. Only a
    player who actually closed out has a darts-to-close-out score."""
    c, sub = _app(tmp_path)
    c.post("/game/new", json={"mode": "cricket", "player": "Ann",
                              "config": {"variant": "noscore", "players": ["Ann", "Bob"]}})
    for n in (20, 19, 18, 17, 16, 15):          # Ann closes one number per visit with 3 trebles
        for _ in range(3):
            c.post("/throw", json={"confirmed_mm": _mm("T%d" % n)})
        c.post("/visit/new")
        for _ in range(3):
            c.post("/throw", json={"confirmed_mm": _mm("S3")})    # Bob: never a cricket number
        c.post("/visit/new")
    c.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})     # Ann: BULL = 2 marks
    c.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})     # BULL closes it -> Ann wins
    v = c.get("/status").json()
    assert v["is_over"] is True and v["state"]["winner"] == "Ann"
    assert [h["player"].lower() for h in sub.highscores] == ["ann"]
    assert [r["player"] for r in v["state"]["standings"]] == ["Ann", "Bob"]


def _close_all(c, between=None):
    for n in (20, 19, 18, 17, 16, 15):
        for _ in range(3):
            c.post("/throw", json={"confirmed_mm": _mm("T%d" % n)})
        c.post("/visit/new")
        if between:
            between()
    c.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})
    c.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})


def test_cricket_cut_throat_boards_only_the_winner(tmp_path):
    """Cut-throat ranks the FEWEST points taken: a loser who took none would rank first."""
    c, sub = _app(tmp_path)
    c.post("/game/new", json={"mode": "cricket", "player": "Ann",
                              "config": {"variant": "cutthroat", "players": ["Ann", "Bob"]}})

    def bob():
        for _ in range(3):
            c.post("/throw", json={"confirmed_mm": _mm("S3")})
        c.post("/visit/new")
    _close_all(c, between=bob)
    v = c.get("/status").json()
    assert v["is_over"] is True and v["state"]["winner"] == "Ann"
    assert [h["player"].lower() for h in sub.highscores] == ["ann"]


def test_a_one_player_cut_throat_game_is_not_boarded(tmp_path):
    """Alone, nobody can score on you: every solo Cut-throat game would end on 0 points, the best possible."""
    c, sub = _app(tmp_path)
    c.post("/game/new", json={"mode": "cricket", "player": "Ann", "config": {"variant": "cutthroat"}})
    _close_all(c)
    assert c.get("/status").json()["is_over"] is True
    assert sub.highscores == []
