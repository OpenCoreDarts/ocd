"""A game where each player has their own rules is read with THAT player's rules: Party 501, and a
501 with Handicap. One list of starts in a row's config must never reach a number."""
from trainer.games.registry import make_game
from trainer.stats import big_scores, chalk, practice, recent
from trainer.stats import window as w
from trainer.stats.packs.x01 import by_setting
from trainer.stats.practice import last7
from trainer.stats.recap import _x01_kind, build_recap
from trainer.stats.store import StatsStore
from trainer.stats.x01_metrics import seat_config

OWN = {"players": ["ann", "bob", "cat"], "start": [501, 301, 301], "double_out": [True, True, False],
       "double_in": [False, True, False]}


def _store(tmp_path):
    return StatsStore(str(tmp_path / "stats.db"))


def _throw(s, run, ts, score="T20", dart=1, **ctx):
    s.add_throw(run_id=run, round_idx=1, dart_in_visit=dart, captured_ts=ts, score=score, sector=20,
                ring="triple", x_mm=0.0, y_mm=103.0, proposed_mm=None, source="auto", corrected=False,
                late_add=False, context=ctx)


def _game(s, mode, base, ts, cfg=OWN):
    runs = [("%s-p%d" % (base, i), n) for i, n in enumerate(cfg["players"])]
    s.start_multi(runs, mode, {**cfg, "origin": "trainer"}, "board-a", ts)
    for i, (run, _n) in enumerate(runs):
        for d in (1, 2, 3):
            _throw(s, run, ts + d, dart=d, remaining_before=300, visit_start=300, opened=True)
        s.finish_game(run, ts + 10, 3.0, "lower_better",
                      {"game": "x01", "darts": 3, "three_dart_avg": 180.0, "won": i == 0})


def _rules(row):
    cfg = seat_config(row)
    assert cfg is not None
    return cfg


def test_seat_config_reads_the_seat_from_the_run():
    assert _rules({"run_id": "r-p1", "config": OWN})["start"] == 301
    assert _rules({"run_id": "r-p1", "config": OWN})["double_in"] is True
    assert _rules({"run_id": "r-p2", "config": OWN})["double_out"] is False
    # a row that names no seat: the player's name says it
    assert _rules({"run_id": "r", "player": "Bob", "config": OWN})["start"] == 301
    plain = {"players": ["ann"], "start": 501}
    assert seat_config({"run_id": "r", "config": plain}) == plain


def test_a_handicap_501_counts_under_each_players_own_rules(tmp_path):
    s = _store(tmp_path)
    _game(s, "x01", "r-h", 100.0)
    assert [(u.mode, u.variant) for u in w.collect(s, "ann")] == [("x01", "501_do")]
    assert [(u.mode, u.variant) for u in w.collect(s, "bob")] == [("x01", "301_do_di")]
    assert [(u.mode, u.variant) for u in w.collect(s, "cat")] == [("x01", "301_so")]


def test_party_501_counts_as_the_501_with_the_same_rules(tmp_path):
    s = _store(tmp_path)
    _game(s, "party501", "r-p", 100.0)
    s.new_game("r-solo", "x01", {"start": 501}, "ann", "board-a", 200.0)
    _throw(s, "r-solo", 201.0, remaining_before=501, visit_start=501)
    s.finish_game("r-solo", 210.0, 1.0, "lower_better", {"game": "x01"})
    units = w.collect(s, "ann")
    assert [(u.mode, u.variant) for u in units] == [("x01", "501_do")] * 2
    assert {m["key"]: m["units"] for m in w.available(units)} == {
        "x01:501_do": 2, "x01:*": 2, "doubles:*": 2}
    assert [(u.mode, u.variant) for u in w.collect(s, "cat")] == [("x01", "301_so")]


def test_a_180_in_party_501_is_a_180(tmp_path):
    s = _store(tmp_path)
    _game(s, "party501", "r-p", 100.0)
    assert {r["player"]: r["n180"] for r in big_scores.big_scores(s)} == {"ann": 1, "bob": 1, "cat": 1}


def test_the_average_of_the_last_games_includes_party_501(tmp_path):
    s = _store(tmp_path)
    _game(s, "party501", "r-p", 100.0)
    assert recent.x01_average(s.games(), "ann") == (180.0, 1)


def test_a_handicap_game_shows_among_the_recent_games(tmp_path):
    s = _store(tmp_path)
    _game(s, "x01", "r-h", 100.0)
    assert [r["key"] for r in recent.recent_games(s.games(), "bob")] == ["x01:301_do_di"]


def test_the_result_page_sets_party_501_beside_the_players_other_501s(tmp_path):
    s = _store(tmp_path)
    for i in range(2):
        run = "r-s%d" % i
        s.new_game(run, "x01", {"start": 501}, "ann", "board-a", 10.0 * i)
        for d in (1, 2, 3):
            _throw(s, run, 10.0 * i + d, dart=d, remaining_before=300, visit_start=300)
        s.finish_game(run, 10.0 * i + 5, 3.0, "lower_better", {"game": "x01", "darts": 3, "three_dart_avg": 60.0})
    _game(s, "party501", "r-p", 100.0)
    body = build_recap(s, "r-p-p0")
    assert body["mode"] == "party501"
    assert body["by_player"]["ann"]["career"] == {"value": 60.0, "delta": 120.0, "n_games": 2}


def test_a_personal_best_is_only_against_the_players_same_rules():
    def row(seat, cfg=OWN):
        return {"run_id": "r-p%d" % seat, "config": cfg}
    assert _x01_kind(row(0)) == _x01_kind({"run_id": "s", "config": {"start": 501}})
    assert len({_x01_kind(row(i)) for i in range(3)}) == 3
    assert _x01_kind({"run_id": "s", "player": "zoe", "config": OWN}) is None


def test_a_row_that_names_no_seat_is_left_out_not_guessed(tmp_path):
    s = _store(tmp_path)
    s.new_game("r-x", "x01", OWN, "zoe", "board-a", 1.0)
    _throw(s, "r-x", 2.0, remaining_before=501, visit_start=501)
    s.finish_game("r-x", 3.0, 3.0, "lower_better", {"game": "x01"})
    assert w.collect(s, "zoe") == [] and recent.recent_games(s.games(), "zoe") == []


def test_party_501_counts_as_a_match_game_in_the_last_seven_days(tmp_path):
    s = _store(tmp_path)
    _game(s, "party501", "r-p", 100.0)
    assert {r["label"]: r["n"] for r in last7(s.games(), "ann", 200.0)}["Match"] == 1


def _leg(party):
    throws = [{"score": "D20", "round_idx": 1, "context": {"at_double": True, "won": True}}]
    return w.Unit("r%s" % party, "x01", "501_do", throws, 1.0, True, party=party)


def test_the_tables_by_setting_name_party_501():
    names = [r[0] for r in by_setting([_leg(False), _leg(True)])[0]["rows"]]
    assert names == ["Solo 501", "Party 501"]


def _board(s, cfg):
    board = chalk.view(make_game("party501", cfg), s, "r", 1)
    assert board is not None
    return board


def test_the_visit_list_starts_and_finishes_each_player_by_their_own_rules(tmp_path):
    s = _store(tmp_path)
    s.start_multi([("r-p%d" % i, n) for i, n in enumerate(OWN["players"])], "party501", OWN, "board-a", 1.0)
    board = _board(s, OWN)
    assert [(c["start"], c["out"]) for c in board["cols"]] == [
        (501, "double"), (301, "double"), (301, "straight")]
    even = _board(s, {"players": ["ann", "bob"]})
    assert all("out" not in c for c in even["cols"]) and even["out"] == "double"


def test_the_coach_line_reads_the_players_own_darts_of_a_shared_board(tmp_path, monkeypatch):
    """Every seat's row names all players; the newest one is another player's."""
    s = _store(tmp_path)
    _game(s, "party501", "r-p", 100.0)
    s.finish_game("r-p-p2", 111.0, 3.0, "lower_better", {"game": "x01"})
    read = []
    monkeypatch.setattr(practice, "_diagnosis_for", lambda _s, _p, g, mine, _x: read.append((g["run_id"], len(mine))))
    practice._diagnosis(s, s.games(), "ann")
    assert read == [("r-p-p0", 3)]
