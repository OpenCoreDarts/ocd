"""The one diagnosis line under an X01 result.

Fixtures are synthetic. A dart at a double carries the context the game stamps
(`X01.throw_context`): `at_double`, `double_target` ("D16"), `remaining_before`, `darts_left`."""
import random

from calibration.board_model import score_at
from trainer.games.intent import intent_rule
from trainer.games.x01 import X01
from trainer.stats import diagnosis as D
from trainer.stats import recap
from trainer.stats.scoring_aim import sector_angle, treble_centre
from trainer.stats.store import StatsStore

_RING = {"T": "triple", "D": "double", "S": "single"}


def _said(history, this_game) -> dict:
    """The diagnosis line. Tests that read fields require one."""
    d = D.diagnose(history, this_game)
    assert d is not None
    return d


def _dd(n, hit, darts_left=1):
    """One dart at double `n`: a hit takes the leg, a miss lands outside the board."""
    return {"score": "D%d" % n if hit else "MISS", "ring": "double" if hit else "miss",
            "sector": n if hit else None, "voided": False,
            "context": {"at_double": True, "double_target": "D%d" % n, "remaining_before": 2 * n,
                        "darts_left": darts_left, "won": bool(hit)}}


def _game(spec):
    """{16: (hits, darts), ...} as one game's darts, hits first."""
    out = []
    for n, (k, total) in spec.items():
        out += [_dd(n, i < k) for i in range(total)]
    return out


# --- (a) the weakest double -------------------------------------------------------------------

def test_a_clearly_weak_double_is_named_with_its_dart_count():
    history = [_game({16: (0, 6), 20: (5, 12), 8: (3, 8)}) for _ in range(4)]
    this = _game({16: (0, 3), 20: (1, 2)})
    d = _said(history, this)
    assert d["kind"] == "weak_double" and d["double"] == "D16"
    assert (d["hits"], d["darts"]) == (0, 27)
    assert (d["other_hits"], d["other_darts"]) == (33, 82)
    assert d["games"] == 5
    assert d["text"] == "D16: 0 of 27 darts over 5 games. Other doubles: 33 of 82."


def test_the_text_is_one_short_line_without_a_dash():
    d = _said([_game({16: (0, 30), 20: (20, 60)})], _game({16: (0, 1)}))
    assert "\n" not in d["text"] and len(d["text"]) <= 90
    assert "—" not in d["text"] and "–" not in d["text"]


def test_under_ten_darts_at_the_double_there_is_no_line():
    assert D.diagnose([_game({16: (0, 6), 20: (30, 60)})], _game({16: (0, 3)})) is None


def test_too_few_darts_at_the_other_doubles_is_no_comparison():
    assert D.diagnose([_game({16: (0, 30), 20: (9, 18)})], _game({16: (0, 1)})) is None


def test_the_operators_example_alone_is_not_enough():
    """2 of 14 against 12 of 40 is 14 % against 30 %: that gap comes up by chance one time in
    five, so nothing is said."""
    assert D.diagnose([_game({16: (2, 13), 20: (12, 40)})], _game({16: (0, 1)})) is None


def test_a_double_not_thrown_at_in_this_game_is_not_brought_up():
    history = [_game({16: (0, 30), 20: (20, 60)})]
    assert D.diagnose(history, _game({20: (1, 3)})) is None
    assert D.diagnose(history, []) is None


def test_the_most_attempted_weak_double_wins():
    history = [_game({16: (0, 40), 8: (0, 25), 20: (60, 120)})]
    this = _game({16: (0, 1), 8: (0, 1)})
    assert _said(history, this)["double"] == "D16"


def test_the_bull_is_left_out_of_both_sides():
    bull = {"score": "25", "ring": "25", "sector": None, "voided": False,
            "context": {"at_double": True, "double_target": "BULL", "remaining_before": 50,
                        "darts_left": 3, "won": False}}
    assert D.double_darts([bull, _dd(16, True)]) == [("D16", True)]


def test_a_voided_dart_and_a_match_leg_are_read_right():
    v = _dd(16, False)
    v["voided"] = True
    leg = _dd(8, False)
    leg["context"].pop("won")
    leg["context"]["leg_won"] = True
    assert D.double_darts([v, leg]) == [("D8", True)]


def test_the_games_own_stamp_is_what_is_read():
    """`X01.throw_context()` writes "D16", not the number (the shape older fixtures used)."""
    g = X01(start=32)
    ctx = g.throw_context()
    assert ctx["double_target"] == "D16"
    t = {"score": "S16", "ring": "single", "sector": 16, "voided": False, "context": ctx}
    assert D.double_darts([t]) == [("D16", False)]
    old = {"score": "S16", "voided": False, "context": {"at_double": True, "double_target": 16}}
    assert D.double_darts([old]) == [("D16", False)]


def test_only_the_newest_darts_are_read():
    """An old weakness that the newest DOUBLE_WINDOW darts no longer show is not claimed."""
    old = [_game({16: (0, 40)})]
    recent = [_game({16: (3, 10), 20: (3, 10)}) for _ in range(D.DOUBLE_WINDOW // 20)]
    assert D.diagnose(recent + old, _game({16: (0, 1)})) is None


def test_a_player_with_the_same_rate_on_every_double_almost_never_gets_a_line():
    """The noise check: 2,000 seeded histories, one true rate on every double, attempts spread as
    in play (D20 and D16 most). A line here would be a wrong claim."""
    weights = {20: 25, 16: 20, 10: 12, 8: 12, 18: 6, 12: 6, 4: 8, 2: 5, 1: 3, 6: 3}
    doubles, w = list(weights), list(weights.values())
    said = 0
    runs = 0
    for rate in (0.08, 0.15, 0.25, 0.4):
        for seed in range(500):
            rnd = random.Random(seed * 7 + int(rate * 1000))
            games = [[_dd(n, rnd.random() < rate) for n in rnd.choices(doubles, w, k=6)]
                     for _ in range(60)]
            runs += 1
            if D.diagnose(games[1:], games[0]) is not None:
                said += 1
    assert said <= runs * 0.005, "%d of %d equal-rate histories got a line" % (said, runs)


def test_a_real_weakness_is_found_most_of_the_time():
    """Power: 3 % on D16 against 30 % elsewhere, 60 games of 6 darts at a double."""
    found = 0
    for seed in range(200):
        rnd = random.Random(seed)
        games = []
        for _ in range(60):
            g = []
            for _ in range(6):
                n = rnd.choice((16, 16, 20, 20, 8, 10))
                g.append(_dd(n, rnd.random() < (0.03 if n == 16 else 0.30)))
            games.append(g)
        this = games[0] + [_dd(16, False)]
        d = D.diagnose(games[1:], this)
        if d and d["double"] == "D16":
            found += 1
    assert found >= 180, found


# --- (b) a route played against the board's ---------------------------------------------------

def _route_dart(left, x, y, darts_left=3):
    label = score_at(x, y)
    if label == "MISS":
        ring, sector = "miss", None
    elif label in ("BULL", "25"):
        ring, sector = ("bull" if label == "BULL" else "25"), None
    else:
        ring, sector = _RING[label[0]], int(label[1:])
    return {"score": label, "ring": ring, "sector": sector, "x_mm": x, "y_mm": y, "voided": False,
            "proposed_x_mm": x, "proposed_y_mm": y,                 # a reading the player let stand
            "context": {"remaining_before": left, "darts_left": darts_left,
                        "intent_rule": intent_rule(left, darts_left)}}


def _at_treble(n, rnd=None, sigma=0.0):
    x, y = treble_centre(n)
    if rnd is not None:
        x, y = x + rnd.gauss(0, sigma), y + rnd.gauss(0, sigma)
    return x, y


def _intent(remaining, darts_left) -> dict:
    rec = intent_rule(remaining, darts_left)
    assert rec is not None
    return rec


def test_the_board_says_t19_on_119():
    assert _intent(119, 3)["label"] == "T19"          # the fixture below rests on this


def test_a_repeated_other_route_that_leaves_a_worse_finish_is_named():
    """119: the board starts on T19 (a single 19 leaves 100). Starting on T20, a single 20
    leaves 99, which two darts cannot finish."""
    history = [[_route_dart(119, *_at_treble(20))] for _ in range(5)]
    history.append([_route_dart(119, *_at_treble(19))])
    d = _said(history, [_route_dart(119, *_at_treble(20))])
    assert d["kind"] == "route" and (d["left"], d["played"], d["board"]) == (119, 20, "T19")
    assert (d["times"], d["of"]) == (6, 7)
    assert d["text"] == ("119: you went for the 20s, 6 of 7 times. A single 20 leaves no finish, "
                         "the board's 19 does.")
    assert "—" not in d["text"] and "\n" not in d["text"] and len(d["text"]) <= 95


def test_fewer_than_five_times_is_no_pattern():
    history = [[_route_dart(119, *_at_treble(20))] for _ in range(3)]
    assert D.diagnose(history, [_route_dart(119, *_at_treble(20))]) is None


def test_a_different_route_that_is_just_as_good_is_a_matter_of_taste():
    """80 with two darts: the board says T20 (D10), the player goes T16 (D16). After a treble
    both leave one double, after a single neither does: nothing to say."""
    assert _intent(80, 2)["label"] == "T20"
    history = [[_route_dart(80, *_at_treble(16), darts_left=2)] for _ in range(8)]
    assert D.diagnose(history, [_route_dart(80, *_at_treble(16), darts_left=2)]) is None


def test_a_single_that_happens_to_leave_the_bull_does_not_make_the_boards_route_better():
    """70: the board says T20 (D5), the textbook T10 leaves D20. Counting darts alone the board
    "wins" because a single 20 leaves the bull. That is no reason to correct anybody."""
    for dl in (2, 3):
        assert _intent(70, dl)["label"] == "T20"
        history = [[_route_dart(70, *_at_treble(10), darts_left=dl)] for _ in range(8)]
        assert D.diagnose(history, [_route_dart(70, *_at_treble(10), darts_left=dl)]) is None


def test_a_set_up_on_a_low_score_is_never_judged():
    """81 with three darts: the board says T19. A player on the 20s may be setting up with the
    big single. Under 101 nothing is said."""
    assert _intent(81, 3)["label"] == "T19"
    history = [[_route_dart(81, *_at_treble(20))] for _ in range(8)]
    assert D.diagnose(history, [_route_dart(81, *_at_treble(20))]) is None


def test_the_only_case_named_is_a_single_that_kills_the_finish():
    """Every (score, board treble, other number) the rule can speak about, checked against the
    board's own solver: the single of the board's number leaves two darts, the single of the
    played number leaves none."""
    from trainer.games.finish import checkout_route
    seen = 0
    for left in range(2, 171):
        for dl in (2, 3):
            ir = intent_rule(left, dl)
            if not ir or ir["source"] != "route" or ir["ring"] != "triple":
                continue
            for played in range(1, 21):
                if D.board_route_is_better(left, dl, ir["sector"], played):
                    seen += 1
                    assert dl == 3 and left > 100
                    assert checkout_route(left - ir["sector"], 2)
                    assert left - played < 2 or not checkout_route(left - played, 2)
                    assert checkout_route(left - 3 * played, 2)
    assert seen > 0


def test_a_player_who_mostly_follows_the_board_is_left_alone():
    history = [[_route_dart(119, *_at_treble(19))] for _ in range(10)]
    history += [[_route_dart(119, *_at_treble(20))] for _ in range(5)]
    assert D.diagnose(history, [_route_dart(119, *_at_treble(20))]) is None


def test_a_miss_next_to_the_boards_target_is_not_another_route():
    """A dart in the 7 or the 3 was thrown at the 19. It counts as on the board's route."""
    x, y = _at_treble(7)
    history = [[_route_dart(119, x, y)] for _ in range(8)]
    assert D.diagnose(history, [_route_dart(119, x, y)]) is None


def test_scatter_around_the_boards_target_never_reads_as_another_route():
    """200 seeded players who always aim at the board's first dart, with a beginner's spread
    (45 mm) and with none: no line for any of them."""
    for left, dl in ((119, 3), (126, 3), (107, 3), (121, 3)):
        rec = intent_rule(left, dl)
        assert rec is not None
        assert rec["ring"] == "triple"
        for seed in range(50):
            rnd = random.Random(seed)
            darts = [[_route_dart(left, *_at_treble(rec["sector"], rnd, 45.0), darts_left=dl)]
                     for _ in range(40)]
            assert D.diagnose(darts[1:], darts[0]) is None, (left, seed)


def test_sector_angle_fixture_is_the_boards():
    assert sector_angle(20) == 90.0


def test_the_weak_double_comes_before_the_route():
    history = [_game({16: (0, 30), 20: (20, 60)})]
    history += [[_route_dart(119, *_at_treble(20))] for _ in range(6)]
    this = _game({16: (0, 1)}) + [_route_dart(119, *_at_treble(20))]
    assert _said(history, this)["kind"] == "weak_double"


# --- the recap block --------------------------------------------------------------------------

def _store_game(s, run, player, darts, ts, mode="x01", finish=True, thrower=None):
    s.new_game(run, mode, {"start": 501, "double_out": True}, player, "rig", ts)
    for i, t in enumerate(darts, 1):
        ctx = dict(t["context"])
        if thrower:
            ctx["thrower"] = thrower[i % len(thrower)]
        s.add_throw(run_id=run, round_idx=1 + (i - 1) // 3, dart_in_visit=1 + (i - 1) % 3,
                    captured_ts=ts + i, score=t["score"], sector=t["sector"], ring=t["ring"],
                    x_mm=t.get("x_mm", 0.0), y_mm=t.get("y_mm", 170.0),
                    proposed_mm={"x": 0.0, "y": 170.0}, source="model",
                    corrected=False, late_add=False, context=ctx, model_version="m1")
    if finish:
        s.finish_game(run, ts + 500, float(len(darts)), "lower_better",
                      {"game": "x01", "darts": len(darts), "start": 501, "out": "double"})


def test_the_recap_block_carries_the_line_from_the_players_finished_games(tmp_path):
    s = StatsStore(str(tmp_path))
    for i in range(4):
        _store_game(s, "old-%d" % i, "ann", _game({16: (0, 6), 20: (5, 12)}), 1000.0 * (i + 1))
    _store_game(s, "now", "ann", _game({16: (0, 3), 20: (1, 2)}), 9000.0)
    blk = recap.build_recap(s, "now")["by_player"]["ann"]
    assert blk["diagnosis"]["text"] == "D16: 0 of 27 darts over 5 games. Other doubles: 21 of 50."
    # the hosted page's part keeps it
    part = recap.recap_part(recap.build_recap(s, "now"), "stats", None)
    assert part["by_player"]["ann"]["diagnosis"]["double"] == "D16"


def test_a_game_that_was_not_finished_is_not_counted(tmp_path):
    """An abandoned game (a forfeit, a restart) gives no evidence."""
    s = StatsStore(str(tmp_path))
    for i in range(4):
        _store_game(s, "old-%d" % i, "ann", _game({16: (0, 6), 20: (5, 12)}), 1000.0 * (i + 1),
                    finish=False)
    _store_game(s, "now", "ann", _game({16: (0, 3), 20: (1, 2)}), 9000.0)
    assert recap.build_recap(s, "now")["by_player"]["ann"]["diagnosis"] is None


def test_an_unfinished_game_shows_no_line(tmp_path):
    s = StatsStore(str(tmp_path))
    for i in range(4):
        _store_game(s, "old-%d" % i, "ann", _game({16: (0, 6), 20: (5, 12)}), 1000.0 * (i + 1))
    _store_game(s, "now", "ann", _game({16: (0, 3), 20: (1, 2)}), 9000.0, finish=False)
    s.abandon_runs(["now"], 9999.0)
    assert recap.build_recap(s, "now")["by_player"]["ann"]["diagnosis"] is None


def test_another_players_darts_and_another_game_mode_are_not_counted(tmp_path):
    s = StatsStore(str(tmp_path))
    for i in range(4):
        _store_game(s, "bob-%d" % i, "bob", _game({16: (0, 6), 20: (5, 12)}), 1000.0 * (i + 1))
        _store_game(s, "co-%d" % i, "ann", _game({16: (0, 6), 20: (5, 12)}), 1500.0 * (i + 1),
                    mode="checkout")
    _store_game(s, "now", "ann", _game({16: (0, 3), 20: (1, 2)}), 9000.0)
    assert recap.build_recap(s, "now")["by_player"]["ann"]["diagnosis"] is None


def test_a_shared_match_run_gives_each_player_only_their_own_darts(tmp_path):
    s = StatsStore(str(tmp_path))
    # ann and bob alternate in one match501 run: ann's darts are the even ones
    for i in range(5):
        darts = []
        for a, b in zip(_game({16: (0, 6), 20: (5, 12)}), _game({16: (6, 6), 20: (12, 12)})):
            darts += [b, a]
        _store_game(s, "m-%d" % i, "ann", darts, 1000.0 * (i + 1), mode="match501",
                    thrower=["ann", "bob"])
    blk = recap.build_recap(s, "m-4")["by_player"]
    assert blk["ann"]["diagnosis"]["double"] == "D16"
    assert (blk["ann"]["diagnosis"]["hits"], blk["ann"]["diagnosis"]["darts"]) == (0, 30)
    assert blk["bob"]["diagnosis"] is None


def test_the_unnamed_player_has_no_history(tmp_path):
    """"player" is whoever stood at the board: its games are not one person's record."""
    s = StatsStore(str(tmp_path))
    for i in range(4):
        _store_game(s, "old-%d" % i, "", _game({16: (0, 6), 20: (5, 12)}), 1000.0 * (i + 1))
    _store_game(s, "now", "", _game({16: (0, 3), 20: (1, 2)}), 9000.0)
    assert recap.build_recap(s, "now")["by_player"]["player"]["diagnosis"] is None


def test_other_modes_carry_no_diagnosis_key_value(tmp_path):
    s = StatsStore(str(tmp_path))
    _store_game(s, "now", "ann", _game({16: (0, 3)}), 9000.0, mode="count_up")
    assert recap.build_recap(s, "now")["by_player"]["ann"]["diagnosis"] is None


# --- (c) the treble bias ------------------------------------------------------------------------

def _sc(x, y):
    """One scoring dart with a resting point, stamped as X01 stamps a scoring dart."""
    label = score_at(x, y)
    if label == "MISS":
        ring, sector = "miss", None
    elif label in ("BULL", "25"):
        ring, sector = ("bull" if label == "BULL" else "25"), None
    else:
        ring, sector = _RING[label[0]], int(label[1:])
    return {"score": label, "ring": ring, "sector": sector, "x_mm": x, "y_mm": y, "voided": False,
            "proposed_x_mm": x, "proposed_y_mm": y,                 # a reading the player let stand
            "context": {"remaining_before": 501, "darts_left": 3,
                        "intent_rule": {"label": "T20", "source": "default"}}}


def _group(rnd, n, darts, dx=0.0, dy=0.0, sigma=18.0, drift=0.0):
    """One game: `darts` scoring darts thrown at treble `n`, the group's middle (dx, dy) mm from
    the treble centre in the board's own frame (x right, y up), this game off by `drift`."""
    cx, cy = treble_centre(n)
    gx, gy = rnd.gauss(0, drift), rnd.gauss(0, drift)
    return [_sc(cx + dx + gx + rnd.gauss(0, sigma), cy + dy + gy + rnd.gauss(0, sigma))
            for _ in range(darts)]


def _games(seed, n=20, games=16, darts=30, **kw):
    rnd = random.Random(seed)
    return [_group(rnd, n, darts, **kw) for _ in range(games)]


def test_the_boards_frame_is_x_right_y_up():
    """The words rest on this: above the treble 20 centre the board runs out to the double 20,
    below it to the bull, and to the right of it lies the 1, to the left the 5."""
    cx, cy = treble_centre(20)
    assert score_at(cx, cy) == "T20"
    assert score_at(cx, cy + 62) == "D20" and score_at(cx, cy - 95) == "25"
    assert score_at(cx + 35, cy) in ("S1", "T1") and score_at(cx - 35, cy) in ("S5", "T5")


def test_a_group_that_sits_low_is_named_with_its_dart_count():
    g = _games(1, dy=-9.0)
    d = _said(g[1:], g[0])
    assert d["kind"] == "treble_bias" and d["treble"] == "T20" and d["direction"] == "low"
    assert 6 <= d["mm"] <= 11 and d["games"] == 16
    assert d["text"] == "Treble 20: your darts sit %d mm low, over %d darts." % (d["mm"], d["darts"])
    assert "—" not in d["text"] and "–" not in d["text"] and "\n" not in d["text"]
    assert len(d["text"]) <= 90


def test_each_direction_gets_its_own_word():
    for (dx, dy), word in (((0, 11), "high"), ((0, -11), "low"), ((11, 0), "right"), ((-11, 0), "left")):   # clear of the 5 mm floor
        g = _games(2, dx=float(dx), dy=float(dy))
        d = D.diagnose(g[1:], g[0])
        assert d and d["direction"] == word, (dx, dy, d)
        assert d["text"].startswith("Treble 20: your darts sit ") and (" mm %s, over " % word) in d["text"]


def test_the_treble_is_the_players_own_not_an_assumed_t20():
    """A T19 thrower: low is towards the floor as seen on the board, which at the 19 is AWAY from
    the bull."""
    g = _games(3, n=19, dy=-9.0)
    d = _said(g[1:], g[0])
    assert d["treble"] == "T19" and d["direction"] == "low"
    assert d["text"].startswith("Treble 19: your darts sit ")
    g = _games(3, n=14, dx=9.0)
    assert _said(g[1:], g[0])["text"].startswith("Treble 14: your darts sit ")


def test_a_centred_group_gets_no_line():
    g = _games(4)
    assert D.diagnose(g[1:], g[0]) is None


def test_a_small_offset_is_not_said_however_many_darts():
    """2 mm low over 800 darts is real and not worth a line: the board itself cannot be trusted
    to that size, and the middle of the group is still well inside the treble."""
    g = _games(5, games=30, dy=-2.0, sigma=12.0)
    assert D.diagnose(g[1:], g[0]) is None


def test_too_few_darts_or_too_few_games_is_no_line():
    g = _games(6, games=4, darts=30, dy=-12.0)             # 120 darts
    assert D.diagnose(g[1:], g[0]) is None
    g = _games(6, games=5, darts=80, dy=-12.0)             # 400 darts, five games
    assert D.diagnose(g[1:], g[0]) is None


def test_one_odd_session_is_not_the_players_bias():
    """Two games 25 mm low (a moved camera, a bad night) among fourteen centred ones: the mean
    is 3 mm low, and the games do not agree."""
    rnd = random.Random(7)
    g = [_group(rnd, 20, 30, dy=-25.0) for _ in range(2)] + [_group(rnd, 20, 30) for _ in range(14)]
    assert D.diagnose(g[1:], g[0]) is None


def test_an_unclear_aim_shows_nothing():
    """Darts between two trebles, and darts all over the board: no home, no line."""
    rnd = random.Random(8)
    spread = [[_sc(rnd.uniform(-150, 150), rnd.uniform(-150, 150)) for _ in range(30)]
              for _ in range(16)]
    assert D.diagnose(spread[1:], spread[0]) is None
    assert D.treble_bias(spread[1:], spread[0]) is None


def test_a_group_far_from_the_treble_is_not_called_a_bias():
    """30 mm low is the big single. That player is not throwing at the treble, or the board is
    off: nothing is said."""
    g = _games(9, dy=-30.0, sigma=10.0)
    assert D.diagnose(g[1:], g[0]) is None


def test_the_bias_is_only_said_after_scoring_darts_in_this_game():
    g = _games(10, dy=-9.0)
    assert D.diagnose(g, []) is None
    assert D.diagnose(g, _game({16: (0, 1)})) is None


def test_finishing_darts_and_voided_darts_are_not_scoring_darts():
    g = _games(11, dy=-9.0)
    before = _said(g[1:], g[0])
    cx, cy = treble_centre(20)
    stray = [_route_dart(119, cx, cy + 40.0) for _ in range(200)]      # finish phase, 40 mm high
    void = [dict(_sc(cx, cy + 40.0), voided=True) for _ in range(200)]
    after = _said(g[1:] + [stray, void], g[0])
    assert (after["mm"], after["darts"]) == (before["mm"], before["darts"])


def test_only_the_newest_scoring_darts_are_read():
    """An old habit the newest BIAS_WINDOW darts no longer show is not claimed."""
    old = _games(12, games=20, dy=-12.0)
    new = _games(13, games=D.BIAS_WINDOW // 30 + 1)
    assert D.diagnose(new[1:] + old, new[0]) is None


def test_with_two_home_trebles_the_line_is_about_one_of_them():
    """T20 with T19 in one game: each dart is measured against its own treble, and the line names
    the treble it is about."""
    rnd = random.Random(14)
    g = [_group(rnd, 20, 20, dy=-9.0) + _group(rnd, 19, 12) for _ in range(20)]
    d = _said(g[1:], g[0])
    assert d["treble"] == "T20" and d["direction"] == "low"
    g = [_group(rnd, 20, 20) + _group(rnd, 19, 12, dx=10.0) for _ in range(24)]
    d = _said(g[1:], g[0])
    assert d["treble"] == "T19" and d["direction"] == "right"


def _bias_run(seed, bias, sigma, drift, games, cut=True, along_axis=False):
    """One seeded player. The bias points in a seeded direction (`along_axis`: straight up, down,
    left or right, so all of it is in the number that is printed); a dart off the scoring board
    loses its resting point when `cut` (the worst case for a wide group at the board's edge)."""
    import math
    rnd = random.Random(seed)
    n = rnd.choice((20, 20, 19, 14, 18))
    ang = rnd.choice((0.0, 0.5, 1.0, 1.5)) * math.pi if along_axis else rnd.uniform(0, 6.283)
    dx, dy = bias * math.cos(ang), bias * math.sin(ang)
    out = []
    for _ in range(games):
        g = _group(rnd, n, rnd.randint(18, 42), dx=dx, dy=dy, sigma=sigma, drift=drift)
        if cut:
            for t in g:
                if math.hypot(t["x_mm"], t["y_mm"]) > 170.0:
                    t["x_mm"] = t["y_mm"] = t["proposed_x_mm"] = t["proposed_y_mm"] = None
        out.append(g)
    return out, (dx, dy)


def test_a_player_without_a_bias_never_gets_a_line():
    """The noise check: 1,200 seeded players whose group is centred on their treble, tight to
    wide, each game off by a few mm of its own, darts off the board lost. A line would be a
    wrong claim."""
    said = runs = 0
    for sigma in (10.0, 18.0, 28.0, 40.0):
        for drift in (0.0, 3.0):
            for seed in range(150):
                g, _b = _bias_run(seed * 31 + int(sigma), 0.0, sigma, drift, 24)
                runs += 1
                said += D.treble_bias(g[1:], g[0]) is not None
    assert said == 0, "%d of %d centred players got a line" % (said, runs)


def test_a_bias_at_the_floor_is_rarely_said_and_never_the_wrong_way():
    """A true offset the size of the board's own error (BIAS_BOARD_MM) is the edge of what may be
    said — the player and the board cannot be told apart there: under 1 in 100, and a line that is
    said points the way the darts really sit. The edge used to be BIAS_MIN_MM "for
    sure"; the gate now tests against the board's error."""
    said = runs = wrong = 0
    for sigma in (10.0, 18.0, 28.0):
        for seed in range(200):
            g, (dx, dy) = _bias_run(seed * 17 + int(sigma), D.BIAS_BOARD_MM, sigma, 2.0, 24,
                                    along_axis=True)
            runs += 1
            d = D.treble_bias(g[1:], g[0])
            if d:
                said += 1
                true = ("right" if dx > 0 else "left") if abs(dx) > abs(dy) else ("high" if dy > 0 else "low")
                wrong += d["direction"] != true
    assert said <= runs * 0.01 and wrong == 0, (said, wrong, runs)


def test_a_real_bias_is_found_most_of_the_time():
    """Power: 12 mm off, an average group (18 mm), 24 games."""
    found = 0
    for seed in range(200):
        g, _b = _bias_run(seed, 12.0, 18.0, 2.0, 24)
        found += D.treble_bias(g[1:], g[0]) is not None
    assert found >= 180, found


# --- the order, and the drill each line can start ---------------------------------------------

def test_the_weak_double_and_the_route_come_before_the_treble_bias():
    """The bias holds under every result once it is real. First, it would hide the two rare
    lines for good."""
    g = _games(15, dy=-9.0)
    assert _said(g[1:], g[0])["kind"] == "treble_bias"
    weak = [_game({16: (0, 30), 20: (20, 60)})]
    assert _said(g[1:] + weak, g[0] + _game({16: (0, 1)}))["kind"] == "weak_double"
    route = [[_route_dart(119, *_at_treble(20))] for _ in range(6)]
    assert _said(g[1:] + route, g[0] + [_route_dart(119, *_at_treble(20))])["kind"] == "route"


def test_a_weak_double_offers_a_drill_on_that_double_only():
    from trainer.games.registry import make_game
    d = _said([_game({16: (0, 30), 20: (20, 60)})], _game({16: (0, 1)}))
    drill = d["drill"]
    assert drill["label"] == "Practise D16" and drill["mode"] == "checkout_routes"
    game = make_game(drill["mode"], drill["config"])
    assert getattr(game, "board_key", None) == "checkout_routes_custom"  # never the fixed-route leaderboard
    from trainer.games.base import Throw
    seen = set()
    while not game.is_over:
        seen.add(game.current_target)
        game.apply_throw(Throw("MISS", None, "miss"))
    assert seen == {16} and getattr(game, "darts_thrown", None) == 30


def test_a_treble_bias_offers_that_trebles_drill_on_its_own_board():
    """Each treble bias offers a Treble 20 drill aimed at that treble, posting to its own
    per-target leaderboard key."""
    from trainer.games.registry import make_game
    g = _games(16, dy=-9.0)
    d20 = D.diagnose(g[1:], g[0])
    assert d20 is not None
    drill = d20["drill"]
    assert drill == {"mode": "treble20", "config": {}, "label": "Practise treble 20"}
    g20 = make_game(drill["mode"], drill["config"])
    assert g20.current_target == 20 and getattr(g20, "board_key", None) == "treble20"
    g = _games(16, n=19, dy=-9.0)
    d19 = D.diagnose(g[1:], g[0])
    assert d19 is not None
    drill19 = d19["drill"]
    assert drill19 == {"mode": "treble20", "config": {"target": 19}, "label": "Practise treble 19"}
    g19 = make_game(drill19["mode"], drill19["config"])
    assert g19.current_target == 19 and getattr(g19, "board_key", None) == "treble20_t19"


def test_a_route_line_has_no_drill():
    """No mode starts on a chosen score without posting to another game's leaderboard."""
    history = [[_route_dart(119, *_at_treble(20))] for _ in range(6)]
    assert _said(history, [_route_dart(119, *_at_treble(20))])["drill"] is None


def test_the_recap_block_carries_the_treble_line_and_its_drill(tmp_path):
    """End to end over the board's own store: the stored darts, the player's finished games, the
    line and the drill the button starts."""
    s = StatsStore(str(tmp_path))
    g = _games(21, dy=-9.0)
    for i, darts in enumerate(g[1:]):
        _store_game(s, "old-%d" % i, "ann", darts, 1000.0 * (i + 1))
    _store_game(s, "now", "ann", g[0], 90000.0)
    d = recap.build_recap(s, "now")["by_player"]["ann"]["diagnosis"]
    assert d is not None
    assert d["kind"] == "treble_bias" and d["direction"] == "low" and d["games"] == 16
    assert d["text"].startswith("Treble 20: your darts sit ") and d["text"].endswith(" darts.")
    assert d["drill"] == {"mode": "treble20", "config": {}, "label": "Practise treble 20"}


def test_a_group_of_taps_is_no_treble_bias():
    """Corrected darts carry the player's tap, not a reading: the same low group, every dart
    corrected, says nothing (target_miss.measured)."""
    g = _games(1, dy=-9.0)
    for game in g:
        for t in game:
            t["corrected"] = True
    d = D.diagnose(g[1:], g[0])
    assert d is None or d["kind"] != "treble_bias"


def test_a_noisy_sideways_mean_does_not_hide_a_clear_vertical_bias():
    """The axis is chosen after the test, not before: games alternate 13 mm and 1 mm right (a
    bigger but noisy sideways mean, 7 mm, that fails the gate) while every game sits 6.5 mm low.
    Choosing the bigger mean first said nothing at all."""
    rnd = random.Random(5)
    cx, cy = treble_centre(20)
    g = [[_sc(cx + (13, 1)[i % 2] + rnd.gauss(0, 4.0), cy - 6.5 + rnd.gauss(0, 4.0))
          for _ in range(30)] for i in range(16)]
    d = D.diagnose(g[1:], g[0])
    assert d and d["kind"] == "treble_bias" and d["direction"] == "low" and d["mm"] == 7


def test_a_7mm_offset_is_found_more_often_than_not():
    """Power at a size real boards show (a T20): 7 mm along an axis, an
    average group, 24 games. The old "5 mm for sure" test found it in about 1 of 4."""
    found = 0
    for seed in range(200):
        g, _b = _bias_run(seed * 13 + 5, 7.0, 18.0, 2.0, 24, along_axis=True)
        found += D.treble_bias(g[1:], g[0]) is not None
    assert found >= 100, found
