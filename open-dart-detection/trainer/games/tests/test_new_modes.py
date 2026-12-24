from trainer.games.base import Throw
from trainer.games.group_builder import GroupBuilder
from trainer.games.high_score_3 import HighScore3
from trainer.games.treble_test import TrebleTest


def _t(score, sector, ring, x=None, y=None):
    return Throw(score, sector, ring, x, y)


def test_hs3_best_visit():
    g = HighScore3(visits=2)
    for s in ("T20", "T20", "S20"):                # visit 1 = 140
        g.apply_throw(_t(s, 20, "triple" if s[0] == "T" else "single"))
    assert g.best == 140
    for s in ("S1", "S1", "S1"):                   # visit 2 = 3
        g.apply_throw(_t(s, 1, "single"))
    assert g.is_over and g.metric == 140           # best, not last


def test_treble20_hits_and_pct():
    g = TrebleTest(darts=4)
    g.apply_throw(_t("T20", 20, "triple"))
    g.apply_throw(_t("S20", 20, "single"))         # not a treble
    g.apply_throw(_t("T20", 20, "triple"))
    evs = g.apply_throw(_t("T5", 5, "triple"))     # wrong number
    assert g.is_over and g.metric == 2
    assert g.state()["hit_pct"] == 50.0
    assert any(e.type == "game_over" for e in evs)


def test_group_builder_best_spread():
    g = GroupBuilder(rounds=2, target=20)
    # round 1: tight (~5mm)
    g.apply_throw(_t("T20", 20, "triple", 0.0, 0.0))
    g.apply_throw(_t("T20", 20, "triple", 3.0, 4.0))   # 5mm from first
    g.apply_throw(_t("T20", 20, "triple", 0.0, 0.0))
    assert g.best == 5.0
    # round 2: wide (~50mm) -> best stays 5
    g.apply_throw(_t("S20", 20, "single", 0.0, 0.0))
    g.apply_throw(_t("S20", 20, "single", 30.0, 40.0))
    g.apply_throw(_t("S20", 20, "single", 0.0, 0.0))
    assert g.is_over and g.metric == 5.0           # lower-better -> best (tightest)


def test_group_builder_scores_only_three_dart_rounds_and_has_no_999_sentinel():
    g = GroupBuilder(rounds=2, target=20)
    # round 1: two placed darts + one bounce-out (no coords) -> NOT a three-dart round
    g.apply_throw(_t("T20", 20, "triple", 0.0, 0.0))
    g.apply_throw(_t("T20", 20, "triple", 1.0, 0.0))
    evs1 = g.apply_throw(_t("MISS", None, "miss"))
    rc1 = [e for e in evs1 if e.type == "round_complete"][0]
    assert rc1.payload["spread"] is None and g.best is None
    # round 2: another incomplete round -> game finishes with metric None, never 999.0
    g.apply_throw(_t("T20", 20, "triple", 0.0, 0.0))
    g.apply_throw(_t("MISS", None, "miss"))
    evs2 = g.apply_throw(_t("MISS", None, "miss"))
    assert g.is_over and g.metric is None and g.state()["score"] == "—"
    go = [e for e in evs2 if e.type == "game_over"][0]
    assert go.payload["metric"] is None


def test_per_target_board_keys_for_treble_and_group_builder():
    from trainer.games.treble_test import TrebleUntil
    assert TrebleTest(darts=30, target=20).board_key == "treble20"
    assert TrebleTest(darts=30, target=14).board_key == "treble20_t14"
    assert TrebleTest(darts=60, target=20).board_key == "treble20_60d"
    assert TrebleTest(darts=60, target=14).board_key == "treble20_t14_60d"
    assert TrebleUntil(hits=3, target=20).board_key == "treble20_until"
    assert TrebleUntil(hits=3, target=19).board_key == "treble20_until_t19"
    assert GroupBuilder(rounds=5, target=20).board_key == "group_builder"
    assert GroupBuilder(rounds=5, target=19).board_key == "group_builder_19"
    assert GroupBuilder(rounds=10, target=20).board_key == "group_builder_10r"
    assert GroupBuilder(rounds=10, target=19).board_key == "group_builder_19_10r"


# --- T20 until it has been hit 3 times ----------------------
def test_treble_until_ends_on_the_nth_hit_and_ranks_by_darts():
    from trainer.games.treble_test import TrebleUntil
    g = TrebleUntil.init({"hits": 2})
    assert g.name == "treble20_until" and g.metric_kind == "lower_better"
    assert g.board_key == "treble20_until"           # its OWN board: darts vs hits never mix
    g.apply_throw(_t("S20", 20, "single"))
    g.apply_throw(_t("T20", 20, "triple"))
    assert not g.is_over and g.current_target == 20
    evs = g.apply_throw(_t("T20", 20, "triple"))
    assert g.is_over and g.metric == 3.0
    go = [e for e in evs if e.type == "game_over"][0]
    assert go.payload["metric"] == 3.0 and go.payload["darts"] == 3 and go.payload["hits"] == 2
    assert g.apply_throw(_t("T20", 20, "triple")) == []     # over means over


def test_treble_until_state_and_scoreboard():
    from trainer.games.treble_test import TrebleUntil
    g = TrebleUntil.init({})
    assert g.goal == 3                                   # three hits is the default
    st = g.state()
    assert st["game"] == "treble20_until" and st["goal"] == 3 and st["rounds"] is None
    sb = g.scoreboard()
    assert sb["value"] == 0 and "of 3" in sb["label"] and sb["info"] == "0 darts"
    for _ in range(4):
        g.apply_throw(_t("S1", 1, "single"))
    assert g.state()["round"] == 2 and g.scoreboard()["info"] == "4 darts"
    ctx = g.throw_context()
    assert ctx["target"] == 20 and ctx["target_ring"] == "triple" and ctx["goal_hits"] == 3


def test_a_group_builder_player_without_a_full_round_ranks_last_not_a_crash():
    """Group Builder scores only full 3-dart rounds (0.11.75): a player with none has metric None, and
    the multiplayer standings compared it with '<' (TypeError, trainer/tests/test_thrower_indicator)."""
    from trainer.games.multiplayer import MultiPlayer
    g = MultiPlayer("group_builder", ["ann", "bob"], {})
    assert all(r["metric"] is None for r in g.standings())       # nobody has a full round yet
    assert [r["rank"] for r in g.standings()] == [1, 2]
