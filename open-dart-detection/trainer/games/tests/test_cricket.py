"""American Cricket — score / noscore / cutthroat variants + variant tags."""
from trainer.games.base import Throw
from trainer.games.cricket import TARGETS, VARIANT_TAG, Cricket, normalize_variant
from trainer.games.registry import make_game, modes


def S(n): return Throw("S%d" % n, n, "single")
def D(n): return Throw("D%d" % n, n, "double")
def T(n): return Throw("T%d" % n, n, "triple")
BULL = Throw("BULL", 25, "bull")
OUTER = Throw("25", 25, "25")
MISS = Throw("MISS", 0, "miss")


def g(variant="score", players=None, **kw):
    return make_game("cricket", {"players": players or ["Ann", "Bob"],
                                 "variant": variant, **kw})


def close_number(game, pi, target):
    ti = game.targets.index(target)
    game.marks[pi][ti] = 3


def test_targets_and_single_mode():
    assert TARGETS == [20, 19, 18, 17, 16, 15, "Bull"]
    assert "cricket" in modes() and "cricket_noscore" not in modes()


def test_accepts_four_players_refuses_five():
    four = Cricket.init({"players": ["A", "B", "C", "D"], "variant": "score"})
    assert len(four.players) == 4
    try:
        Cricket.init({"players": ["A", "B", "C", "D", "E"], "variant": "score"})
        assert False, "expected ValueError for 5 players"
    except ValueError as e:
        assert "at most 4" in str(e)


def test_variants_and_tags():
    s = g("score")
    n = g("noscore")
    c = g("cutthroat")
    assert s.name == n.name == c.name == "cricket"
    assert s.variant_tag == "variant:score"
    assert n.variant_tag == "variant:noscore"
    assert c.variant_tag == "variant:cutthroat"
    assert s.metric_kind == "higher_better"
    assert n.metric_kind == "lower_better"
    assert c.metric_kind == "lower_better"
    assert VARIANT_TAG % "score" == "variant:score"


def test_legacy_noscore_mode_alias():
    n = make_game("cricket_noscore", {"players": ["a", "b"]})
    assert isinstance(n, Cricket)
    assert n.variant == "noscore" and n.name == "cricket"


def test_normalize_variant():
    assert normalize_variant("cut-throat") == "cutthroat"
    assert normalize_variant(False) == "noscore"
    assert normalize_variant(True) == "score"


def test_single_double_triple_marks():
    game = g()
    game.apply_throw(S(20))
    assert game.marks[0][0] == 1
    game.apply_throw(D(20))
    assert game.marks[0][0] == 3 and game._closed(0, 0)
    assert game.points[0] == 0


def test_score_extras_go_to_thrower():
    game = g("score")
    close_number(game, 0, 20)
    game.apply_throw(S(20))
    assert game.points[0] == 20 and game.points[1] == 0
    game.apply_throw(T(20))
    assert game.points[0] == 80


def test_cutthroat_dumps_onto_open_opponents():
    game = g("cutthroat")
    close_number(game, 0, 20)                 # Ann closed 20
    game.apply_throw(T(20))                   # dumps 60 onto Bob (open)
    assert game.points[0] == 0
    assert game.points[1] == 60


def test_cutthroat_dumps_to_each_open_opponent():
    game = g("cutthroat", players=["Ann", "Bob", "Cat"])
    close_number(game, 0, 20)
    close_number(game, 2, 20)                 # Cat also closed — only Bob open
    game.apply_throw(S(20))
    assert game.points == [0, 20, 0]


def test_cutthroat_no_dump_when_all_opponents_closed():
    game = g("cutthroat")
    close_number(game, 0, 20)
    close_number(game, 1, 20)
    game.apply_throw(T(20))
    assert game.points == [0, 0]


def test_noscore_never_awards_points():
    game = g("noscore")
    close_number(game, 0, 20)
    game.apply_throw(T(20))
    assert game.points[0] == 0


def test_triple_closes_and_excess_scores():
    game = g("score")
    game.apply_throw(D(20))                   # 2 marks
    game.apply_throw(T(20))                   # +3: 1 closes, 2 score = 40
    assert game._closed(0, 0)
    assert game.points[0] == 40


def test_bull_marks():
    game = g("score")
    game.apply_throw(OUTER)
    assert game.marks[0][6] == 1
    game.apply_throw(BULL)
    assert game.marks[0][6] == 3
    game.apply_throw(OUTER)
    assert game.points[0] == 25


def test_turn_rotates_after_three_darts():
    game = g()
    game.apply_throw(MISS)
    game.apply_throw(MISS)
    game.apply_throw(MISS)
    assert game.cur == 1 and game.current_player == "Bob"


def test_noscore_wins_on_all_closed():
    game = g("noscore")
    for t in TARGETS:
        close_number(game, 0, t)
    assert game._check_win()
    assert game.is_over and game.state()["winner"] == "Ann"


def test_score_needs_points_lead_or_tie():
    game = g("score")
    for t in TARGETS:
        close_number(game, 0, t)
    game.points[1] = 100
    assert not game._check_win()
    game.points[0] = 100
    assert game._check_win() and game.state()["winner"] == "Ann"


def test_cutthroat_wins_with_lowest_or_tied_points():
    game = g("cutthroat")
    for t in TARGETS:
        close_number(game, 0, t)
    game.points[0] = 40
    game.points[1] = 20                       # Ann closed but has MORE points — not yet
    assert not game._check_win()
    game.points[0] = 20                       # tie (lowest) — wins
    assert game._check_win() and game.state()["winner"] == "Ann"


def test_noscore_standings_keep_the_winner_first_after_game_over():
    """noscore's metric is DARTS TO CLOSE ALL SEVEN and it is `lower_better`, so ranking the final
    board by darts alone puts the loser on top: the game ends mid-visit, so whoever was NOT
    throwing has spent fewer darts. In-progress standings already sorted by closed-count; the
    same rule has to survive game over."""
    game = g("noscore")
    for t in TARGETS[:-1]:
        close_number(game, 0, t)               # Ann one target from the win
    game.darts = [20, 18]                      # Bob is 2 darts "ahead" having closed nothing
    game.apply_throw(BULL)                     # 2 marks on the Bull
    game.apply_throw(BULL)                     # 3rd mark closes it -> Ann wins
    assert game.is_over and game.state()["winner"] == "Ann"
    assert game.darts[0] > game.darts[1]       # the winner spent MORE darts
    rows = game.standings()
    assert [r["player"] for r in rows] == ["Ann", "Bob"]
    assert rows[0]["label"] == "7/7" and rows[0]["rank"] == 1


def test_state_carries_variant():
    game = g("cutthroat")
    st = game.state()
    assert st["variant"] == "cutthroat" and st["cutthroat"] is True
    assert st["multiplayer"] is True


# --- no-score needs a permanent round / dart counter ------
def _mark(n):
    return Throw("S%d" % n, n, "single")


def test_noscore_state_exposes_darts_and_round_of_the_display_player():
    g = Cricket.init({"players": ["Ann", "Cat"], "variant": "noscore"})
    st = g.state()
    assert st["darts"] == 0 and st["round"] == 1
    for _ in range(3):
        g.apply_throw(_mark(20))
    st = g.state()                                  # 3 darts standing: still Ann, still round 1
    assert st["display_current_player"] == "Ann" and st["darts"] == 3 and st["round"] == 1
    g.new_visit()                                   # pulled -> Cat is up, round 1, no darts yet
    st = g.state()
    assert st["display_current_player"] == "Cat" and st["darts"] == 0 and st["round"] == 1
    for _ in range(3):
        g.apply_throw(_mark(19))
    g.new_visit()
    g.apply_throw(_mark(18))                        # Ann's 4th dart -> her round 2
    st = g.state()
    assert st["display_current_player"] == "Ann" and st["darts"] == 4 and st["round"] == 2


def test_noscore_scoreboard_label_names_the_round():
    g = Cricket.init({"players": ["Ann"], "variant": "noscore"})
    assert "Rd 1" in g.scoreboard()["label"]
    for _ in range(4):
        g.apply_throw(_mark(20))
    assert "Rd 2" in g.scoreboard()["label"]
    # the points variants keep their label as it was (no counter crammed in)
    s = Cricket.init({"players": ["Ann"], "variant": "score"})
    assert "Rd" not in s.scoreboard()["label"]


# --- Random & Hidden Cricket -----------------------------------------------

def test_random_targets_generation_is_seeded_and_sorted():
    cfg = {"players": ["Ann", "Bob"], "variant": "score",
           "targets_mode": "random", "seed": 42}
    g = Cricket.init(cfg)
    assert g.targets_mode == "random"
    assert len(g.targets) == 7
    assert g.targets[-1] == "Bull"
    nums = g.targets[:-1]
    assert len(nums) == len(set(nums)) == 6
    assert all(isinstance(n, int) and 1 <= n <= 20 for n in nums)
    assert nums == sorted(nums, reverse=True)
    # Persist resolved targets onto the caller's config for resume.
    assert cfg["targets"] == g.targets
    assert cfg["targets_mode"] == "random"
    # Same seed → same board.
    g2 = Cricket.init({"players": ["A"], "targets_mode": "random", "seed": 42})
    assert g2.targets == g.targets


def test_explicit_targets_preserved_for_resume():
    targets = [18, 14, 11, 9, 5, 2, "Bull"]
    g = Cricket.init({"players": ["Ann"], "targets_mode": "random", "targets": targets})
    assert g.targets == targets
    # Hitting a non-standard number scores marks.
    g.apply_throw(S(18))
    assert g.marks[0][0] == 1
    g.apply_throw(S(3))  # not a target
    assert g.marks[0] == [1, 0, 0, 0, 0, 0, 0]


def test_hidden_starts_unrevealed_and_hit_reveals_with_marks():
    targets = [18, 14, 11, 9, 5, 2, "Bull"]
    g = Cricket.init({"players": ["Ann", "Bob"], "targets_mode": "hidden",
                      "targets": targets, "variant": "score"})
    st = g.state()
    assert st["targets_mode"] == "hidden"
    assert st["revealed"] == [False] * 7
    assert st["targets"] == ["18", "14", "11", "9", "5", "2", "BULL"]
    g.apply_throw(T(14))  # triple → 3 marks, closes + reveals
    st = g.state()
    assert st["revealed"][1] is True
    assert st["revealed"].count(True) == 1
    assert g.marks[0][1] == 3 and g._closed(0, 1)
    # Bull also reveals on hit.
    g.apply_throw(OUTER)
    assert g.state()["revealed"][6] is True
    assert g.marks[0][6] == 1


def test_standard_mode_unchanged_and_fully_revealed():
    g = Cricket.init({"players": ["Ann"], "variant": "score"})
    assert g.targets_mode == "standard"
    assert g.targets == TARGETS
    st = g.state()
    assert st["targets_mode"] == "standard"
    assert st["revealed"] == [True] * 7


def test_random_hidden_works_with_teams_and_cutthroat_coercion():
    teams = [["Ann", "Cat"], ["Bob", "Dan"]]
    players = ["Ann", "Bob", "Cat", "Dan"]
    g = Cricket.init({"players": players, "teams": teams, "variant": "cutthroat",
                      "targets_mode": "hidden", "seed": 7})
    assert g.variant == "score"  # 2v2 coerces cutthroat
    assert g.targets_mode == "hidden"
    assert len(g.targets) == 7 and g.targets[-1] == "Bull"
    assert g.state()["revealed"] == [False] * 7
    # A hit on a generated number awards team marks.
    n = g.targets[0]
    g.apply_throw(S(n))
    assert g.marks[0][0] == 1
    assert g.state()["revealed"][0] is True


def test_replay_uses_persisted_random_targets():
    from trainer.game_resume import replay_game
    targets = [18, 14, 11, 9, 5, 2, "Bull"]
    cfg = {"players": ["Ann", "Bob"], "variant": "score",
           "targets_mode": "random", "targets": targets}
    throws = [
        {"round_idx": 1, "dart_in_visit": 1, "score": "S18", "sector": 18, "ring": "single",
         "x_mm": 0, "y_mm": 0, "voided": 0},
        {"round_idx": 1, "dart_in_visit": 2, "score": "S3", "sector": 3, "ring": "single",
         "x_mm": 0, "y_mm": 0, "voided": 0},
    ]
    g = replay_game("cricket", cfg, throws)
    assert g.targets == targets
    assert g.targets_mode == "random"
    assert g.marks[0][0] == 1  # S18
    assert g.marks[0][1:] == [0] * 6


def test_leg_starter_picks_who_throws_first_and_the_turn_goes_round_from_there():
    """Who throws first in cricket: the config's leg_starter seat opens,
    and the turn passes on in seat order. Absent = seat 0, as before."""
    assert Cricket.init({"players": ["a", "b", "c"]}).current_player == "a"
    g = Cricket.init({"players": ["a", "b", "c"], "leg_starter": 2})
    assert g.current_player == "c"
    for _ in range(3):
        g.apply_throw(MISS)
    assert g.current_player == "a"
