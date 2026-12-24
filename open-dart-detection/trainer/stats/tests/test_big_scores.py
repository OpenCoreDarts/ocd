"""180s and 140+ per player, from the board's own darts (180s leaderboards).

One counting rule, also used by the room's Standings on ocdarts.com: a visit is one player's
darts in one round; 180 = exactly 180; 140+ = 140 or more (a 180 counts); a busted visit, a
voided dart and a visit of more than three darts count as nothing."""
from trainer.stats.big_scores import big_scores
from trainer.stats.store import StatsStore

RING = {"T": "triple", "D": "double", "S": "single"}


def _store(tmp_path):
    return StatsStore(str(tmp_path))


def _visit(store, run, rnd, scores, thrower=None, ts=100.0, bust=False, voided=()):
    for i, sc in enumerate(scores):
        ctx = {"thrower": thrower} if thrower else {}
        if bust and i == len(scores) - 1:
            ctx["bust"] = True
        tid = store.add_throw(run, rnd, i + 1, ts + i, sc, int(sc[1:]), RING[sc[0]], 0.0, 0.0,
                              None, "model", False, False, ctx)
        if i in voided:
            with store._lock, store._conn:
                store._conn.execute("UPDATE throws SET voided=1 WHERE id=?", (tid,))


def _rows(store, **kw):
    return {r["player"]: (r["n180"], r["n140"]) for r in big_scores(store, **kw)}


T180 = ("T20", "T20", "T20")
T140 = ("T20", "T20", "S20")


def test_the_counting_rule(tmp_path):
    s = _store(tmp_path)
    s.new_game("g1", "x01", {"start": 501}, "ann", "rig", 1.0)
    _visit(s, "g1", 1, T180)                               # 180: counts in both
    _visit(s, "g1", 2, T140)                               # 140: 140+ only
    _visit(s, "g1", 3, ("T20", "T20", "S19"))              # 139: neither
    _visit(s, "g1", 4, T180, bust=True)                    # a bust that sums to 180: nothing
    _visit(s, "g1", 5, T180, voided=(2,))                  # one dart voided: 120, nothing
    _visit(s, "g1", 6, ("T20", "T20", "T20", "S1"))        # four darts (a missed pull): nothing
    _visit(s, "g1", 7, ("T20", "T20", "D20"))              # 160
    assert _rows(s) == {"ann": (1, 3)}


def test_each_visit_belongs_to_its_thrower_not_to_the_game(tmp_path):
    """An offline two-player match stores both players' darts under ONE run."""
    s = _store(tmp_path)
    s.new_game("m1", "match501", {}, "ann", "rig", 1.0)
    _visit(s, "m1", 1, T180, thrower="ann")
    _visit(s, "m1", 1, T140, thrower="bob", ts=110.0)      # the same round number, the other player
    _visit(s, "m1", 2, T180, thrower="bob", ts=120.0)
    assert _rows(s) == {"ann": (1, 1), "bob": (1, 2)}


def test_only_x01_games_and_named_players(tmp_path):
    s = _store(tmp_path)
    s.new_game("c1", "count_up", {}, "ann", "rig", 1.0)
    _visit(s, "c1", 1, T180)                               # not an x01 game
    s.new_game("x1", "x01", {}, "anon", "rig", 1.0)
    _visit(s, "x1", 1, T180)                               # the unnamed default player
    s.new_game("x2", "x01_301", {}, "Ann", "rig", 1.0)
    _visit(s, "x2", 1, T180)                               # any start score; names are normalised
    assert _rows(s) == {"ann": (1, 1)}


def test_an_abandoned_game_and_an_online_match_count(tmp_path):
    s = _store(tmp_path)
    s.new_game("x1", "x01", {}, "ann", "rig", 1.0)
    _visit(s, "x1", 1, T180)
    s.abandon_runs(["x1"], 50.0)
    s.new_game("online-abc", "match501", {}, "ann", "rig", 1.0)
    _visit(s, "online-abc", 1, T180, thrower="ann")
    assert _rows(s) == {"ann": (2, 2)}


def test_the_time_window_and_the_order(tmp_path):
    s = _store(tmp_path)
    s.new_game("x1", "x01", {}, "ann", "rig", 1.0)
    _visit(s, "x1", 1, T180, ts=100.0)
    _visit(s, "x1", 2, T180, ts=900.0)
    s.new_game("x2", "x01", {}, "bob", "rig", 1.0)
    _visit(s, "x2", 1, T140, ts=950.0)
    _visit(s, "x2", 2, T140, ts=960.0)
    s.new_game("x3", "x01", {}, "cam", "rig", 1.0)
    _visit(s, "x3", 1, T180, ts=970.0)
    rows = big_scores(s)
    assert [r["player"] for r in rows] == ["ann", "cam", "bob"]       # 180s, then 140+, then newest
    assert rows[0]["last_ts"] == 902.0
    assert _rows(s, since_ts=500.0) == {"ann": (1, 1), "bob": (0, 2), "cam": (1, 1)}
    assert [r["player"] for r in big_scores(s, since_ts=500.0)] == ["cam", "ann", "bob"]


def test_a_player_with_neither_is_not_listed(tmp_path):
    s = _store(tmp_path)
    s.new_game("x1", "x01", {}, "ann", "rig", 1.0)
    _visit(s, "x1", 1, ("S1", "S1", "S1"))
    assert big_scores(s) == []


def test_the_board_and_the_room_count_the_same_darts_the_same_way():
    """The room's Standings counts with the match report (`n180`, `n140`); the board counts
    with `visit_marks`. Two pieces of code, one rule: the same darts give the same numbers."""
    import random

    from trainer.stats.big_scores import visit_marks
    from trainer.stats.recap import match_report

    rng = random.Random(1124)
    pool = ["T20", "T20", "T20", "T19", "S20", "D20", "S1", "T18"]
    for _ in range(200):
        streams = {"ann": [], "bob": []}
        for rnd in range(1, 9):
            who = "ann" if rnd % 2 else "bob"
            bust = rng.random() < 0.15
            for i in range(3):
                ctx = {"thrower": who, "leg": 1}
                if bust and i == 2:
                    ctx["bust"] = True
                streams[who].append({"score": rng.choice(pool), "round_idx": rnd,
                                     "dart_in_visit": i + 1, "captured_ts": float(rnd * 10 + i),
                                     "voided": 0, "context": ctx})
        report = match_report(["ann", "bob"], streams, {"players": ["ann", "bob"], "legs": [0, 0]})
        marks = visit_marks(streams["ann"] + streams["bob"], owner="ann")
        for p in report["players"]:
            totals = [t for who, t, _ts in marks if who == p["name"]]
            assert (sum(1 for t in totals if t == 180), sum(1 for t in totals if t >= 140)) == \
                (p["n180"], p["n140"]), (p["name"], sorted(totals))


def test_a_restart_that_reuses_round_numbers_does_not_merge_visits(tmp_path):
    """a game resumed after a trainer restart counts rounds from 0 again
    under the same run id. Two real 180s under one round number were six darts and counted
    nothing; a one-dart and a two-dart visit of T20s merged into a phantom 180."""
    s = _store(tmp_path)
    s.new_game("x1", "x01", {}, "ann", "rig", 1.0)
    _visit(s, "x1", 1, T180, ts=100.0)
    _visit(s, "x1", 1, T180, ts=200.0)                    # after the restart: round 1 again
    _visit(s, "x1", 2, ("T20",), ts=300.0)                # a visit cut short by a takeout
    _visit(s, "x1", 2, ("T20", "T20"), ts=400.0)          # ...and round 2 again after a restart
    assert _rows(s) == {"ann": (2, 2)}
