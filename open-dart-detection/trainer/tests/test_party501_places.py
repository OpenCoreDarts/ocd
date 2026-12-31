"""Party 501, "Play for 2nd and 3rd place": the winner is settled, the others play on for the next
place, three turns each at the most. Also who ranks where: by the darts that decide a place, and
without a finish by the points left."""
from __future__ import annotations

import pytest

from trainer.game_resume import replay_game
from trainer.games.multiplayer import MultiPlayer
from trainer.tests.test_party501_catch_up import (
    OPEN, SIX_DARTS, _board, _ends, _finished, _game, _hold, _play, _pull, _rows, _throw, _visit,
)

FOUR = ["ann", "bob", "cat", "dan"]
SIXTY, ONES, NOTHING = "S20 S20 S20", "S1 S1 S1", "- - -"


def _places(players=FOUR, catch_up=False, **cfg):
    return _game(players, places=True, catch_up=catch_up, **cfg)


def _ranks(g):
    return [(r["player"], r["rank"]) for r in g.state()["standings"]]


def _next(g):
    p = g.state().get("playing_for")
    return p and (p["place"], p["round"], p["rounds"])


# --- the first finish wins at once, then the places ---

def test_the_win_stands_and_the_others_play_for_second_place():
    g = _play(_places(), OPEN, OPEN, OPEN, OPEN)
    assert "playing_for" not in g.state() and g.state()["winner"] is None
    assert _visit(g, SIX_DARTS) is False
    st = g.state()
    assert (g.current_player, st["winner"], st["is_over"]) == ("bob", "ann", False)
    assert st["playing_for"] == {"place": 2, "round": 1, "rounds": 3,
                                 "decided": [{"place": 1, "players": ["ann"]}]}


def test_the_next_finish_takes_second_and_the_one_after_third_place():
    g = _play(_places(), OPEN, OPEN, OPEN, OPEN, SIX_DARTS, SIX_DARTS)
    assert (g.current_player, _next(g)) == ("cat", (3, 1, 3))
    assert g.state()["playing_for"]["decided"] == [{"place": 2, "players": ["bob"]}]
    _play(g, SIXTY)
    assert _visit(g, SIX_DARTS) is True
    assert _ranks(g) == [("ann", 1), ("bob", 2), ("dan", 3), ("cat", 4)]
    assert g.state()["winner"] == "ann" and "playing_for" not in g.state()


def test_everybody_has_three_turns_for_a_place_then_the_points_left_decide():
    g = _play(_places(["ann", "bob", "cat"]), OPEN, OPEN, OPEN, SIX_DARTS)
    for n in (1, 2, 3):
        assert (g.current_player, _next(g)) == ("bob", (2, n, 3))
        _play(g, ONES)
        assert (g.current_player, _next(g)) == ("cat", (2, n, 3))
        if n < 3:
            _play(g, "S20 - -")
    assert _visit(g, "S20 - -") is True                # over on the last dart, not only on the pull
    assert _ranks(g) == [("ann", 1), ("cat", 2), ("bob", 3)]
    assert [r.get("left") for r in g.state()["standings"]] == [None, 61, 112]


def test_who_sits_after_the_winner_has_no_turn_more_than_the_others():
    g = _play(_places(["ann", "bob", "cat"]), OPEN, OPEN, OPEN, ONES, SIX_DARTS)
    turns = []
    while not g.is_over:
        turns.append(g.current_player)
        _visit(g, NOTHING)
    assert turns == ["cat", "ann"] * 3


def test_third_place_has_its_own_three_turns():
    g = _play(_places(), *[OPEN] * 4, SIX_DARTS, SIXTY, ONES, ONES, NOTHING, ONES, ONES)
    assert (g.current_player, _next(g)) == ("bob", (2, 3, 3))
    _play(g, "T20 S1")                                 # second place in the last turn for it
    for n in (1, 2, 3):
        assert (g.current_player, _next(g)) == ("cat", (3, n, 3))
        _play(g, ONES)
        assert _visit(g, NOTHING) is (n == 3)
    assert _ranks(g) == [("ann", 1), ("bob", 2), ("cat", 3), ("dan", 4)]


# --- with the catch-up round ---

def test_the_winner_is_known_after_the_catch_up_round_and_the_three_rounds_follow_it():
    g = _play(_places(["ann", "bob", "cat"], catch_up=True), OPEN, OPEN, OPEN, SIX_DARTS)
    assert g.state()["winner"] is None and _next(g) is None
    assert g.state()["catch_up_by"] == {"player": "ann", "darts": 6, "chance": True}
    _play(g, SIXTY)
    for s in ONES.split():
        g.apply_throw(_throw(s))
    assert g.state()["winner"] == "ann"                # cat's last dart settled it
    assert _next(g) == (2, 0, 3) and g.state()["playing_for"]["pull"] is True
    g.new_visit()
    assert (g.current_player, _next(g)) == ("bob", (2, 1, 3))
    assert "catch_up_by" not in g.state() and "pull" not in g.state()["playing_for"]
    for n in (1, 2, 3):
        _play(g, NOTHING)
        assert _visit(g, NOTHING) is (n == 3)
    assert _ranks(g) == [("ann", 1), ("bob", 2), ("cat", 3)]


def test_the_win_is_settled_as_soon_as_nobody_can_catch_up_and_the_round_goes_on():
    g = _play(_places(["ann", "bob", "cat"], catch_up=True), OPEN, NOTHING, NOTHING, SIX_DARTS)
    assert (g.current_player, g.state()["winner"], _next(g)) == ("bob", "ann", (2, 0, 3))
    assert "pull" not in g.state()["playing_for"]      # bob still throws this round
    _play(g, OPEN)                                     # their turn of the round counts
    assert g.games[1].score == 121 and _next(g) == (2, 0, 3)
    _play(g, NOTHING)
    assert (g.current_player, _next(g)) == ("bob", (2, 1, 3))


def test_second_place_from_the_catch_up_round_goes_straight_on_to_third():
    g = _play(_places(catch_up=True), OPEN, OPEN, OPEN, OPEN, SIXTY, ONES, ONES, ONES,
              "T20 S1", "T20 T19 S1", SIXTY)
    assert _visit(g, SIXTY) is False
    assert g.state()["playing_for"] == {"place": 3, "round": 1, "rounds": 3, "decided": [
        {"place": 1, "players": ["ann"]}, {"place": 2, "players": ["bob"]}]}


def test_a_shared_win_takes_second_place_away():
    g = _play(_places(catch_up=True), *[OPEN] * 4, SIX_DARTS, SIX_DARTS, ONES, ONES)
    st = g.state()
    assert (st["winner"], st["winners"], _next(g)) == ("ann", ["ann", "bob"], (3, 1, 3))
    assert _ranks(g) == [("ann", 1), ("bob", 1), ("cat", 3), ("dan", 3)]


def test_whoever_is_last_in_the_round_can_still_take_second_place():
    g = _play(_places(catch_up=True), *[OPEN] * 4, SIX_DARTS, SIXTY, SIXTY, SIXTY)
    assert _next(g) == (2, 1, 3)
    _play(g, "S20 T7 S20")                             # bob finishes with three darts
    st = g.state()
    assert (_next(g), st["catch_up_by"]) == ((2, 1, 3), {"player": "bob", "darts": 9, "chance": True})
    _play(g, "T20 S1")                                 # cat needs two
    assert _visit(g, NOTHING) is True
    assert _ranks(g) == [("ann", 1), ("cat", 2), ("bob", 3), ("dan", 4)]


def test_the_page_can_tell_who_has_no_chance_left_in_the_round():
    g = _play(_places(catch_up=True), OPEN, NOTHING, OPEN, OPEN, SIX_DARTS)
    assert (g.current_player, g.state()["catch_up_by"]["chance"]) == ("bob", False)
    _play(g, NOTHING)
    assert (g.current_player, g.state()["catch_up_by"]["chance"]) == ("cat", True)


# --- how many players it takes ---

def test_with_three_players_the_game_ends_with_second_place():
    g = _play(_places(["ann", "bob", "cat"]), OPEN, OPEN, OPEN, SIX_DARTS)
    assert _visit(g, SIX_DARTS) is True
    assert _ranks(g) == [("ann", 1), ("bob", 2), ("cat", 3)]


def test_with_three_players_the_last_one_may_still_catch_up():
    g = _play(_places(["ann", "bob", "cat"], catch_up=True), OPEN, OPEN, OPEN, SIX_DARTS, SIX_DARTS)
    assert g.is_over is False and g.current_player == "cat"
    assert _visit(g, SIX_DARTS) is True
    assert _ranks(g) == [("ann", 1), ("bob", 1), ("cat", 1)]


def test_two_players_have_no_place_to_play_for():
    g = _play(_places(["ann", "bob"]), OPEN, OPEN)
    assert g.places is False
    assert _visit(g, SIX_DARTS) is True


@pytest.mark.parametrize("cfg", [{}, {"places": False}])
def test_without_the_option_the_win_ends_the_game(cfg):
    g = _play(_game(FOUR, catch_up=False, **cfg), *[OPEN] * 4)
    assert _visit(g, SIX_DARTS) is True and g.state()["winner"] == "ann"


@pytest.mark.parametrize("bad", ["yes", 1, None, [True]])
def test_a_value_that_is_not_on_or_off_is_refused(bad):
    with pytest.raises(ValueError, match="places"):
        _game(FOUR, places=bad)


# --- a turn that was given away counts as three darts ---

def test_nobody_wins_by_skipping():
    g = _game(["ann", "bob"])
    g.skip_turn()                                      # ann gives round 1 away
    _play(g, OPEN, OPEN, SIXTY, SIX_DARTS)
    assert g.state()["catch_up_by"] == {"player": "ann", "darts": 9, "chance": True}
    assert g.state()["counted"] == [9, 6]
    assert _visit(g, "T20 S1") is True                 # bob: round 3 with two darts
    st = g.state()
    assert st["winner"] == "bob"
    assert [(r["player"], r["metric"]) for r in st["standings"]] == [("bob", 8), ("ann", 9)]
    assert [sub.metric for sub in g.games] == [6, 8]   # what goes to the lists: the darts thrown


def test_an_early_pull_is_a_whole_turn():
    g = _play(_game(["ann", "bob"]), "T20")
    assert g.state()["counted"] == [3, 0] and g.games[0].darts == 1
    g.apply_throw(_throw("S1"))
    assert g.state()["counted"] == [3, 1]


def test_a_bust_is_a_whole_turn():
    g = _game(["ann", "bob"])
    g.games[0].score = g.games[0].visit_start = 10
    _play(g, "T20")
    assert (g.games[0].score, g.games[0].darts, g.state()["counted"]) == (10, 1, [3, 0])


def test_the_same_last_turn_shares_the_win_whatever_was_skipped():
    g = _game(["ann", "bob"])
    g.skip_turn()
    _play(g, OPEN, OPEN, "S1 - -", SIX_DARTS)          # bob: 120 left
    assert _visit(g, "T20 S20 D20") is True
    assert g.state()["winners"] == ["ann", "bob"]
    assert [sub.metric for sub in g.games] == [6, 9]


# --- without a finish the points left decide ---

def test_players_without_a_finish_rank_by_the_points_they_have_left():
    g = _game(catch_up=False)
    g.skip_turn()                                      # ann: no dart, 301 left
    _play(g, SIXTY, OPEN)
    assert _ranks(g) == [("cat", 1), ("bob", 2), ("ann", 3)]
    assert [r["left"] for r in g.state()["standings"]] == [121, 241, 301]


def test_the_same_points_left_share_the_rank():
    g = _play(_game(catch_up=False), OPEN, SIXTY, SIXTY)
    assert _ranks(g) == [("ann", 1), ("bob", 2), ("cat", 2)]


def test_a_normal_501_ranks_the_others_by_points_left_too():
    g = MultiPlayer.init_from("x01", ["ann", "bob", "cat"], {"start": 301, "catch_up": True, "double_out": False})
    _play(g, "S20", OPEN, SIXTY)
    assert _ranks(g) == [("bob", 1), ("cat", 2), ("ann", 3)]


# --- skip, restart, and stopping early ---

def test_a_skipped_turn_is_one_of_the_three():
    g = _play(_places(["ann", "bob", "cat"]), OPEN, OPEN, OPEN, SIX_DARTS)
    for left in range(5, -1, -1):
        g.skip_turn()
        assert g.is_over is (left == 0)
    assert _ranks(g) == [("ann", 1), ("bob", 2), ("cat", 2)]


def test_a_restart_goes_on_with_the_same_place_and_round():
    visits = [OPEN, OPEN, OPEN, OPEN, SIX_DARTS, ONES, ONES, SIX_DARTS, ONES]
    cfg = {"players": FOUR, "start": 301, "double_out": False, "catch_up": False, "places": True,
           "skips": [{"after": 27, "from": 2, "to": 1}]}
    g = replay_game("party501", cfg, _rows(*visits))
    assert g.is_over is False
    st = g.state()
    assert (st["winner"], _next(g), g.current_player) == ("ann", (3, 2, 3), "bob")


def test_stopping_after_the_win_settles_the_open_places():
    g = _play(_places(), OPEN, OPEN, OPEN, OPEN)
    assert g.settle() is False and g.is_over is False  # nobody has won yet
    _play(g, SIX_DARTS, ONES, SIXTY)
    assert g.settle() is True
    assert g.is_over is True and g.state()["winner"] == "ann"
    assert _ranks(g) == [("ann", 1), ("cat", 2), ("bob", 3), ("dan", 4)]


def test_the_signed_result_says_whether_places_were_played_for():
    from trainer.result_event import _mode_params
    assert _mode_params(_places(), "party501")["places"] is True
    assert _mode_params(_game(), "party501")["places"] is False


# --- through the board itself ---

THREE = ["ann", "bob", "cat"]


def _decided(cl):
    return [(e["data"]["place"], e["data"]["players"])
            for e in cl.get("/events/recent").json()["events"] if e["type"] == "place_decided"]


def _ann_wins(cl, n):
    for v in [OPEN] * n + [SIX_DARTS]:
        view = _pull(cl, v)
    return view


def test_the_win_is_announced_at_once_and_the_end_of_the_game_once(mk_client):
    cl = _board(mk_client, FOUR, catch_up=False, places=True)
    view = _ann_wins(cl, 4)
    assert (view["state"]["winner"], view["state"]["is_over"]) == ("ann", False)
    assert _decided(cl) == [(1, ["ann"])] and _ends(cl) == [] and _finished(cl) == {}
    _pull(cl, SIX_DARTS)
    assert _decided(cl) == [(1, ["ann"]), (2, ["bob"])] and _ends(cl) == []
    _pull(cl, "S20")
    _pull(cl, SIX_DARTS)
    assert _decided(cl)[2:] == [(3, ["dan"])]
    assert [d["winner"] for d in _ends(cl)] == ["ann"]
    assert _finished(cl) == {0: 6, 1: 6, 2: 4, 3: 6}


@pytest.mark.parametrize("how", ["pull", "skip"])
def test_a_win_that_a_pull_or_a_skip_decides_is_announced_too(mk_client, how):
    cl = _board(mk_client, THREE, catch_up=True, places=True)
    _ann_wins(cl, 3)
    _pull(cl, "S20 S20 S20")
    assert _decided(cl) == []
    if how == "pull":
        _pull(cl, "S20")
    else:
        assert cl.post("/game/skip", json={}).status_code == 200
    assert _decided(cl) == [(1, ["ann"])] and _ends(cl) == []


def test_a_game_without_the_option_publishes_no_places(mk_client):
    cl = _board(mk_client, THREE, catch_up=False)
    _ann_wins(cl, 3)
    assert _decided(cl) == [] and len(_ends(cl)) == 1


def test_a_new_game_after_the_win_keeps_the_win(mk_client):
    cl = _board(mk_client, THREE, catch_up=False, places=True)
    _ann_wins(cl, 3)
    _pull(cl, "S20")
    run, stats = cl.app.state.ctx.st.run_id, cl.app.state.ctx.stats
    out = cl.post("/game/abandon", json={"reason": "new_game"}).json()
    assert out["cleared_finished"] is True and out["abandoned"] == []
    assert [d["winner"] for d in _ends(cl)] == ["ann"]
    assert not [e for e in cl.get("/events/recent").json()["events"] if e["type"] == "game_abandon"]
    rows = {r["run_id"]: r["status"] for r in stats.games()}
    assert [rows["%s-p%d" % (run, i)] for i in range(3)] == ["finished"] * 3


def test_before_anybody_has_won_a_new_game_abandons_as_ever(mk_client):
    cl = _board(mk_client, THREE, catch_up=False, places=True)
    _pull(cl, OPEN)
    out = cl.post("/game/abandon", json={"reason": "new_game"}).json()
    assert len(out["abandoned"]) == 3 and "cleared_finished" not in out and _ends(cl) == []


def test_the_game_can_stop_after_the_win_and_keep_its_result(mk_client):
    """End & see results: the same end as a new game gives it, but the finished board stays."""
    cl = _board(mk_client, FOUR, catch_up=False, places=True)
    _ann_wins(cl, 4)
    _pull(cl, "S20")
    out = cl.post("/game/settle", json={})
    assert out.status_code == 200
    state = out.json()["state"]
    assert (state["is_over"], state["winner"], "playing_for" in state) == (True, "ann", False)
    assert [r["player"] for r in state["standings"]][:2] == ["ann", "bob"]
    assert [d["winner"] for d in _ends(cl)] == ["ann"]
    st, stats = cl.app.state.ctx.st, cl.app.state.ctx.stats
    rows = {r["run_id"]: r["status"] for r in stats.games()}
    assert [rows["%s-p%d" % (st.run_id, i)] for i in range(4)] == ["finished"] * 4
    assert cl.post("/game/settle", json={}).status_code == 409          # it is over
    cl.post("/visit/new", json={})                                      # the last darts are pulled
    assert len(_ends(cl)) == 1 and cl.get("/status").json()["state"]["is_over"] is True


def test_darts_nobody_confirmed_are_not_in_a_result_that_was_stopped(mk_client):
    cl = _board(mk_client, THREE, catch_up=False, places=True)
    _ann_wins(cl, 3)
    left = cl.get("/status").json()["state"]["standings"][1]["left"]
    cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 103.0}})
    assert cl.app.state.ctx.st.held
    out = cl.post("/game/settle", json={}).json()
    assert out["state"]["is_over"] is True and out["state"]["standings"][1]["left"] == left
    assert cl.app.state.ctx.st.held == []


@pytest.mark.parametrize("how", ["/game/abandon", "/game/settle"])
def test_the_win_counts_while_its_dart_is_still_in_the_board(mk_client, how):
    """The page says so before anybody pulled, so the board has to keep it."""
    cl = _board(mk_client, THREE, catch_up=False, places=True)
    for _ in THREE:
        _pull(cl, OPEN)
    _hold(cl, SIX_DARTS)
    run, stats = cl.app.state.ctx.st.run_id, cl.app.state.ctx.stats
    assert cl.get("/status").json()["preview_state"]["winner"] == "ann"
    assert cl.post(how, json={}).status_code == 200
    assert [d["winner"] for d in _ends(cl)] == ["ann"] and _decided(cl) == [(1, ["ann"])]
    rows = {r["run_id"]: r["status"] for r in stats.games()}
    assert [rows["%s-p%d" % (run, i)] for i in range(3)] == ["finished"] * 3


def test_a_last_dart_that_is_still_in_the_board_ends_the_game_by_itself(mk_client):
    cl = _board(mk_client, THREE, catch_up=False, places=True)
    _ann_wins(cl, 3)
    _hold(cl, SIX_DARTS)                                # bob is second, and cat has nobody to play
    out = cl.post("/game/settle", json={})
    assert out.status_code == 200 and out.json()["state"]["is_over"] is True
    assert _finished(cl) == {0: 6, 1: 6, 2: 3} and len(_ends(cl)) == 1


def test_a_game_nobody_has_won_cannot_be_stopped_with_a_result(mk_client):
    cl = _board(mk_client, THREE, catch_up=False, places=True)
    _pull(cl, OPEN)
    out = cl.post("/game/settle", json={})
    assert out.status_code == 409 and "nobody has won" in out.json()["detail"]
    assert cl.get("/status").json()["state"]["is_over"] is False and _ends(cl) == []


def test_only_party501_can_be_stopped_with_a_result(mk_client):
    cl = mk_client()
    assert cl.post("/game/settle", json={}).status_code == 409          # no game at all
    assert cl.post("/game/new", json={"mode": "x01", "player": "ann", "config": {}}).status_code == 200
    assert cl.post("/game/settle", json={}).status_code == 409


# --- who is next ---

def test_the_board_says_who_throws_after_the_current_player():
    g = _places()
    assert g.state()["up_next"] == 1
    g.skip_turn()
    assert g.state()["up_next"] == 2
    g.set_sitting_out(2, True)
    assert g.state()["up_next"] == 3                    # whoever sits out is passed by


def test_whoever_has_finished_is_not_next_and_an_ended_game_has_no_next():
    g = _play(_places(["ann", "bob", "cat"]), OPEN, OPEN, OPEN, SIX_DARTS, ONES)
    assert g.current_player == "cat" and g.state()["up_next"] == 1      # ann has won
    assert g.settle() is True and "up_next" not in g.state()


def test_the_last_one_in_play_has_nobody_after_them():
    g = _places(["ann", "bob", "cat"])
    for seat in (1, 2):
        g.set_sitting_out(seat, True)
    assert "up_next" not in g.state()
