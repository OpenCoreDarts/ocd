"""After "Free this name", a name's old games stay with the OLD ID.
stats.db keeps every row as written, under the name; the one resolver files
each row by who played it: the npub the board recorded at play time (a games row's `player_npubs`, a
dart's `thrower_npub`), and for a row without one, by when it was played — before the name was freed
it was the previous holder's. The previous holder's rows read as "<name> (previous ID)"; the new holder
of the name starts fresh. A name freed twice has "(previous ID 1)" (the oldest) and "(previous ID 2)".
At no extra SQL."""
from trainer.stats.recap import aliased, build_recap
from trainer.stats.store import StatsStore

OLD, NEWER, NOW = "npub1old", "npub1newer", "npub1now"
FREED_AT = 5000.0


def _game(s, run, player, ts, npub=None, metric=40.0, thrower_npub=None):
    cfg = {"player_npubs": {player.lower(): npub}} if npub else {}
    s.new_game(run, "count_up", cfg, player, "rig", ts)
    ctx = {"thrower_npub": thrower_npub} if thrower_npub else {}
    for k in range(3):
        s.add_throw(run, 1, k + 1, ts + k, "S20", 20, "single", 0.0, 100.0, None, "manual", False, False, ctx)
    s.finish_game(run_id=run, ended_ts=ts + 5, metric=metric, metric_kind="higher_better", summary={})


def _prev(*recs):
    return {"alex": [{"npub": n, "until": u, "label": lab} for n, u, lab in recs]}


ONE = _prev((OLD, FREED_AT, "Alex (previous ID)"))


def _board(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "plain-1", "Alex", 1000.0)                                  # before Alex had an ID
    _game(s, "old-1", "Alex", 2000.0, npub=OLD, thrower_npub=OLD)
    _game(s, "new-1", "Alex", 9000.0, npub=NOW, thrower_npub=NOW, metric=70.0)
    return s


def test_the_old_ids_games_read_under_its_previous_name_and_the_new_holder_starts_fresh(tmp_path):
    s = _board(tmp_path)
    view = aliased(s, {}, previous=ONE)
    assert [g["player"] for g in view.games()] == ["Alex (previous ID)", "Alex (previous ID)", "Alex"]
    assert [g["player"] for g in s.games()] == ["Alex", "Alex", "Alex"]   # stats.db as written
    new = build_recap(s, "new-1", previous=ONE)["by_player"]["alex"]
    assert new["career"]["n_games"] == 0 and new["strong"] is None       # a fresh start
    old = build_recap(s, "old-1", previous=ONE)
    assert list(old["by_player"]) == ["alex (previous id)"]
    assert old["players"][0]["display"] == "Alex (previous ID)"
    assert old["by_player"]["alex (previous id)"]["career"]["n_games"] == 1   # the plain game is theirs


def test_a_darts_thrower_follows_its_npub_and_its_time(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("m1", "count_up", {}, "Bea", "rig", 2000.0)
    s.add_throw("m1", 1, 1, 2000.0, "S20", 20, "single", 0.0, 100.0, None, "manual", False, False,
                {"thrower": "Alex", "thrower_npub": OLD})
    s.add_throw("m1", 1, 2, 2001.0, "S20", 20, "single", 0.0, 100.0, None, "manual", False, False,
                {"thrower": "Alex"})                                       # no npub, before the free
    s.add_throw("m1", 1, 3, 9000.0, "S20", 20, "single", 0.0, 100.0, None, "manual", False, False,
                {"thrower": "Alex", "thrower_npub": NOW})
    view = aliased(s, {}, previous=ONE)
    assert [t["context"]["thrower"] for t in view.throws("m1")] == [
        "Alex (previous ID)", "Alex (previous ID)", "Alex"]
    assert [t[3] for t in view.proposal_index()] == []                     # manual darts: no proposals


def test_a_name_freed_twice_has_two_previous_ids_in_order(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "a", "Alex", 1000.0, npub=OLD)
    _game(s, "b", "Alex", 6000.0)                                         # between the two frees, no npub
    _game(s, "c", "Alex", 7000.0, npub=NEWER)
    _game(s, "d", "Alex", 9000.0, npub=NOW)
    prev = _prev((OLD, FREED_AT, "Alex (previous ID 1)"), (NEWER, 8000.0, "Alex (previous ID 2)"))
    view = aliased(s, {}, previous=prev)
    assert [g["player"] for g in view.games()] == [
        "Alex (previous ID 1)", "Alex (previous ID 2)", "Alex (previous ID 2)", "Alex"]


def test_a_row_after_the_free_without_an_npub_is_the_new_holders(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "late", "Alex", 9000.0)
    assert [g["player"] for g in aliased(s, {}, previous=ONE).games()] == ["Alex"]


def test_an_npub_of_the_same_person_before_their_own_id_goes_with_the_previous_id(tmp_path):
    """The board made Alex an ID (X); Alex moved in with their own (Y): X was retired as the same
    person, not freed. Then Alex's phone was lost and the name freed from Y. X's games are that same
    person's, before the free: the previous ID's, never the new holder's."""
    s = StatsStore(str(tmp_path))
    _game(s, "x-era", "Alex", 1000.0, npub="npub1boardmade", thrower_npub="npub1boardmade")
    _game(s, "y-era", "Alex", 2000.0, npub=OLD, thrower_npub=OLD)
    _game(s, "new", "Alex", 9000.0, npub=NOW, thrower_npub=NOW)
    view = aliased(s, {}, previous=ONE)
    assert [g["player"] for g in view.games()] == ["Alex (previous ID)", "Alex (previous ID)", "Alex"]
    assert {t["context"].get("thrower") for t in view.throws("x-era")} == {None}   # its game carries it


def test_a_renamed_name_still_reads_as_its_current_one_beside_a_previous_id(tmp_path):
    s = _board(tmp_path)
    _game(s, "al-1", "Al", 9500.0, npub=NOW)
    view = aliased(s, {"al": "alex"}, previous=ONE)
    assert [g["player"] for g in view.games()] == ["Alex (previous ID)", "Alex (previous ID)", "Alex", "alex"]


def test_no_previous_ids_is_the_store_itself(tmp_path):
    s = _board(tmp_path)
    assert aliased(s, {}, previous={}) is s and aliased(s, None) is s


def test_previous_ids_cost_no_extra_statement(tmp_path):
    s = _board(tmp_path)
    conn = s._db
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    build_recap(s, "new-1")
    plain = len(seen)
    seen.clear()
    build_recap(s, "new-1", previous=ONE)
    conn.set_trace_callback(None)
    assert len(seen) <= plain


def test_the_bindings_name_each_previous_id(tmp_path):
    from trainer.bindings import Bindings
    b = Bindings(str(tmp_path))
    b.bind("Alex", OLD, "board", ts=100.0)
    b.retire("Alex", "freed", ts=FREED_AT)
    b.bind("Alex", NEWER, "board", ts=FREED_AT)
    b.retire("Alex", "freed", ts=8000.0)
    b.bind("Alex", NOW, "board", ts=8000.0)
    b.bind("Ned", "npub1homer", "board", ts=100.0)
    b.retire("Ned", "same_person", ts=200.0)                              # the same person: no split
    assert b.previous_ids() == {"alex": [
        {"npub": OLD, "until": FREED_AT, "label": "Alex (previous ID 1)"},
        {"npub": NEWER, "until": 8000.0, "label": "Alex (previous ID 2)"}]}
    (tmp_path / "one").mkdir()
    b2 = Bindings(str(tmp_path / "one"))
    b2.bind("Alex", OLD, "board", ts=100.0)
    b2.retire("Alex", "freed", ts=FREED_AT)
    assert b2.previous_ids()["alex"][0]["label"] == "Alex (previous ID)"
