"""Pressure on three drills: Checkout 121 resets on a failed attempt,
Around the Clock steps back after a blank visit, Bob's 27 plays to a score to beat. Off by default,
and then every state and every rule is what it was; a resume replays to the same place."""
from trainer.game_resume import replay_game
from trainer.games.around_the_clock import AroundTheClock
from trainer.games.base import Throw
from trainer.games.bobs_27 import Bobs27
from trainer.games.checkout import Checkout

MISS = Throw("MISS", 0, "miss")


def s(n):
    return Throw("S%d" % n, n, "single")


def d(n):
    return Throw("D%d" % n, n, "double")


def play(g, *darts):
    evs = []
    for x in darts:
        evs += g.apply_throw(x)
    return evs


def _rows(visits):
    return [{"round_idx": r, "score": x.score, "sector": x.sector, "ring": x.ring}
            for r, darts in enumerate(visits, 1) for x in darts]


# ---- Checkout 121 ---------------------------------------------------------------------------

def test_checkout_without_pressure_is_unchanged():
    g = Checkout.init({})
    play(g, s(1), d(20))                          # 41 out
    play(g, MISS, MISS, MISS)                     # 42 missed: held
    assert g.current == 42 and "pressure" not in g.state() and "restarts" not in g.state()


def test_checkout_pressure_resets_to_the_start_and_counts_the_streak():
    g = Checkout.init({"pressure": True})
    play(g, s(1), d(20))                          # 41
    play(g, s(2), d(20))                          # 42
    assert g.current == 43 and g.streak == 2 and g.best_streak == 2
    play(g, MISS, MISS, MISS)                     # 43 missed → back to 41
    st = g.state()
    assert (g.current, st["restarts"], st["streak"], st["best_streak"]) == (41, 1, 0, 2)
    assert st["pressure"] is True and st["target"] == 41 and st["score"] == 41


def test_checkout_pressure_a_bust_and_an_early_pull_reset_too_but_a_miss_at_the_start_loses_nothing():
    g = Checkout.init({"pressure": True})
    play(g, MISS, MISS, MISS)                     # 41 missed at the start: nothing lost
    assert g.restarts == 0 and g.current == 41
    play(g, s(1), d(20))                          # 41 → 42
    play(g, Throw("T20", 20, "triple"))           # 60 from 42: bust
    assert g.current == 41 and g.restarts == 1
    play(g, s(1), d(20))                          # 42
    play(g, s(1))
    g.new_visit()                                 # pulled mid-attempt: a failed attempt
    assert g.current == 41 and g.restarts == 2 and g.round_idx == 5


def test_checkout_pressure_resumes_to_the_same_number():
    visits = [[s(1), d(20)], [s(2), d(20)], [MISS, MISS, MISS], [s(1), d(20)], [s(2)]]
    live = Checkout.init({"pressure": True})
    for i, v in enumerate(visits):
        play(live, *v)
        if i < len(visits) - 1:
            live.new_visit()
    game = replay_game("checkout", {"pressure": True}, _rows(visits))
    for k in ("checkout", "score", "restarts", "streak", "best_streak", "round"):
        assert game.state()[k] == live.state()[k], k


# ---- Around the Clock ----------------------------------------------------------------------

def test_around_the_clock_without_pressure_never_steps_back():
    g = AroundTheClock.init({})
    play(g, s(1), s(2), MISS)
    play(g, MISS, MISS, MISS)
    assert g.current_target == 3 and "pressure" not in g.state()


def test_around_the_clock_pressure_a_blank_visit_steps_back_one():
    g = AroundTheClock.init({"pressure": True})
    play(g, s(1), s(2), MISS)                     # on 3
    evs = play(g, MISS, MISS, MISS)               # a blank visit
    assert g.current_target == 2 and g.step_backs == 1
    assert [e.type for e in evs][-2:] == ["step_back", "target_change"]
    play(g, MISS, s(2), MISS)                     # a hit in the visit: no step back
    assert g.current_target == 3 and g.step_backs == 1
    assert g.state()["step_backs"] == 1 and g.state()["pressure"] is True


def test_around_the_clock_pressure_never_goes_below_the_first_number_and_a_short_visit_is_free():
    g = AroundTheClock.init({"pressure": True})
    play(g, MISS, MISS, MISS)                     # blank on 1: nowhere to step back to
    assert g.current_target == 1 and g.step_backs == 0
    play(g, s(1), MISS)                           # on 2
    g.new_visit()
    play(g, MISS, MISS)                           # two darts, then the pull: not a full visit
    g.new_visit()
    assert g.current_target == 2 and g.step_backs == 0
    play(g, MISS, MISS, MISS)
    assert g.current_target == 1 and g.step_backs == 1


def test_around_the_clock_pressure_resumes_to_the_same_number():
    visits = [[s(1), s(2), s(3)], [MISS, MISS, MISS], [MISS], [s(3), MISS, MISS], [MISS, MISS]]
    live = AroundTheClock.init({"pressure": True})
    for i, v in enumerate(visits):
        play(live, *v)
        if i < len(visits) - 1:
            live.new_visit()
    game = replay_game("around_the_clock", {"pressure": True}, _rows(visits))
    for k in ("target", "darts_thrown", "step_backs", "cleared"):
        assert game.state()[k] == live.state()[k], k
    assert game.state()["step_backs"] == 1


# ---- Bob's 27 ------------------------------------------------------------------------------

def _bobs(target, hits_on_d1: int, rest_hit: bool, *, pressure=True):
    g = Bobs27.init({"pressure": pressure, "pressure_target": target} if pressure else {})
    play(g, *([d(1)] * hits_on_d1 + [MISS] * (3 - hits_on_d1)))
    for n in list(range(2, 21)):
        play(g, *(([d(n)] if rest_hit else [MISS]) + [MISS, MISS]))
        if g.is_over:
            return g
    play(g, *(([Throw("BULL", 0, "bull")] if rest_hit else [MISS]) + [MISS, MISS]))
    return g


def test_bobs_27_pressure_met_short_and_bust():
    met = _bobs(200, 1, True)
    assert met.is_over and met.score >= 200 and met.state()["pressure_met"] is True
    short = _bobs(10_000, 1, True)
    assert short.is_over and short.state()["pressure_met"] is False
    bust = _bobs(1, 0, False)
    assert bust.state()["busted"] and bust.state()["pressure_met"] is False
    assert met.state()["pressure_target"] == 200


def test_bobs_27_pressure_keeps_the_rules_and_falls_back_to_100():
    plain = _bobs(None, 1, True, pressure=False)
    pressed = _bobs(None, 1, True)
    assert plain.score == pressed.score and plain.board_metric == pressed.board_metric
    assert "pressure" not in plain.state() and pressed.state()["pressure_target"] == 100
    assert Bobs27.init({"pressure_target": 300}).state().get("pressure_target") is None   # off: ignored


def test_bobs_27_pressure_resumes_with_the_same_target():
    game = replay_game("bobs_27", {"pressure": True, "pressure_target": 160},
                       _rows([[d(1), MISS, MISS], [d(2), d(2), MISS]]))
    st = game.state()
    assert st["pressure_target"] == 160 and st["score"] == 27 + 2 + 8 and st["pressure_met"] is False
