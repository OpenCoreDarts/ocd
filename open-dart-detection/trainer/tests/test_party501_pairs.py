"""Party 501 in pairs: one score each, the partners throw in turns."""
from __future__ import annotations

import copy
import json

import pytest

from trainer.game_resume import replay_game
from trainer.games.base import Game, Ring, Throw
from trainer.games.registry import make_game
from trainer.tests.test_chalk_view import _visit

SIX = ["Ann", "Bob", "Cat", "Dan", "Eve", "Kim"]                   # in throw order
THREE = [["Ann", "Dan"], ["Bob", "Eve"], ["Cat", "Kim"]]
PAIRS = ["Ann + Dan", "Bob + Eve", "Cat + Kim"]


def _g(teams=None, **cfg):
    teams = teams or THREE
    return make_game("party501", {"teams": teams, "players": [p for pair in teams for p in pair], **cfg})


RINGS: dict[str, Ring] = {"T": "triple", "D": "double", "S": "single"}


def _throw(g, *scores, pull=True):
    for s in scores:
        ring = RINGS.get(s[0], "miss")
        g.apply_throw(Throw(s, int(s[1:]) if ring != "miss" else None, ring))
    if pull:
        g.new_visit()


def _left(g, *points):
    """The pairs' scores, so a test starts where it gets interesting."""
    for sub, left in zip(g.games, points):
        sub.score = left


def test_three_pairs_throw_in_turn_and_the_partners_take_turns():
    g = _g()
    assert isinstance(g, Game)
    assert g.name == "party501" and g.players == SIX and len(g.games) == 3
    order = []
    for _ in range(12):
        order.append(g.current_player)
        assert g.players[g.cur] == g.current_player and g.cur % 3 == g.current_team
        _throw(g, "S1", "S1", "S1")
    assert order == SIX * 2
    assert [sub.score for sub in g.games] == [501 - 12] * 3


def test_the_state_names_the_thrower_and_keeps_one_score_per_pair():
    g = _g()
    _throw(g, "T20", "T20", "T20")
    s = g.state()
    assert (s["players"], s["teams"], s["current"], s["current_player"]) == (SIX, THREE, 1, "Bob")
    assert s["current_team"] == 1 and "per_player" not in s
    assert [p["score"] for p in s["per_team"]] == [321, 501, 501]
    assert [r["player"] for r in s["standings"]] == PAIRS
    assert s["can_sit_out"] == [0, 1, 2]                           # by pair
    assert s["players"][s["up_next"]] == "Cat"
    _throw(g, "MISS", "MISS", "MISS")
    _throw(g, "MISS", "MISS", "MISS")
    s = g.state()
    assert s["current_player"] == "Dan" and s["per_team"][0]["score"] == 321
    assert s["players"][s["up_next"]] == "Eve"


def test_the_card_keeps_the_thrower_until_the_darts_are_pulled():
    g = _g()
    _throw(g, "S1", "S1", "S1", pull=False)
    assert g.current_player == "Ann" and g.display_current == g.state()["current"] == 0
    g.new_visit()
    assert g.current_player == "Bob"


def test_a_checkout_wins_for_the_pair():
    g = _g()
    _left(g, 40, 501, 501)
    _throw(g, "D20", pull=False)
    s = g.state()
    assert g.is_over and s["winner"] == "Ann + Dan" and s["winner_team"] == 0
    assert g.current_player is None and s["current_team"] is None


def test_a_skipped_turn_was_this_partners_turn():
    g = _g()
    entry = g.skip_turn()
    assert (entry["from"], entry["to"]) == (0, 1) and g.current_player == "Bob"
    _throw(g, "S1", "S1", "S1")
    _throw(g, "S1", "S1", "S1")
    assert g.current_player == "Dan"                 # not Ann again: the pair's first turn is over
    g.skip_turn()
    g.undo_skip()
    assert g.current_player == "Dan"


def test_a_pair_sits_out_together_and_comes_back_in_the_round_it_is():
    g = _g()
    g.set_sitting_out(1, True)
    assert g.state()["sitting_out"] == [1]
    seen = []
    for _ in range(4):
        seen.append(g.current_player)
        _throw(g, "S1", "S1", "S1")
    assert seen == ["Ann", "Cat", "Dan", "Kim"]
    g.set_sitting_out(1, False)
    seen = [g.current_player]
    _throw(g, "S1", "S1", "S1")
    seen.append(g.current_player)
    assert seen == ["Ann", "Bob"]                    # everybody's third turn


def test_the_catch_up_round_and_the_places_go_by_pair():
    g = _g(catch_up=True, places=True)
    _left(g, 40, 40, 32)
    _throw(g, "MISS", "D20")                         # Ann finishes with her second dart
    s = g.state()
    assert not g.is_over and s["catch_up_by"]["player"] == "Ann + Dan" and s["current_player"] == "Bob"
    _throw(g, "MISS", "D20")
    _throw(g, "MISS", "MISS", "MISS")
    s = g.state()
    assert s["winners"] == ["Ann + Dan", "Bob + Eve"] and "winner_team" not in s
    assert g.decided_places() == [{"place": 1, "players": ["Ann + Dan", "Bob + Eve"]}]


def test_what_is_noted_with_a_dart_says_who_threw_it_and_for_whom():
    g = _g()
    for _ in range(4):
        _throw(g, "S1", "S1", "S1")
    ctx = g.throw_context()
    assert (ctx["thrower"], ctx["team"], ctx["teams"]) == ("Eve", 1, THREE)


@pytest.mark.parametrize("teams,players,said", [
    ([["Ann", "Dan"]], None, "2 to 5 pairs"),
    ([["P%d" % i, "Q%d" % i] for i in range(6)], None, "2 to 5 pairs"),
    ([["Ann", "Dan"], ["Bob", "Ann"]], None, "unique name"),
    (THREE, ["Ann", "Dan", "Bob", "Eve", "Cat"], "exactly 6"),
])
def test_the_line_up_is_checked(teams, players, said):
    with pytest.raises(ValueError, match=said):
        make_game("party501", {"teams": teams,
                               "players": players or [p for pair in teams for p in pair]})


def test_the_pairs_play_by_one_rule():
    with pytest.raises(ValueError, match="start is one choice for all pairs"):
        _g(start=[301, 501, 501])
    assert [sub.start for sub in _g(start=301).games] == [301] * 3


def test_other_games_stay_at_two_teams():
    from trainer.games.teams import TeamGame, throw_order, validate_teams
    assert throw_order([["A", "B"], ["C", "D"]]) == ["A", "C", "B", "D"]
    with pytest.raises(ValueError):
        validate_teams(THREE, SIX)
    with pytest.raises(ValueError):
        TeamGame.init_from("x01", {"teams": THREE, "players": SIX})


def test_a_game_is_copied_and_replayed_with_the_same_turn():
    g = _g(places=True)
    rows, rnd = [], 0
    for scores in (["T20", "T20", "T20"], ["S1"], ["S5", "S5", "S5"], ["T19", "T19", "T19"]):
        for s in scores:
            rows.append({"score": s, "sector": int(s[1:]), "ring": RINGS[s[0]],
                         "round_idx": rnd})
        _throw(g, *scores)
        rnd += 1
    g.skip_turn()
    twin = copy.deepcopy(g)
    twin.new_visit()
    assert g.current_player == "Kim"                 # the copy is its own game
    cfg = {**g.config, "skips": list(g.skip_log)}
    back = replay_game("party501", cfg, rows)
    assert back.state() == g.state()


# ── on the board ────────────────────────────────────────────────────────────────────────────

def _start(cl, teams=None, **cfg):
    teams = teams or THREE
    r = cl.post("/game/new", json={"mode": "party501", "config": {
        "players": [p for pair in teams for p in pair], "teams": teams, "start": 170, **cfg}})
    assert r.status_code == 200, r.text
    return r.json()


def _finish(cl):
    """Ann + Dan win with their second visit: 170 → 50 (Ann), then 50 out (Dan)."""
    _visit(cl, ["T20", "T20", "MISS"])
    for _ in range(2):
        _visit(cl, ["S20", "S20", "S20"])
    _visit(cl, ["BULL"], pull=False)


def test_the_board_plays_a_game_of_three_pairs(mk_client):
    cl = mk_client(batch_review=True)
    started = _start(cl)
    assert started["state"]["players"] == SIX and started["state"]["teams"] == THREE
    for name in SIX[:4]:
        assert cl.get("/status").json()["state"]["current_player"] == name
        if name == "Dan":
            break
        _visit(cl, ["S20", "S20", "S20"])
    chalk = cl.get("/status").json()["chalk"]["cols"]
    assert [c["name"] for c in chalk] == PAIRS and [c["darts"] for c in chalk] == [3, 3, 3]
    r = cl.post("/game/skip")
    assert r.status_code == 200 and (r.json()["skipped"], r.json()["next"]) == ("Dan", "Eve")
    r = cl.post("/game/sit-out", json={"seat": 2, "sitting": True})
    assert r.status_code == 200 and r.json()["state"]["sitting_out"] == [2]
    assert r.json()["state"]["current_player"] == "Eve"


@pytest.mark.parametrize("teams,players", [
    ([["Ann", "Dan"], ["Bob", "Eve"], ["Cat", "Ann"]], None),
    (THREE, SIX[:5]),
])
def test_the_board_refuses_a_line_up_that_is_not_pairs(mk_client, teams, players):
    cl = mk_client()
    r = cl.post("/game/new", json={"mode": "party501", "config": {
        "players": players or [p for pair in teams for p in pair], "teams": teams}})
    assert r.status_code in (400, 422), r.text


def test_other_modes_refuse_a_third_pair(mk_client):
    cl = mk_client()
    r = cl.post("/game/new", json={"mode": "cricket", "config": {"players": SIX, "teams": THREE}})
    assert r.status_code in (400, 422), r.text


def test_a_win_is_kept_for_everybody_and_is_nobodys_own_best(mk_client):
    cl = mk_client(batch_review=True)
    ctx, posted = cl.app.state.ctx, []
    ctx.post_board = lambda row, **_k: posted.append(row)
    run = _start(cl)["run_id"]
    _finish(cl)
    state = cl.get("/status").json()["state"]
    assert state["is_over"] and state["winner"] == "Ann + Dan" and state["winner_team"] == 0
    rows = {g["player"]: g for g in ctx.stats.games(include_untracked=True) if g["run_id"].startswith(run)}
    assert {k.lower() for k in rows} == {n.lower() for n in SIX}
    assert {(g["status"], g["metric"]) for g in rows.values()} == {("finished", None)}
    assert posted == []                              # a pair's finish is on no leaderboard
    from trainer.stats import recap
    body = recap.build_recap(ctx.stats, run)
    assert [p["name"] for p in body["players"]] == [n.lower() for n in SIX]
    assert "perfect" not in json.dumps(body)
    assert body["by_player"]["ann"]["hero"]["value"] == 120.0        # her own darts
    dan = cl.get("/stats/player", params={"player": "dan"})
    assert dan.status_code == 200 and "best leg" not in dan.text


def test_a_started_game_goes_on_after_a_restart_with_the_same_thrower(mk_client):
    cl = mk_client(batch_review=True)
    run = _start(cl, places=True)["run_id"]
    for _ in range(3):
        _visit(cl, ["S1", "S1", "S1"])
    assert cl.post("/game/skip").json()["next"] == "Eve"
    _visit(cl, ["S20", "S20", "S20"], pull=False)
    before = cl.get("/status").json()["state"]
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    from trainer.tests.conftest import _blank_frames
    again = TestClient(create_app(str(cl.app.state.ctx.out_dir), capture_fn=_blank_frames, ts_fn=lambda: "1"))
    card = again.get("/game/resumable").json()["resumable"]
    assert card["label"].startswith("Ann + Dan vs Bob + Eve vs Cat + Kim") and "Eve to throw" in card["label"], card["label"]
    after = again.post("/game/resume", json={"run_id": run}).json()["state"]
    # `round` is held for the darts on the board, and a resumed game has none
    same = ("current_player", "sitting_out", "counted", "standings", "teams", "up_next")
    assert [after[k] for k in same] == [before[k] for k in same]
    assert [p["score"] for p in after["per_team"]] == [167, 107, 167]


def test_the_caller_names_the_winning_pair_and_tells_a_partner_what_is_left(tmp_path, monkeypatch):
    from trainer.caller import phrases
    from trainer.tests.test_caller import _caller
    monkeypatch.setattr(phrases, "STEMS", phrases.STEMS | {"dan"})
    game = _g(catch_up=True)
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    caller.callout = {"Ann": "callouts/ann", "Dan": "callouts/dan"}.get
    caller.on_game_start("party501", {}, "Ann")
    _left(game, 40, 501, 501)
    for _ in range(3):
        _throw(game, "MISS", "MISS", "MISS")
    caller.open_visit("Dan", False)
    assert calls[-1]["clips"][0] == "callouts/dan" and calls[-1]["clips"][-1] == "c_40"
    _throw(game, "D20", pull=False)
    assert game.is_over                              # nobody can finish 501 with one visit
    caller.on_visit({"preview_over": True, "player": "Dan", "preview_state": game.state()}, ["D20"])
    said = [c for call in calls for c in call["clips"] if c.startswith("callouts/")]
    assert said[-2:] == ["callouts/ann", "callouts/dan"]
