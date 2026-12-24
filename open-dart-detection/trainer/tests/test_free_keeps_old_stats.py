"""After "Free this name" the board's own Stats, Home, results and leaderboard keep the old games with
the OLD ID, and the new holder of the name starts fresh. stats.db and the local leaderboard keep every row as written; the one resolver
(TrainerContext.name_aliases + previous_ids over bindings.json) files each row by the npub recorded at
play time, or — with none — by when it was played. The old ID's games read as "<name> (previous ID)".
"""
import json
import time

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
LABEL = "Alex (previous ID)"


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id=RIG)


def _game(s, run, ts, npub=None, metric=40.0, mode="count_up"):
    cfg = {"player_npubs": {"alex": npub}} if npub else {}
    s.new_game(run, mode, cfg, "Alex", RIG, ts)
    ctx = {"thrower_npub": npub} if npub else {}
    for k in range(3):
        s.add_throw(run, 1, k + 1, ts + k, "T20", 20, "triple", 0.0, 100.0, None, "manual", False, False, ctx)
    s.finish_game(run_id=run, ended_ts=ts + 5, metric=metric, metric_kind="higher_better", summary={})


@pytest.fixture
def freed(tmp_path):
    """Alex played before and with a board-made ID, lost it (removed, words lost), the name was freed
    and Alex's name went to a new person, who played once."""
    c = TestClient(_app(tmp_path))
    c.post("/roster", json={"player": "Alex"})
    old = _npub_of(str(tmp_path), "Alex")
    s = StatsStore(str(tmp_path))
    _game(s, "plain-1", 1000.0, metric=30.0)                         # before Alex had an ID
    _game(s, "old-1", 2000.0, npub=old, metric=90.0)
    ctx = c.app.state.ctx
    ctx.local_lb.add({"player": "Alex", "game_mode": "count_up", "metric": 90.0, "run_id": "old-1"}, "2000")
    assert c.post("/identity/forget", json={"player": "Alex"}).status_code == 200
    r = c.post("/identity/free", json={"player": "Alex"})
    assert r.status_code == 200, r.text
    new = r.json()["npub"]
    later = time.time() + 60
    _game(s, "new-1", later, npub=new, metric=50.0)
    ctx.local_lb.add({"player": "Alex", "game_mode": "count_up", "metric": 50.0, "run_id": "new-1"}, str(later))
    return c, tmp_path, old, new


def test_home_and_stats_show_the_new_holder_only_their_own_games(freed):
    c, *_ = freed
    recent = c.get("/home/recent", params={"player": "Alex"}).json()["recent"]
    assert [(g["mode"], g["best"]) for g in recent] == [("count_up", 50.0)]      # not the old 90
    sp = c.get("/stats/player", params={"player": "Alex", "mode": "count_up"}).json()
    assert sp["window"]["current"] == 1


def test_the_old_ids_games_are_under_its_previous_name(freed):
    c, *_ = freed
    sp = c.get("/stats/player", params={"player": LABEL, "mode": "count_up"}).json()
    assert sp["window"]["current"] == 2
    recent = c.get("/home/recent", params={"player": LABEL}).json()["recent"]
    assert [(g["mode"], g["best"]) for g in recent] == [("count_up", 90.0)]
    board = {p["player"]: p for p in c.get("/stats/board").json()["players"]}
    assert board["alex"]["games"] == 1 and board["alex (previous id)"]["games"] == 2
    assert board["alex (previous id)"]["display"] == LABEL


def test_the_result_of_an_old_game_names_the_previous_id(freed):
    c, *_ = freed
    body = c.get("/stats/run/old-1").json()
    assert body["players"][0]["display"] == LABEL
    new = c.get("/stats/run/new-1").json()["by_player"]["alex"]
    assert new["career"]["n_games"] == 0                              # no personal best from the old ID
    d = c.get("/stats/diagnosis/old-1").json()
    assert list(d["by_player"]) == ["alex (previous id)"]


def test_the_boards_leaderboard_keeps_the_old_score_with_the_old_id(freed):
    c, *_ = freed
    rows = c.get("/leaderboard", params={"mode": "count_up", "scope": "board"}).json()["entries"]
    assert [(e["player"], e["metric"]) for e in rows] == [(LABEL, 90.0), ("Alex", 50.0)]


def test_the_boards_180s_list_keeps_the_old_ids_darts(freed):
    c, out, *_ = freed
    s = StatsStore(str(out))
    for run, ts in (("x-old", 2500.0), ("x-new", time.time() + 120)):
        s.new_game(run, "x01", {"start": 501}, "Alex", RIG, ts)
        for k in range(3):
            s.add_throw(run, 1, k + 1, ts + k, "T20", 20, "triple", 0.0, 100.0, None, "manual", False, False, {})
    rows = c.get("/leaderboard", params={"mode": "x01_180", "scope": "board"}).json()["entries"]
    assert {e["player"] for e in rows} >= {"alex", "alex (previous id)"}


def test_stats_db_and_the_local_board_keep_the_rows_as_written(freed):
    c, out, *_ = freed
    assert {g["player"] for g in StatsStore(str(out)).games()} == {"Alex"}
    raw = json.load(open(out / "highscores.json"))
    assert {e["player"] for e in raw["count_up"]} == {"Alex"}
