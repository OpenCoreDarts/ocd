"""The pipeline reads a 2v2 team game's stats_off by seat after the throw-order remap.

Moved out of trainer/games/tests/test_teams_2v2.py: trainer.pipeline imports OpenCV, which CI's
core job (the one that runs games/tests) deliberately does not install (0.11.78)."""
from trainer.games.teams import TeamGame
from trainer.pipeline.score import seat_stats_off

TEAMS = [["Ann", "Cat"], ["Bob", "Dan"]]


def test_the_pipeline_reads_stats_off_by_seat_after_the_team_remap():
    g = TeamGame.init_from("x01", {
        "players": ["Ann", "Cat", "Bob", "Dan"], "teams": TEAMS, "start": 501,
        "stats_off": [False, True, False, False],   # Cat OFF at wire index 1
    })
    assert seat_stats_off(g.config, g.players, "Cat") is True
    assert seat_stats_off(g.config, g.players, "Bob") is False
