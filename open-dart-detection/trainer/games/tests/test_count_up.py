from trainer.games.base import Throw
from trainer.games.count_up import CountUp


def T(score, sector, ring):
    return Throw(score, sector, ring)


def test_scores_accumulate_no_target():
    g = CountUp.init({"rounds": 2})
    assert g.current_target is None
    evs = g.apply_throw(T("T20", 20, "triple"))
    assert g.state()["score"] == 60
    assert any(e.type == "score_update" for e in evs)
    g.apply_throw(T("S5", 5, "single"))
    g.apply_throw(T("MISS", 7, "miss"))
    assert g.state()["score"] == 65
    # round 1 complete after 3 darts — the label waits for the pull
    assert g.state()["round"] == 1
    assert g.live_round == 2
    g.new_visit()
    assert g.state()["round"] == 2
    assert not g.is_over


def test_game_over_after_all_darts():
    g = CountUp.init({"rounds": 1})
    g.apply_throw(T("S20", 20, "single"))   # 20
    g.apply_throw(T("D20", 20, "double"))   # 40
    evs = g.apply_throw(T("BULL", 20, "bull"))  # 50  -> 110, game over
    assert g.state()["score"] == 110
    assert g.is_over
    assert any(e.type == "game_over" for e in evs)
    assert g.metric == 110


def test_throws_after_game_over_ignored():
    g = CountUp.init({"rounds": 1})
    for _ in range(3):
        g.apply_throw(T("S1", 1, "single"))
    assert g.is_over and g.state()["score"] == 3
    evs = g.apply_throw(T("T20", 20, "triple"))
    assert g.state()["score"] == 3 and evs == []
