"""Golf — pub push-your-luck, last-dart-counts, 1–4p via MultiPlayer."""
from __future__ import annotations

from trainer.games.base import Throw
from trainer.games.board_coords import TRIPLE_INNER_MM
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import (
    NO_BOARD_MODES,
    SHARED_STATE_PARTY_MODES,
    make_game,
    modes,
)
from trainer.games.registry import PARTY_MODES  # MultiPlayer-bypass alias


def S(n, *, x=None, y=None):
    return Throw("S%d" % n, n, "single", x, y)


def D(n):
    return Throw("D%d" % n, n, "double")


def T(n):
    return Throw("T%d" % n, n, "triple")


MISS = Throw("MISS", 0, "miss")
BULL = Throw("BULL", 25, "bull")
OUTER = Throw("25", 25, "25")


def g(**cfg):
    return make_game("golf", cfg)


def inner(n):
    """Inner single: just inside the triple wire on the +y axis."""
    return S(n, x=0.0, y=TRIPLE_INNER_MM - 1.0)


def outer(n):
    """Outer single: mid outer-single radius (no coords → treated as outer)."""
    return S(n)  # x/y None → is_inner_single False


# ── stroke mapping ────────────────────────────────────────────────────────────

def test_stroke_mapping_double_triple_inner_outer_else():
    game = g(holes=1)
    assert game.current_target == 1
    assert game._stroke(D(1)) == 1
    assert game._stroke(T(1)) == 2
    assert game._stroke(inner(1)) == 3
    assert game._stroke(outer(1)) == 4
    assert game._stroke(S(20)) == 5
    assert game._stroke(MISS) == 5
    assert game._stroke(BULL) == 5
    assert game._stroke(OUTER) == 5
    assert game._stroke(D(5)) == 5  # right ring, wrong sector


def test_last_dart_counts_replaces_tentative():
    game = g(holes=1)
    game.apply_throw(D(1))           # tentative 1
    assert game.state()["this_hole"] == 1
    game.apply_throw(MISS)           # gambling → 5
    assert game.state()["this_hole"] == 5
    game.apply_throw(T(1))           # last dart counts → 2
    assert game.is_over
    assert game.hole_scores == [2]
    assert game.metric == 2.0


def test_early_pull_banks_without_skipping_empty():
    game = g(holes=2)
    game.apply_throw(D(1))           # hole-in-one tentative
    assert "Hole-in-one" in (game.scoreboard().get("info") or "")
    game.new_visit()                 # early pull banks the 1
    assert game.hole_scores == [1]
    assert game.total == 1
    assert game.hole == 2
    assert game.current_target == 2

    # Empty pull on the new hole must NOT skip it.
    game.new_visit()
    assert game.hole == 2
    assert game.hole_scores == [1]
    assert not game.is_over


def test_three_darts_auto_bank_and_advance():
    game = g(holes=2)
    game.apply_throw(outer(1))
    game.apply_throw(outer(1))
    game.apply_throw(outer(1))       # 3rd dart banks bogey
    assert game.hole_scores == [4]
    assert game.hole == 2
    game.new_visit()                 # idempotent after a full visit
    assert game.hole_scores == [4]
    assert game.hole == 2


def test_nine_default_eighteen_and_metric_lower_better():
    assert g().holes == 9
    assert g(holes=18).holes == 18
    assert g().metric_kind == "lower_better"
    # Unit tests may pass any 1 <= holes <= 18.
    short = g(holes=1)
    short.apply_throw(MISS)
    short.new_visit()
    assert short.is_over and short.metric == 5.0


def test_scoreboard_shape():
    game = g(holes=9)
    sb = game.scoreboard()
    assert sb["value"] == 0
    assert "hole 1/9" in sb["label"]
    assert sb.get("info") == "aim 1"
    game.apply_throw(T(1))
    assert game.scoreboard().get("info") == "this hole: 2"


# ── MultiPlayer / registry split ──────────────────────────────────────────────

def test_golf_registered_and_in_no_board_not_shared_state():
    assert "golf" in modes()
    assert "golf" in NO_BOARD_MODES
    assert "golf" not in SHARED_STATE_PARTY_MODES
    assert "golf" not in PARTY_MODES  # alias of shared-state — MultiPlayer must wrap golf
    for m in ("gotcha", "killer", "tictactoe", "pin_sniper"):
        assert m in SHARED_STATE_PARTY_MODES
        assert m in NO_BOARD_MODES


def test_multiplayer_1_to_4p_wraps_and_never_boards_constant():
    """2–4p Golf is MultiPlayer (accumulate); 1p is bare Golf. Never shared-state."""
    solo = make_game("golf", {"holes": 2})
    assert solo.name == "golf" and not hasattr(solo, "games")

    for n in (2, 3, 4):
        names = ["P%d" % i for i in range(n)]
        mp = MultiPlayer.init_from("golf", names, {"holes": 2})
        assert mp.name == "golf"
        assert mp.per_player_stats is True
        assert len(mp.games) == n
        assert mp.metric_kind == "lower_better"
        # One early bank each seat → everyone on hole 2, then finish hole 2.
        for _ in range(n):
            mp.apply_throw(D(mp.games[mp.cur].hole))
            mp.new_visit()
        for _ in range(n):
            mp.apply_throw(outer(mp.games[mp.cur].hole))
            mp.new_visit()
        assert mp.is_over
        assert all(sub.total == 1 + 4 for sub in mp.games)

