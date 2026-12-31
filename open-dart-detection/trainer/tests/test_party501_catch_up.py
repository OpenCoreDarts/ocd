"""Party 501's catch-up round: whoever has not thrown in the round of the first checkout still
gets that turn, and the fewest darts win. Two players with the same number of darts share the win."""
from __future__ import annotations

import pytest

from trainer.game_resume import replay_game
from trainer.games.base import Ring, Throw
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game
from trainer.tests.test_party501 import _frames

RINGS: dict[str, Ring] = {"T": "triple", "D": "double", "S": "single"}
THREE = ["ann", "bob", "cat"]
# 301, any dart may finish: 180, then what is left of 121
OPEN, SIX_DARTS = "T20 T20 T20", "T20 T20 S1"


def _throw(s):
    return Throw("MISS", None, "miss") if s == "-" else Throw(s, int(s[1:]), RINGS[s[0]])


def _game(players=THREE, **cfg):
    return make_game("party501", {"players": list(players), "start": 301, "double_out": False,
                                  "catch_up": True, **cfg})


def _visit(g, darts):
    """One visit and its pull; True when the game ended on one of the darts."""
    for s in darts.split():
        g.apply_throw(_throw(s))
        if g.is_over:
            return True
    g.new_visit()
    return False


def _play(g, *visits):
    for v in visits:
        assert _visit(g, v) is False
    return g


def test_the_players_after_the_first_checkout_still_throw_that_round():
    g = _play(_game(), OPEN, OPEN, OPEN, SIX_DARTS)
    assert g.is_over is False and g.current_player == "bob"
    assert g.state()["catch_up_by"] == {"player": "ann", "darts": 6, "chance": True}
    assert g.state()["winner"] is None
    assert _visit(g, "S20 S20 S20") is False
    assert g.is_over is False and g.current_player == "cat"
    assert _visit(g, "S20 S20 S20") is True
    assert g.state()["winner"] == "ann" and "catch_up_by" not in g.state()


def test_players_before_the_first_checkout_do_not_throw_again():
    g = _play(_game(), OPEN, OPEN, OPEN, "S20 S20 S20", "S20 S20 S20")
    assert _visit(g, SIX_DARTS) is True              # cat is the last of the round
    assert g.state()["winner"] == "cat"


def test_it_ends_at_once_when_nobody_left_can_finish():
    g = _play(_game(), OPEN, "- - -", "- - -")
    assert _visit(g, SIX_DARTS) is True              # bob and cat still have 301
    assert g.state()["winner"] == "ann"


def test_a_last_visit_that_cannot_finish_any_more_ends_it():
    g = _play(_game(["ann", "bob"]), OPEN, OPEN, SIX_DARTS)
    g.apply_throw(_throw("S1"))                      # bob needs 120 with two darts
    assert g.is_over is False
    g.apply_throw(_throw("S20"))
    assert g.is_over is True and g.state()["winner"] == "ann"


def test_off_or_not_set_the_first_checkout_ends_the_game():
    for cfg in ({"catch_up": False}, None):
        g = _game(**cfg) if cfg else make_game(
            "party501", {"players": THREE, "start": 301, "double_out": False})
        _play(g, OPEN, OPEN, OPEN)
        assert _visit(g, SIX_DARTS) is True and g.state()["winner"] == "ann"


@pytest.mark.parametrize("bad", ["yes", 1, None, [True, True, True]])
def test_a_value_that_is_not_on_or_off_is_refused(bad):
    with pytest.raises(ValueError, match="catch_up"):
        _game(catch_up=bad)


def test_the_fewest_darts_win_whoever_was_first():
    # ann finishes with her ninth dart, bob after her with his seventh
    g = _play(_game(["ann", "bob"]), OPEN, OPEN, "S20 S20 T20", "T20 T20 -", "S1 S10 S10")
    assert g.current_player == "bob"
    assert _visit(g, "S1") is True
    st = g.state()
    assert st["winner"] == "bob" and "winners" not in st
    assert [(r["player"], r["rank"], r["metric"]) for r in st["standings"]] == [("bob", 1, 7), ("ann", 2, 9)]


def test_the_same_number_of_darts_shares_the_win():
    g = _play(_game(), OPEN, OPEN, OPEN, SIX_DARTS, "S20 S20 S20")
    assert _visit(g, SIX_DARTS) is True
    st = g.state()
    assert st["winners"] == ["ann", "cat"] and st["winner"] == "ann"
    assert [(r["player"], r["rank"]) for r in st["standings"]] == [("ann", 1), ("cat", 1), ("bob", 3)]


def test_a_normal_501_still_names_one_winner():
    g = MultiPlayer.init_from("x01", ["ann", "bob"], {"start": 40, "catch_up": True})
    g.apply_throw(_throw("D20"))
    g.new_visit()
    g.apply_throw(_throw("D20"))
    st = g.state()
    assert g.is_over and st["winner"] == "ann" and "winners" not in st
    assert [r["rank"] for r in st["standings"]] == [1, 2]


def test_a_skipped_turn_is_that_players_turn_of_the_round():
    g = _game()
    g.skip_turn()                                    # ann passes round 1
    _play(g, OPEN, OPEN, OPEN, "S20 S20 S20", "S20 S20 S20", SIX_DARTS)
    assert g.current_player == "bob"                 # round 3 goes on: bob, then cat
    _play(g, "- - -")
    assert g.current_player == "cat"
    assert _visit(g, "- - -") is True
    assert g.state()["winner"] == "ann"


def test_skipping_in_the_catch_up_round_gives_that_turn_away():
    g = _play(_game(), OPEN, OPEN, OPEN, SIX_DARTS)
    assert g.can_skip() is True
    g.skip_turn()
    assert g.is_over is False and g.current_player == "cat"
    g.skip_turn()
    assert g.is_over is True and g.can_skip() is False
    assert g.state()["winner"] == "ann"


def test_the_only_player_left_may_skip_too():
    g = _play(_game(["ann", "bob"]), OPEN, OPEN, SIX_DARTS)
    assert g.skip_turn() == {"after": 9, "from": 1, "to": 1}
    assert g.is_over is True


def test_everyone_finishes_by_their_own_rules():
    g = _game(["ann", "bob"], start=[501, 301], double_out=[True, False])
    _play(g, OPEN, OPEN, OPEN, "S20 S20 S20", "T20 T19 D12")
    assert g.current_player == "bob"                 # 61 left, any dart may finish
    assert _visit(g, "T20 S1") is True
    assert g.state()["winner"] == "bob"


def _rows(*visits):
    out = []
    for r, visit in enumerate(visits, 1):
        for s in visit.split():
            t = _throw(s)
            out.append({"round_idx": r, "score": t.score, "sector": t.sector, "ring": t.ring})
    return out


def test_a_restart_in_the_catch_up_round_goes_on_with_the_same_player():
    cfg = {"players": THREE, "start": 301, "double_out": False, "catch_up": True,
           "skips": [{"after": 12, "from": 1, "to": 2}]}
    g = replay_game("party501", cfg, _rows(OPEN, OPEN, OPEN, SIX_DARTS))
    assert g.is_over is False and g.current_player == "cat"
    assert g.state()["catch_up_by"] == {"player": "ann", "darts": 6, "chance": True}
    cfg["skips"].append({"after": 12, "from": 2, "to": 1})
    assert replay_game("party501", cfg, _rows(OPEN, OPEN, OPEN, SIX_DARTS)).is_over is True


# --- through the board itself: how the game ends, and what is written then ---

MM = {"T20": (0.0, 103.0), "S1": (15.45, 47.55), "S20": (0.0, 50.0), "-": (0.0, 200.0)}


def _board(mk_client, players=THREE, **cfg):
    cl = mk_client(_frames, batch_review=True)
    r = cl.post("/game/new", json={"mode": "party501", "player": players[0], "config": {
        "players": list(players), "start": 301, "double_out": False, "catch_up": True, **cfg}})
    assert r.status_code == 200, r.text
    return cl


def _hold(cl, darts):
    for s in darts.split():
        x, y = MM[s]
        r = cl.post("/review/add", json={"contact_mm": {"x": x, "y": y}})
        assert r.status_code == 200, r.text


def _pull(cl, darts):
    _hold(cl, darts)
    r = cl.post("/visit/new", json={})
    assert r.status_code == 200, r.text
    return r.json()


def _ends(cl):
    return [e["data"] for e in cl.get("/events/recent").json()["events"] if e["type"] == "game_over"]


def _finished(cl):
    """run suffix -> metric, of every row this game finished."""
    stats = cl.app.state.ctx.stats
    run = cl.app.state.ctx.st.run_id
    rows = {r["run_id"]: r for r in stats.games()}
    return {i: rows["%s-p%d" % (run, i)]["metric"] for i in range(len(rows))
            if rows.get("%s-p%d" % (run, i), {}).get("status") == "finished"}


def _to_the_last_round(cl):
    for v in (OPEN, OPEN, OPEN, SIX_DARTS):
        view = _pull(cl, v)
    assert view["state"]["is_over"] is False and _ends(cl) == [] and _finished(cl) == {}


def test_a_pull_that_ends_the_catch_up_round_ends_the_game(mk_client):
    cl = _board(mk_client)
    _to_the_last_round(cl)
    _pull(cl, "S20")                                 # bob pulls after one dart
    assert _pull(cl, "S20")["state"]["winner"] == "ann"
    assert [d["winner"] for d in _ends(cl)] == ["ann"]
    assert _finished(cl) == {0: 6, 1: 4, 2: 4}


def test_a_skip_that_ends_the_catch_up_round_ends_the_game(mk_client):
    cl = _board(mk_client)
    _to_the_last_round(cl)
    assert cl.post("/game/skip", json={}).json()["next"] == "cat"
    body = cl.post("/game/skip", json={}).json()
    assert body["next"] is None and body["skipped"] == "cat"
    assert body["state"]["is_over"] is True and body["state"]["winner"] == "ann"
    assert [d["winner"] for d in _ends(cl)] == ["ann"]
    assert _finished(cl) == {0: 6, 1: 3, 2: 3}
    assert cl.post("/game/skip", json={}).status_code == 409


def test_a_last_dart_that_misses_names_the_winner_once(mk_client):
    cl = _board(mk_client)
    _to_the_last_round(cl)
    _pull(cl, "- - -")
    assert _pull(cl, "- - -")["state"]["winner"] == "ann"
    assert [d["winner"] for d in _ends(cl)] == ["ann"]
    assert _finished(cl) == {0: 6, 1: 6, 2: 4}       # 121 cannot be finished with two darts


def test_a_later_checkout_names_the_winner_of_the_game(mk_client):
    cl = _board(mk_client)
    _to_the_last_round(cl)
    _pull(cl, "- - -")
    _pull(cl, SIX_DARTS)
    assert [(d["winner"], d["winners"]) for d in _ends(cl)] == [("ann", ["ann", "cat"])]


def test_the_undone_pull_of_the_last_visit_opens_the_game_again(mk_client):
    cl = _board(mk_client)
    _to_the_last_round(cl)
    _pull(cl, "S20")
    cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 50.0}})
    pipe, st = cl.app.state.test_hooks["pipe"], cl.app.state.ctx.st
    pipe.do_takeout(_frames(), "test_pull", {"empty_change": 0})
    assert st.finished is True
    assert cl.post("/visit/resume", json={}).status_code == 200
    assert st.finished is False and st.game.is_over is False and st.game.current_player == "cat"


def test_the_signed_result_says_whether_there_was_a_catch_up_round():
    from trainer.result_event import _mode_params
    assert _mode_params(_game(), "party501")["catch_up"] is True
    assert _mode_params(_game(catch_up=False), "party501")["catch_up"] is False


@pytest.mark.parametrize("left, out, can", [
    (170, False, True), (160, False, True), (41, False, True), (171, False, False), (169, False, False),
    (160, True, True), (161, True, False), (170, True, False), (2, True, True), (1, False, False)])
def test_who_still_needs_their_double_in_can_finish_with_the_darts_after_it(left, out, can):
    """The first dart opens on a double and counts, the other two finish."""
    from trainer.games.x01 import X01
    assert X01(start=left, double_in=True, double_out=out).can_finish() is can


def test_the_round_waits_for_somebody_who_can_open_and_finish():
    g = _game(["ann", "bob"], start=170, double_in=True)
    assert _visit(g, "D20 T20 T20") is False                          # 160: ten are left
    assert _visit(g, "- - -") is False
    assert _visit(g, "S10") is False and g.is_over is False           # bob opens on the bull and has 120 after it
    assert g.state()["catch_up_by"]["chance"] is True
