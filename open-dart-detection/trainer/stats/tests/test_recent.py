"""/home/recent: a player's recent games for the home screen."""
from trainer.stats.recent import recent_games, x01_average


def game(mode, ended, metric=None, player="carla", players=None, kind="higher_better",
         status="finished", winner=None, avg=None, **cfg):
    config = {"players": players or [player], **cfg}
    summary = {"players": config["players"]}
    if winner is not None:
        summary["winner"] = winner
    if avg is not None:
        summary["three_dart_avg"] = avg
    return {"run_id": "%s-%s" % (mode, ended), "mode": mode, "config": config, "player": player,
            "started_ts": ended - 300, "ended_ts": ended, "status": status, "metric": metric,
            "metric_kind": kind, "summary": summary}


def test_recent_lists_one_entry_per_key_newest_first():
    rows = [game("bobs_27", 100, 300), game("bobs_27", 200, 412),
            game("x01", 150, 21, start=301, double_out=True, kind="lower_better"),
            game("x01", 160, 18, start=501, double_out=True, kind="lower_better")]
    out = recent_games(rows, "Carla", limit=3)
    assert [e["key"] for e in out] == ["bobs_27", "x01:501_do", "x01:301_do"]
    assert out[0]["last"] == {"kind": "value", "value": 412.0}
    assert out[0]["label"] == "Bob's 27"
    assert out[0]["config"]["players"] == ["carla"]


def test_best_respects_lower_is_better():
    rows = [game("x01", 100, 24, start=301, kind="lower_better"),
            game("x01", 200, 21, start=301, kind="lower_better"),
            game("x01", 300, 27, start=301, kind="lower_better")]
    e = recent_games(rows, "carla")[0]
    assert e["best"] == 21.0 and e["lower_better"] is True
    assert e["last"]["value"] == 27.0


def test_a_two_player_match_is_not_a_trainer_quick_card():
    rows = [game("match501", 100, players=["carla", "owen"], winner="Carla", start=501),
            game("cricket", 200, players=["carla", "owen"], winner="owen"),
            game("bobs_27", 50, 300)]
    assert [e["mode"] for e in recent_games(rows, "carla")] == ["bobs_27"]


def test_aborted_and_corrupt_rows_are_skipped():
    rows = [game("bobs_27", 100, 300, status="aborted"),
            {"run_id": "x", "mode": "shanghai", "config": {}, "player": "carla", "ended_ts": None,
             "status": "finished", "metric": None, "metric_kind": None, "summary": None},
            {"run_id": "y", "mode": "count_up", "config": None, "player": "carla", "ended_ts": 50,
             "status": "finished", "metric": "not a number", "summary": "garbage"},
            game("bobs_27", 300, 412)]
    out = recent_games(rows, "carla")
    assert [e["key"] for e in out][0] == "bobs_27"
    assert all(e["key"] != "shanghai" for e in out)


def test_a_game_another_player_played_is_not_mine():
    rows = [game("bobs_27", 100, 300, player="owen")]
    assert recent_games(rows, "carla") == []


def test_x01_average_uses_the_last_n_games():
    rows = [game("x01", t, 20, start=501, avg=a, kind="lower_better") for t, a in
            ((1, 30.0), (2, 40.0), (3, 50.0), (4, 60.0))]
    avg, n = x01_average(rows, "carla", n=2)
    assert n == 2 and avg == 55.0
    assert x01_average([], "carla") == (None, 0)


def test_unknown_player_is_empty_not_an_error():
    assert recent_games([], "nobody") == []


def test_an_online_match_is_not_offered_on_the_home():
    """Its rematch belongs to ocdarts.com; replayed here it would start a LOCAL match
    against the online opponent."""
    online = game("match501", 300, players=["carla", "owen"], winner="carla", start=501)
    online["summary"]["online"] = {"match_id": "abc", "slot": 0}
    rows = [online, game("bobs_27", 200, 412)]
    assert [e["mode"] for e in recent_games(rows, "carla")] == ["bobs_27"]


def test_a_corrupt_x01_start_is_skipped_not_a_500():
    bad = game("x01", 300, 20, kind="lower_better")
    bad["config"]["start"] = "five hundred"
    assert [e["mode"] for e in recent_games([bad, game("bobs_27", 200, 412)], "carla")] == ["bobs_27"]


def test_a_co_players_metric_is_never_reported_as_mine():
    """the row's metric belongs to the row's player."""
    theirs = game("bobs_27", 300, 999, player="owen", players=["owen", "carla"])
    mine = game("bobs_27", 200, 412)
    e = recent_games([theirs, mine], "carla")[0]
    assert e["best"] == 412.0
    assert e["last"] == {"kind": "value", "value": 412.0}


def test_x01_average_reads_a_match_from_this_players_seat():
    m = game("match501", 3, players=["owen", "carla"], start=501)
    m["summary"].update({"three_dart_avg": [70.0, 20.0],        # the final leg only
                         "match_avg": [55.0, 45.0]})
    solo = game("x01", 2, 20, start=501, avg=35.0, kind="lower_better")
    assert x01_average([m, solo], "carla") == (40.0, 2)
    assert x01_average([m], "owen") == (55.0, 1)
    old = game("match501", 4, players=["owen", "carla"], start=501)   # no match_avg: skipped
    assert x01_average([old], "carla") == (None, 0)


#: games started from the Play tab never fill Trainer's quick cards.

def test_a_play_tab_x01_or_cricket_is_not_a_trainer_quick_card():
    rows = [game("bobs_27", 100, 300),
            game("x01", 200, 21, start=501, kind="lower_better", origin="play"),
            game("cricket", 300, players=["carla", "owen"], winner="carla", origin="play")]
    assert [e["key"] for e in recent_games(rows, "carla")] == ["bobs_27"]


def test_every_play_only_party_mode_is_left_out():
    modes = ["party501", "gotcha", "killer", "tictactoe", "golf", "pin_sniper", "beat_score", "scram"]
    rows = [game("bobs_27", 1, 300)] + [game(m, 10 + i, 5, players=["carla", "owen"], winner="carla")
                                        for i, m in enumerate(modes)]
    assert [e["mode"] for e in recent_games(rows, "carla", limit=10)] == ["bobs_27"]


def test_old_play_rows_with_teams_or_more_than_two_players_are_left_out():
    rows = [game("bobs_27", 1, 300),
            game("x01", 10, players=["carla", "owen", "ann"], winner="carla", start=501),
            game("cricket", 20, players=["carla", "owen", "ann", "ben"], winner="ann"),
            game("x01", 30, players=["carla", "owen", "ann", "ben"], winner="carla", start=301,
                 teams=[["carla", "ann"], ["owen", "ben"]])]
    assert [e["mode"] for e in recent_games(rows, "carla", limit=10)] == ["bobs_27"]


def test_a_one_player_game_stays_and_a_game_with_several_players_is_left_out():
    rows = [game("bobs_27", 100, 300),
            game("x01", 200, 21, start=501, kind="lower_better"),
            game("match501", 300, players=["carla", "owen"], winner="carla", start=501),
            game("cricket", 400, players=["carla", "owen"], winner="owen"),
            game("cricket", 500, 20, players=["carla"])]
    out = recent_games(rows, "carla", limit=10)
    assert [e["mode"] for e in out] == ["cricket", "x01", "bobs_27"]
    assert all(len(e["config"].get("players") or ["carla"]) == 1 for e in out)


def test_a_marked_trainer_game_with_several_players_is_left_out():
    rows = [game("bobs_27", 100, 300, players=["carla", "owen", "ann"], origin="trainer"),
            game("count_up", 200, 400, players=["carla", "owen", "ann", "ben"], origin="trainer"),
            game("golf", 300, 30, players=["carla", "owen"], winner="carla", origin="trainer"),
            game("x01", 400, 21, start=501, kind="lower_better", origin="trainer")]
    assert [e["mode"] for e in recent_games(rows, "carla", limit=10)] == ["x01"]


def test_a_two_player_game_marked_trainer_is_left_out_and_a_one_player_one_stays():
    rows = [game("x01", 100, 21, start=501, kind="lower_better", origin="trainer",
                 players=["carla", "owen"]),
            game("x01", 200, 18, start=501, kind="lower_better", origin="trainer")]
    out = recent_games(rows, "carla", limit=10)
    assert [e["key"] for e in out] == ["x01:501_do"]
    assert out[0]["config"]["players"] == ["carla"]
