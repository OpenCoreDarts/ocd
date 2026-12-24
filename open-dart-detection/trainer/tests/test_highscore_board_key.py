"""A game whose config changes the achievable metric declares `board_key`; the highscore
payload keys on it, never on the bare name ("these maybe change the
highscores"). The local board sorts the whole list by the FIRST row's metric_kind and central
interleaves per row — one foreign row wrecks a board both ways."""
from types import SimpleNamespace

from trainer.games.checkout_routes import CheckoutRoutes
from trainer.games.treble_test import TrebleTest, TrebleUntil
from trainer.pipeline.events import highscore_payload


def _st(g):
    return SimpleNamespace(game=g, player="ann", run_id="r1", config={})


def test_payload_uses_the_name_when_no_board_key_is_declared():
    g = SimpleNamespace(name="count_up", metric=7.0, metric_kind="higher_better", state=lambda: {})
    assert highscore_payload(_st(g), "rig")["game_mode"] == "count_up"


def test_payload_uses_board_key_when_declared():
    assert highscore_payload(_st(CheckoutRoutes.init({})), "rig")["game_mode"] == "checkout_routes"
    custom = CheckoutRoutes.init({"routes": [[20, 20, 20]]})
    assert highscore_payload(_st(custom), "rig")["game_mode"] == "checkout_routes_custom"
    assert highscore_payload(_st(TrebleTest.init({})), "rig")["game_mode"] == "treble20"
    assert highscore_payload(_st(TrebleUntil.init({})), "rig")["game_mode"] == "treble20_until"


def test_payload_posts_board_metric_when_declared():
    """Bob's 27 ranks by how far you got, then points — the leaderboard row carries the
    composite, the game's own metric (stats, recap) stays plain points."""
    from trainer.games.bobs_27 import Bobs27
    from trainer.games.base import Throw
    g = Bobs27.init({})
    for _ in range(15):
        g.apply_throw(Throw("MISS", 0, "miss"))
    p = highscore_payload(_st(g), "rig")
    assert p["game_mode"] == "bobs_27_reach"
    assert p["metric"] == g.board_metric != g.metric
