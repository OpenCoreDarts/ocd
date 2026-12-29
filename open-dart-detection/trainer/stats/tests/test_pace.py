"""How long a leg takes on this board, from its own matches: the estimate on the tournament page."""
import pytest

from trainer.stats.pace import DEFAULT_PACE, board_pace
from trainer.stats.store import StatsStore

FULL = {"players": ["ann", "bob"], "start": 501, "double_out": True, "legs_to_win": 1}


@pytest.fixture
def store(tmp_path):
    s = StatsStore(str(tmp_path))
    yield s
    s.close()


def match(store, n, minutes, *, config=None, mode="match501", run_id=None, finish=True, tracked=1,
          pause_min=0.0):
    """A match whose legs took `minutes` each: a dart every 30 s, one pause in the first leg."""
    run = run_id or "r-%03d" % n
    t = n * 100_000.0
    store.new_game(run, mode, dict(FULL) if config is None else config, "ann", "board-a", t)
    if not tracked:
        store._db.execute("UPDATE games SET tracked=0 WHERE run_id=?", (run,))
    rows = []
    for leg, m in enumerate(minutes, 1):
        for i in range(int(m * 2) + (1 if leg == 1 else 0)):
            rows.append((run, i // 6, i % 3, t, "S20", "single", '{"leg": %d, "thrower": "ann"}' % leg))
            t += 30
            if leg == 1 and i == 3:
                t += pause_min * 60
    with store._db:         # one commit: a commit per dart takes seconds on a slow disk
        store._db.executemany("INSERT INTO throws (run_id, round_idx, dart_in_visit, captured_ts, score,"
                              " ring, context) VALUES (?,?,?,?,?,?,?)", rows)
    if finish:
        store.finish_game(run, t, 60.0, "three_dart_avg", {})
    return run


def test_a_new_board_says_what_is_usual(store):
    assert board_pace(store) == {**DEFAULT_PACE, "source": "default", "sample_legs": 0}
    for n in range(4):
        match(store, n, [20])
    assert board_pace(store) == {**DEFAULT_PACE, "source": "default", "sample_legs": 4}
    assert board_pace(None)["source"] == "default"


def test_five_legs_are_enough_to_know_the_board(store):
    for n, m in enumerate((6, 7, 8, 9, 20)):
        match(store, n, [m])
    got = board_pace(store)
    assert (got["source"], got["sample_legs"]) == ("board", 5)
    assert got["leg_501_do_avg_min"] == 8.0                       # the middle one, not the mean
    assert got["leg_501_do_slow_min"] == 10.0                     # a quarter more at the least
    assert (got["gap_avg_min"], got["gap_max_min"]) == (1.5, 2.5)


def test_a_wide_spread_makes_the_slow_leg_slower(store):
    for n, m in enumerate((6, 6, 8, 14, 16)):
        match(store, n, [m])
    assert board_pace(store)["leg_501_do_slow_min"] == 14.0


def test_every_leg_of_a_match_counts_and_a_break_does_not(store):
    match(store, 1, [6, 8, 10, 8, 8], pause_min=25)
    got = board_pace(store)
    assert (got["sample_legs"], got["leg_501_do_avg_min"]) == (5, 8.0)


@pytest.mark.parametrize("kw", [
    dict(config={**FULL, "start": 301}), dict(config={**FULL, "start": [501, 301]}),
    dict(config={**FULL, "double_out": False}), dict(config={**FULL, "double_out": [True, False]}),
    dict(config={**FULL, "double_in": True}), dict(config={**FULL, "players": ["ann", "bob", "cat"]}),
    dict(run_id="online-abc"), dict(mode="x01"), dict(finish=False), dict(tracked=0)])
def test_only_two_players_at_501_double_out_here_are_measured(store, kw):
    for n in range(5):
        match(store, n, [8])
    match(store, 9, [40, 40, 40], **kw)
    assert board_pace(store)["sample_legs"] == 5


def test_a_leg_of_seconds_or_an_hour_is_no_leg(store):
    for n, m in enumerate((8, 8, 8, 8, 8, 0.5, 50)):
        match(store, n, [m])
    assert board_pace(store)["sample_legs"] == 5


def test_an_old_match_without_its_rules_was_501_double_out(store):
    for n in range(5):
        match(store, n, [8], config={"players": ["ann", "bob"], "legs": 1})
    assert board_pace(store)["sample_legs"] == 5


def test_only_the_newest_matches_count(store):
    for n in range(45):
        match(store, n, [20 if n < 5 else 8])
    assert board_pace(store)["sample_legs"] == 40


def test_removed_darts_do_not_count(store):
    for n in range(5):
        match(store, n, [8])
    store._db.execute("UPDATE throws SET voided=1 WHERE run_id='r-004'")
    assert board_pace(store)["sample_legs"] == 4
