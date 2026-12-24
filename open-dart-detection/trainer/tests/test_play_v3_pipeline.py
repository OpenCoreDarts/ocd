"""Golf and pin-sniper checks that need the pipeline, which imports OpenCV.

Moved out of trainer/games/tests (test_golf.py, test_pin_sniper.py): those run in CI's core job,
which deliberately has no OpenCV. games/tests/test_core_needs_no_opencv.py keeps it that way."""
from __future__ import annotations

from types import SimpleNamespace

from trainer.games.multiplayer import MultiPlayer
from trainer.games.tests.test_pin_sniper import _play, at_pin, g


def test_build_game_wraps_golf_in_multiplayer():
    """Critical: golf must NOT sit in SHARED_STATE_PARTY_MODES or 2–4p breaks."""
    from types import SimpleNamespace
    from trainer.pipeline.core import Pipeline

    pipe = Pipeline.__new__(Pipeline)
    pipe.ctx = SimpleNamespace(identity=None)
    g2 = pipe.build_game("golf", {"players": ["Ann", "Bob"], "holes": 3})
    assert isinstance(g2, MultiPlayer)
    assert g2.base == "golf" and len(g2.games) == 2

    g_party = pipe.build_game("gotcha", {"players": ["Ann", "Bob"], "target": 301})
    assert not isinstance(g_party, MultiPlayer)
    assert g_party.name == "gotcha"


def test_build_game_does_not_wrap_multiplayer():
    """Shared-state: 2–4p must NOT go through MultiPlayer."""
    from trainer.pipeline.core import Pipeline

    pipe = Pipeline.__new__(Pipeline)
    pipe.ctx = SimpleNamespace(identity=None)
    game = pipe.build_game("pin_sniper", {
        "players": ["Ann", "Bob", "Cy"], "rounds": 1, "targets": ["BULL"],
    })
    assert game.name == "pin_sniper"
    assert not hasattr(game, "games")
    assert len(game.players) == 3


def test_record_highscore_never_boards():
    from trainer.pipeline.score import record_highscore

    posted, finished = [], []
    game = g(players=["Ann", "Bob"], rounds=1, targets=["BULL"])
    _play(game, [at_pin("BULL", dy=1), at_pin("BULL", dy=50)])
    assert game.is_over
    st = SimpleNamespace(
        game=game, run_id="run-pin", player="Ann",
        config={"players": ["Ann", "Bob"], "rounds": 1, "targets": ["BULL"]})
    stats = SimpleNamespace(finish_game=lambda **kw: finished.append(kw))
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=posted.append,
        stats_safe=lambda fn: fn(), stats=stats, submitter=None,
        player_is_guest=lambda n: False, elog=lambda *a, **k: None)))
    assert finished
    assert posted == []
