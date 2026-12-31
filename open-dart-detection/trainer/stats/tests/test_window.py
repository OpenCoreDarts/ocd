"""Unit selection: legs for X01, games elsewhere, newest-first windows."""
from trainer.stats import window as w
from trainer.stats.store import StatsStore


def _store(tmp_path):
    return StatsStore(str(tmp_path))


def _throw(s, run, ts, ctx=None, rnd=1, dart=1, score="T20"):
    s.add_throw(run_id=run, round_idx=rnd, dart_in_visit=dart, captured_ts=ts,
                score=score, sector=20, ring="triple", x_mm=0.0, y_mm=103.0,
                proposed_mm=None, source="model", corrected=False, late_add=False,
                context=ctx or {})


def test_variant_of_derives_the_x01_variant_from_start_and_out():
    assert w.variant_of("x01", {"start": 501, "double_out": True}) == "501_do"
    assert w.variant_of("x01", {"start": 301, "double_out": False}) == "301_so"
    assert w.variant_of("x01", {}) == "501_do"                  # defaults
    assert w.variant_of("cricket", {"variant": "noscore"}) == "noscore"
    assert w.variant_of("count_up", {}) is None


def test_unit_kind_is_legs_for_x01_and_games_otherwise():
    assert w.unit_kind("x01") == "legs"
    assert w.unit_kind("match501") == "legs"
    assert w.unit_kind("cricket") == "games"


def test_a_finished_solo_x01_game_is_one_complete_leg(tmp_path):
    s = _store(tmp_path)
    s.new_game("r1", "x01", {"start": 501, "double_out": True}, "ann", "rig", 1.0)
    _throw(s, "r1", 2.0)
    s.finish_game("r1", 3.0, 15.0, "lower_better", {})
    units = w.collect(s, "ann")
    assert len(units) == 1
    assert units[0].mode == "x01" and units[0].variant == "501_do"
    assert units[0].complete is True
    assert units[0].ended_ts == 2.0          # last DART, not the finish stamp


def test_a_games_kind_unit_carries_the_game_row_metric(tmp_path):
    s = _store(tmp_path)
    s.new_game("c1", "count_up", {}, "ann", "rig", 1.0)
    _throw(s, "c1", 2.0)
    s.finish_game("c1", 3.0, 301.0, "higher_better", {})
    units = w.collect(s, "ann")
    assert units[0].metric == 301.0


def test_a_leg_has_no_metric_of_its_own(tmp_path):
    s = _store(tmp_path)
    s.new_game("r1", "x01", {"start": 501, "double_out": True}, "ann", "rig", 1.0)
    _throw(s, "r1", 2.0)
    s.finish_game("r1", 3.0, 15.0, "lower_better", {})
    assert w.collect(s, "ann")[0].metric is None


def test_an_unfinished_game_is_an_incomplete_unit(tmp_path):
    s = _store(tmp_path)
    s.new_game("r1", "x01", {"start": 501}, "ann", "rig", 1.0)
    _throw(s, "r1", 2.0)
    units = w.collect(s, "ann")
    assert len(units) == 1 and units[0].complete is False


def test_a_match_splits_into_one_unit_per_stamped_leg(tmp_path):
    s = _store(tmp_path)
    s.new_game("m1", "match501", {"start": 501, "double_out": True}, "ann", "rig", 1.0)
    _throw(s, "m1", 2.0, ctx={"leg": 1, "thrower": "ann"})
    _throw(s, "m1", 3.0, ctx={"leg": 1, "thrower": "ann", "leg_won": True})
    _throw(s, "m1", 4.0, ctx={"leg": 2, "thrower": "ann"})
    s.finish_game("m1", 5.0, 2.0, "higher_better", {})
    units = w.collect(s, "ann")
    assert len(units) == 2
    assert [u.ended_ts for u in units] == [3.0, 4.0]
    assert all(u.complete for u in units)


def test_a_leg_is_complete_when_a_later_leg_exists_even_without_a_winning_dart(tmp_path):
    # the LOSER's stream has no checkout dart in leg 1, but leg 1 is over.
    s = _store(tmp_path)
    s.new_game("m1", "match501", {"start": 501}, "bob", "rig", 1.0)
    _throw(s, "m1", 2.0, ctx={"leg": 1, "thrower": "bob"})
    _throw(s, "m1", 3.0, ctx={"leg": 2, "thrower": "bob"})
    units = w.collect(s, "bob")
    assert [u.complete for u in units] == [True, False]   # leg 2 still running


def test_throws_are_credited_to_context_thrower_not_only_games_player(tmp_path):
    s = _store(tmp_path)
    s.new_game("m1", "match501", {"start": 501}, "ann", "rig", 1.0)
    _throw(s, "m1", 2.0, ctx={"leg": 1, "thrower": "bob", "leg_won": True})
    s.finish_game("m1", 3.0, 1.0, "higher_better", {})
    assert len(w.collect(s, "bob")) == 1
    assert w.collect(s, "ann") == []


def test_select_windows_newest_first_and_previous_is_the_block_before(tmp_path):
    s = _store(tmp_path)
    for i in range(1, 8):                    # 7 finished solo legs
        run = "r%d" % i
        s.new_game(run, "x01", {"start": 501, "double_out": True}, "ann", "rig", float(i))
        _throw(s, run, float(i) + 0.5)
        s.finish_game(run, float(i) + 0.9, 15.0, "lower_better", {})
    units = w.collect(s, "ann")
    sl = w.select(units, "x01:501_do", 3)
    assert sl.unit == "legs" and sl.n == 3
    assert [u.key for u in sl.current] == ["r5", "r6", "r7"]
    assert [u.key for u in sl.previous] == ["r2", "r3", "r4"]
    assert len(sl.career) == 7
    assert sl.trend_ok is True


def test_short_previous_is_reported_not_hidden(tmp_path):
    s = _store(tmp_path)
    for i in range(1, 5):                    # only 4 legs, window of 3
        run = "r%d" % i
        s.new_game(run, "x01", {"start": 501, "double_out": True}, "ann", "rig", float(i))
        _throw(s, run, float(i) + 0.5)
        s.finish_game(run, float(i) + 0.9, 15.0, "lower_better", {})
    sl = w.select(w.collect(s, "ann"), "x01:501_do", 3)
    assert len(sl.current) == 3 and len(sl.previous) == 1
    assert sl.trend_ok is False              # previous is below TREND_FLOOR


def test_incomplete_units_are_excluded_and_counted(tmp_path):
    s = _store(tmp_path)
    s.new_game("r1", "x01", {"start": 501, "double_out": True}, "ann", "rig", 1.0)
    _throw(s, "r1", 2.0)
    s.finish_game("r1", 3.0, 15.0, "lower_better", {})
    s.new_game("r2", "x01", {"start": 501, "double_out": True}, "ann", "rig", 4.0)
    _throw(s, "r2", 5.0)                     # never finished
    sl = w.select(w.collect(s, "ann"), "x01:501_do", 10)
    assert [u.key for u in sl.current] == ["r1"]
    assert sl.excluded_incomplete == 1


def test_the_pooled_x01_key_matches_every_variant_and_match501(tmp_path):
    s = _store(tmp_path)
    s.new_game("r1", "x01", {"start": 501, "double_out": True}, "ann", "rig", 1.0)
    _throw(s, "r1", 2.0)
    s.finish_game("r1", 3.0, 15.0, "lower_better", {})
    s.new_game("r2", "x01", {"start": 301, "double_out": False}, "ann", "rig", 4.0)
    _throw(s, "r2", 5.0)
    s.finish_game("r2", 6.0, 15.0, "lower_better", {})
    s.new_game("m1", "match501", {"start": 501, "double_out": True}, "ann", "rig", 7.0)
    _throw(s, "m1", 8.0, ctx={"leg": 1, "thrower": "ann", "leg_won": True})
    s.finish_game("m1", 9.0, 1.0, "higher_better", {})
    units = w.collect(s, "ann")
    assert len(w.select(units, "x01:*", 10).current) == 3
    assert len(w.select(units, "x01:501_do", 10).current) == 1
    assert len(w.select(units, "match501:501_do", 10).current) == 1


def test_available_lists_only_keys_with_complete_units(tmp_path):
    s = _store(tmp_path)
    s.new_game("r1", "x01", {"start": 501, "double_out": True}, "ann", "rig", 1.0)
    _throw(s, "r1", 2.0)
    s.finish_game("r1", 3.0, 15.0, "lower_better", {})
    keys = [e["key"] for e in w.available(w.collect(s, "ann"))]
    assert "x01:*" in keys and "x01:501_do" in keys
    assert all("cricket" not in k for k in keys)


# --- by time range (stats time ranges) ---

def _u(key, ts, complete=True):
    return w.Unit(key=key, mode="around_the_clock", variant=None, throws=[], ended_ts=ts,
                  complete=complete, metric=1.0)


def test_a_period_takes_the_games_since_its_start_against_the_period_before():
    units = [_u("old", 50.0), _u("p1", 100.0), _u("p2", 150.0), _u("p3", 199.0),
             _u("c1", 200.0), _u("c2", 250.0), _u("c3", 300.0), _u("open", 310.0, complete=False)]
    sl = w.select(units, "around_the_clock", 10, since=200.0, prev_since=100.0)
    assert [u.key for u in sl.current] == ["c1", "c2", "c3"]
    assert [u.key for u in sl.previous] == ["p1", "p2", "p3"]
    assert [u.key for u in sl.career] == ["old", "p1", "p2", "p3", "c1", "c2", "c3"]
    assert sl.period is True and sl.trend_ok is True and sl.excluded_incomplete == 1


def test_a_thin_period_shows_no_trend_and_the_count_window_is_unchanged():
    units = [_u("p1", 100.0), _u("c1", 200.0), _u("c2", 250.0), _u("c3", 300.0)]
    assert w.select(units, "around_the_clock", 10, since=200.0, prev_since=100.0).trend_ok is False
    by_count = w.select(units, "around_the_clock", 2)
    assert [u.key for u in by_count.current] == ["c2", "c3"] and by_count.period is False


def test_own_checkout_routes_and_until_n_are_their_own_variant():
    from trainer.stats.window import variant_of
    from trainer.stats.player import label_for
    from trainer.stats.window import mode_key
    assert variant_of("checkout_routes", {}) is None
    assert variant_of("checkout_routes", {"routes": [[20, 10, 5], [16, 8, 4], [16, 12, 6]],
                                          "rounds": 3}) is None
    assert variant_of("checkout_routes", {"routes": "D20,D10,D5; D16,D8,D4; D16,D12,D6"}) is None
    # the coach's Practise D16 (diagnosis.weakest_double's drill)
    assert variant_of("checkout_routes", {"routes": "D16,D16,D16", "rounds": 10}) == "custom"
    assert variant_of("checkout_routes", {"rounds": 5}) == "custom"
    assert variant_of("checkout_routes", {"routes": "garbage!"}) == "custom"
    assert variant_of("treble20_until", {}) is None
    assert variant_of("treble20_until", {"hits": 3}) is None
    assert variant_of("treble20_until", {"hits": 5}) == "5"
    assert label_for(mode_key("treble20_until", "5")) == "Treble 20 · until 5"
    assert label_for(mode_key("checkout_routes", "custom")) == "Checkout Routes · custom"
    assert variant_of("around_the_clock", {"variant": "doubles"}) == "doubles"
    # Treble 20 / until / Group Builder split by target and dart/round count
    assert variant_of("treble20", {}) is None
    assert variant_of("treble20", {"target": 20, "darts": 30}) is None
    assert variant_of("treble20", {"target": 14}) == "t14"
    assert variant_of("treble20", {"darts": 60}) == "60d"
    assert variant_of("treble20", {"target": 14, "darts": 60}) == "t14_60d"
    assert label_for(mode_key("treble20", "t14")) == "Treble 14"
    assert label_for(mode_key("treble20", "60d")) == "Treble 20 · 60 darts"
    assert label_for(mode_key("treble20", "t14_60d")) == "Treble 14 · 60 darts"
    assert variant_of("treble20_until", {"target": 19, "hits": 5}) == "t19_5"
    assert label_for(mode_key("treble20_until", "t19_5")) == "Treble 19 · until 5"
    assert variant_of("group_builder", {}) is None
    assert variant_of("group_builder", {"target": 19}) == "19"
    assert variant_of("group_builder", {"rounds": 10}) == "10r"
    assert variant_of("group_builder", {"target": 19, "rounds": 10}) == "19_10r"
    assert label_for(mode_key("group_builder", "19")) == "Group Builder · 19"
    assert label_for(mode_key("group_builder", "10r")) == "Group Builder · 10 rounds"
    assert label_for(mode_key("group_builder", "19_10r")) == "Group Builder · 19 · 10 rounds"


def test_x01_labels_name_the_way_in_as_well():
    from trainer.stats.player import label_for
    assert label_for("x01:501_do") == "501 · double-out"
    assert label_for("x01:301_so") == "301 · straight-out"
    assert label_for("x01:301_do_di") == "301 · double-in, double-out"
    assert label_for("match501:501_so_di") == "501 H2H · double-in, straight-out"
