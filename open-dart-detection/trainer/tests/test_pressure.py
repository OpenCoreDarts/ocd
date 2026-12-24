"""Pressure at the route, the leaderboard and the result.

/game/new takes Pressure on one player's Checkout 121, Around the Clock or Bob's 27 and refuses it
anywhere else; Bob's 27 gets its score to beat from the player's best played-out run on this board
(100 without one), fixed in the config. A Pressure Checkout or Around the Clock never reaches the
leaderboard (other rules); a Pressure Bob's 27 does (same rules). The result says whether the stake
was met and, when not, offers the weakest double's practice as the forfeit."""
from types import SimpleNamespace

import pytest

from trainer.games.base import Throw
from trainer.stats.store import StatsStore


def _finished_bobs(s, run, player, score, busted=False, ts=1000.0, config=None):
    s.new_game(run, "bobs_27", config or {}, player, "rig", ts)
    s.finish_game(run, ts + 60, float(score), "higher_better",
                  {"game": "bobs_27", "score": score, "busted": busted, "is_over": True})


def _new(cl, mode, config, player="ann"):
    return cl.post("/game/new", json={"mode": mode, "player": player, "config": config})


def test_bobs_27_pressure_plays_to_the_best_played_out_run(tmp_path, mk_client):
    s = StatsStore(str(tmp_path))
    _finished_bobs(s, "r1", "ann", 160)
    _finished_bobs(s, "r2", "ann", 240, busted=True)        # a bust never counts
    _finished_bobs(s, "r3", "bob", 400)                     # someone else's
    _finished_bobs(s, "r4", "ann", 300, config={"stats_off": [True], "players": ["ann"]})
    cl = mk_client(stats_store=s)
    r = _new(cl, "bobs_27", {"players": ["ann"], "pressure": True})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["pressure"] is True and st["pressure_target"] == 160
    assert cl.app.state.test_hooks["st"].config["pressure_target"] == 160   # fixed for a resume


def test_bobs_27_pressure_without_a_played_out_run_plays_to_100(tmp_path, mk_client):
    r = _new(mk_client(), "bobs_27", {"players": ["cy"], "pressure": True})
    assert r.status_code == 200 and r.json()["state"]["pressure_target"] == 100


def test_checkout_and_around_the_clock_take_pressure(mk_client):
    cl = mk_client()
    assert _new(cl, "checkout", {"players": ["ann"], "pressure": True}).json()["state"]["pressure"] is True
    assert _new(cl, "around_the_clock", {"players": ["ann"], "pressure": True}).json()["state"]["step_backs"] == 0


@pytest.mark.parametrize("mode,config", [
    ("checkout", {"players": ["ann", "bob"], "pressure": True}),
    ("x01", {"players": ["ann"], "pressure": True}),
    ("shanghai", {"players": ["ann"], "pressure": True}),
])
def test_pressure_is_refused_where_it_means_nothing(mk_client, mode, config):
    assert _new(mk_client(), mode, config).status_code == 400


def _record(game):
    from trainer.pipeline.score import record_highscore
    posted, finished = [], []
    st = SimpleNamespace(game=game, run_id="run-1", player="ann", config={"pressure": True})
    stats = SimpleNamespace(finish_game=lambda **kw: finished.append(kw))
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=lambda *a, **k: posted.append(a), stats_safe=lambda fn: fn(),
        stats=stats, submitter=None, player_is_guest=lambda n: False, elog=lambda *a, **k: None)))
    return posted, finished


def test_a_pressure_checkout_or_clock_run_never_reaches_the_leaderboard_but_bobs_27_does():
    from trainer.games.around_the_clock import AroundTheClock
    from trainer.games.bobs_27 import Bobs27
    from trainer.games.checkout import Checkout
    co = Checkout(rounds=1, pressure=True)
    co.apply_throw(Throw("S1", 1, "single"))
    co.apply_throw(Throw("D20", 20, "double"))
    clock = AroundTheClock(bull_finish=False, pressure=True)
    for n in range(1, 21):
        clock.apply_throw(Throw("S%d" % n, n, "single"))
    bobs = Bobs27(pressure=True, pressure_target=10)
    for _ in range(21):
        for _ in range(3):
            bobs.apply_throw(Throw("MISS", 0, "miss"))
            if bobs.is_over:
                break
        if bobs.is_over:
            break
    for g in (co, clock):
        assert g.is_over
        posted, finished = _record(g)
        assert finished and posted == [], g.name
    plain = Checkout(rounds=1)
    plain.apply_throw(Throw("S1", 1, "single"))
    plain.apply_throw(Throw("D20", 20, "double"))
    assert _record(plain)[0], "a plain Checkout 121 still posts"
    assert bobs.is_over and _record(bobs)[0], "a Pressure Bob's 27 posts: its rules did not change"


def _pressure_game(s, run, mode, summary, player="ann"):
    s.new_game(run, mode, {"players": [player], "pressure": True}, player, "rig", 5000.0)
    s.add_throw(run_id=run, round_idx=1, dart_in_visit=1, captured_ts=5001.0, score="S20", sector=20,
                ring="single", x_mm=0.0, y_mm=50.0, proposed_mm={"x": 0.0, "y": 50.0}, source="model",
                corrected=False, late_add=False, context={"thrower": player}, model_version="m1")
    s.finish_game(run, 5100.0, 1.0, "higher_better", {"game": mode, "is_over": True, **summary})


def test_the_result_says_whether_the_stake_was_met_and_a_miss_offers_its_forfeit(tmp_path):
    from trainer.stats.recap import build_recap
    s = StatsStore(str(tmp_path))
    _pressure_game(s, "c1", "checkout", {"restarts": 0, "checkouts": 4, "best_streak": 4})
    _pressure_game(s, "a1", "around_the_clock", {"step_backs": 2})
    _pressure_game(s, "b1", "bobs_27", {"score": 120, "pressure_target": 160, "pressure_met": False,
                                        "busted": False})
    met = build_recap(s, "c1")["by_player"]["ann"]["pressure"]
    assert met == {"passed": True, "text": "Pressure: no resets · 4 checkouts"}
    clock = build_recap(s, "a1")["by_player"]["ann"]["pressure"]
    assert clock["passed"] is False and clock["text"] == "Pressure: 2 step-backs"
    f = clock["forfeit"]
    assert f["double"] == "D16" and f["text"] == "Forfeit: 30 darts at D16"     # no doubles history
    assert f["drill"] == {"mode": "checkout_routes", "label": "Forfeit: 30 darts at D16",
                          "config": {"routes": "D16,D16,D16", "rounds": 10}}
    short = build_recap(s, "b1")["by_player"]["ann"]["pressure"]
    assert short["text"] == "Short of the target (120 vs 160)" and short["forfeit"]


def test_the_forfeit_is_the_players_lowest_double(tmp_path, monkeypatch):
    import trainer.stats.practice as P
    from trainer.stats.pressure import pressure_for
    monkeypatch.setattr(P, "_lowest_double", lambda store, games, player: {"double": "D12"})
    s = StatsStore(str(tmp_path))
    game = {"mode": "checkout", "status": "finished", "config": {"pressure": True},
            "summary": {"restarts": 3, "checkouts": 5, "best_streak": 2}}
    out = pressure_for(s, "ann", game)
    assert out is not None
    assert out["text"] == "Pressure: best streak 2 · 3 resets"
    assert out["forfeit"]["drill"]["config"]["routes"] == "D12,D12,D12"


def test_a_plain_game_and_an_unfinished_one_have_no_pressure_line(tmp_path):
    from trainer.stats.pressure import pressure_for
    s = StatsStore(str(tmp_path))
    assert pressure_for(s, "ann", {"mode": "checkout", "status": "finished", "config": {}}) is None
    assert pressure_for(s, "ann", {"mode": "checkout", "status": "active", "config": {"pressure": True}}) is None
    bust = {"mode": "bobs_27", "status": "finished", "config": {"pressure": True},
            "summary": {"score": -4, "pressure_target": 100, "busted": True, "pressure_met": False}}
    out = pressure_for(s, "ann", bust)
    assert out is not None and out["text"] == "Bust — the target was 100"
