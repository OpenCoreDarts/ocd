"""Beat the Score and Scram at the route: POST /game/new starts them with their options,
builds them as shared-state games (never MultiPlayer), and refuses the player counts they do not
play with a 400."""
import pytest

from trainer.games.multiplayer import MultiPlayer


def _new(cl, mode, config):
    return cl.post("/game/new", json={"mode": mode, "config": config})


def test_beat_score_starts_with_its_lives(mk_client):
    cl = mk_client()
    r = _new(cl, "beat_score", {"players": ["Ann", "Bob", "Cy"], "lives": 5})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["game"] == "beat_score" and st["lives"] == [5, 5, 5] and st["bar"] == 0


@pytest.mark.parametrize("config", [{"players": ["Ann"]}, {"players": ["Ann", "Bob"], "lives": 4},
                                    {"players": ["a", "b", "c", "d", "e"]}])
def test_beat_score_refuses_what_it_does_not_play(mk_client, config):
    r = _new(mk_client(), "beat_score", config)
    assert r.status_code in (400, 422)            # five players: the request model refuses (422)


def test_scram_starts_two_players_and_2v2_teams(mk_client):
    cl = mk_client()
    r = _new(cl, "scram", {"players": ["Ann", "Bob"], "targets": "all20"})
    assert r.status_code == 200, r.text
    assert r.json()["state"]["targets"] == list(range(20, 0, -1))
    r = _new(cl, "scram", {"players": ["Ann", "Cat", "Bob", "Dan"],
                           "teams": [["Ann", "Cat"], ["Bob", "Dan"]]})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["players"] == ["Ann", "Bob", "Cat", "Dan"] and st["teams"] == [["Ann", "Cat"], ["Bob", "Dan"]]
    assert st["blocker_side"] == 0 and st["target_label"] == "15–20 + Bull"


@pytest.mark.parametrize("config", [{"players": ["Ann"]}, {"players": ["Ann", "Bob", "Cy"]},
                                    {"players": ["Ann", "Bob", "Cy", "Dan"]},
                                    {"players": ["Ann", "Bob"], "targets": "bobs"}])
def test_scram_refuses_what_it_does_not_play(mk_client, config):
    assert _new(mk_client(), "scram", config).status_code == 400


def test_both_are_shared_state_games():
    from types import SimpleNamespace

    from trainer.pipeline.core import Pipeline
    pipe = Pipeline.__new__(Pipeline)
    pipe.ctx = SimpleNamespace(identity=None)
    for mode, cfg in (("beat_score", {"players": ["Ann", "Bob", "Cy"]}),
                      ("scram", {"players": ["Ann", "Bob"]})):
        g = pipe.build_game(mode, cfg)
        assert not isinstance(g, MultiPlayer) and g.name == mode


# ---- through the pipeline (batch review, as on a board): hold → pull → the game ----------------

def _pipe(tmp_path, monkeypatch, mode, config, labels):
    from fastapi.testclient import TestClient

    from trainer.games.board_coords import bed_center_mm
    from trainer.server import create_app
    from trainer.tests._clock import FakeClock
    from trainer.tests.test_batch_review import FixedModel
    from trainer.tests.test_multi_dart import _Mon
    monkeypatch.setenv("DT_STEP3", "off")
    mon = _Mon()
    app = create_app(str(tmp_path), capture_fn=lambda: mon.board_now, ts_fn=lambda: "1",
                     throw_source=FixedModel(*[bed_center_mm(x) for x in labels]), monitor=mon,
                     batch_review=True)
    cl = TestClient(app)
    r = cl.post("/game/new", json={"mode": mode, "config": config})
    assert r.status_code == 200, r.text
    pipe = cl.app.state.test_hooks["pipe"]
    clock = FakeClock(monkeypatch)
    clock.advance(3.0)
    pipe.decide_once()
    return pipe, mon, clock


def _visit(pipe, mon, clock, n):
    """n darts land one by one, then the pull."""
    from trainer.tests.test_game_over_board import _dart, _pull
    for k in range(1, n + 1):
        _dart(pipe, mon, clock, k)
    _pull(pipe, mon, clock)


def test_scram_a_dart_after_the_half_ends_is_not_held_and_the_pull_swaps(tmp_path, monkeypatch):
    from trainer.tests.test_game_over_board import _dart, _pull
    labels = ["S20", "S19", "S18", "S3", "S3", "S3", "S17", "S16", "S15", "S3", "S3", "S3",
              "BULL", "T20", "S20"]
    pipe, mon, clock = _pipe(tmp_path, monkeypatch, "scram", {"players": ["Ann", "Bob"]}, labels)
    for _ in range(4):
        _visit(pipe, mon, clock, 3)
    _dart(pipe, mon, clock, 1)                    # the bull: the last target closes
    assert pipe.visit_closed()
    _dart(pipe, mon, clock, 2)                    # Ann's next dart is no dart of this visit
    assert len(pipe.st.held) == 1
    _pull(pipe, mon, clock)
    st = pipe.st.game.state()
    assert st["half"] == 2 and st["current_player"] == "Bob" and st["scores"] == [0, 0]
    assert not pipe.st.game.is_over


def test_beat_score_a_one_dart_pull_costs_the_last_life_and_ends_the_game(tmp_path, monkeypatch):
    labels = ["T20", "T20", "T20", "S3", "S20", "S20", "S20", "S3", "S20", "S20", "S20", "S3"]
    pipe, mon, clock = _pipe(tmp_path, monkeypatch, "beat_score", {"players": ["Ann", "Bob"]}, labels)
    for n in (3, 1, 3, 1, 3):
        _visit(pipe, mon, clock, n)
    assert pipe.st.game.lives == [3, 1] and not pipe.st.game.is_over
    _visit(pipe, mon, clock, 1)                   # Bob's last life goes at the pull
    assert pipe.st.game.is_over and pipe.st.finished
    assert pipe.st.game.state()["winner"] == "Ann"
