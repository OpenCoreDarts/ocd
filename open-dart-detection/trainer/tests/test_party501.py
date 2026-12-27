"""Party 501 — unlimited-player party mode and its optional Skip player action."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from trainer.game_resume import replay_game
from trainer.games.base import Throw
from trainer.games.registry import (
    NO_BOARD_MODES,
    SHARED_STATE_PARTY_MODES,
    UNLIMITED_PLAYER_MODES,
    make_game,
)
from trainer.games.party501 import Party501

NAMES8 = ["ann", "bob", "cat", "dan", "eve", "fay", "gil", "hal"]


def _g(players=None, **cfg):
    return make_game("party501", {"players": list(players or ["ann", "bob"]), **cfg})


def _dart(score, sector, ring):
    return Throw(score, sector, ring)


def _miss():
    return _dart("MISS", None, "miss")


def test_party501_has_no_player_limit_and_everyone_starts_on_501_double_out():
    g = _g(NAMES8)
    assert isinstance(g, Party501) and g.name == "party501" and g.base == "x01"
    assert g.players == NAMES8 and len(g.games) == 8
    assert all(sub.start == 501 and sub.double_out for sub in g.games)
    st = g.state()
    assert st["game"] == "party501" and st["players"] == NAMES8
    assert st["multiplayer"] is True and len(st["per_player"]) == 8
    assert st["current_player"] == "ann" and st["can_skip"] is True
    assert "party501" in UNLIMITED_PLAYER_MODES
    assert "party501" in SHARED_STATE_PARTY_MODES and "party501" not in NO_BOARD_MODES
    # Registry conformance: empty config pads to the two-player minimum.
    g2 = make_game("party501", {})
    assert isinstance(g2, Party501) and len(g2.players) == 2


def test_party501_needs_two_players():
    with pytest.raises(ValueError, match="at least 2"):
        Party501(["ann"])


def test_skip_passes_to_the_next_player_and_keeps_the_skipped_player_in_rotation():
    g = _g(["ann", "bob"])
    entry = g.skip_turn()
    assert entry == {"after": 0, "from": 0, "to": 1}
    assert g.current_player == "bob" and g.state()["can_skip"] is True
    # Bob's visit, then the pull brings the skipped Ann straight back.
    for _ in range(3):
        g.apply_throw(_miss())
    assert not g.can_skip()
    g.new_visit()
    assert g.current_player == "ann" and g.can_skip() is True


def test_skip_is_off_once_a_dart_is_in_the_visit():
    g = _g(["ann", "bob", "cat"])
    g.apply_throw(_dart("S20", 20, "single"))
    assert g.can_skip() is False and g.state()["can_skip"] is False
    with pytest.raises(ValueError, match="nothing to skip"):
        g.skip_turn()
    # …and comes back only after the pull.
    g.new_visit()
    assert g.current_player == "bob" and g.can_skip() is True


def test_skip_can_be_disabled_at_setup():
    g = _g(["ann", "bob"], skip=False)
    assert g.allow_skip is False and g.can_skip() is False
    with pytest.raises(ValueError, match="nothing to skip"):
        g.skip_turn()


def test_skip_log_replays_the_live_turn_order_over_throws():
    # Live: skip ann → bob throws visit 1 → pull (cat next) → skip cat → ann.
    cfg = {"players": ["ann", "bob", "cat"],
           "skips": [{"after": 0, "from": 0, "to": 1},
                     {"after": 3, "from": 2, "to": 0}]}
    throws = [
        {"round_idx": 1, "score": "S20", "sector": 20, "ring": "single"},
        {"round_idx": 1, "score": "S20", "sector": 20, "ring": "single"},
        {"round_idx": 1, "score": "S20", "sector": 20, "ring": "single"},
    ]
    g = replay_game("party501", cfg, throws)
    assert g.games[1].score == 441 and g.games[0].score == 501
    assert g.current_player == "ann"
    assert g.skip_log == cfg["skips"]
    assert g.can_skip() is True


def test_first_checkout_wins_the_whole_game():
    g = _g(["ann", "bob"])
    for _ in range(2):
        # 180, then 180, then 141 (T20 + T19 + D12) by Ann (ann's turns are 1 and 3).
        pass
    # Ann visit 1: 180
    for _ in range(3):
        g.apply_throw(_dart("T20", 20, "triple"))
    g.new_visit()
    # Bob visit 1: miss
    for _ in range(3):
        g.apply_throw(_miss())
    g.new_visit()
    # Ann visit 2: 180
    for _ in range(3):
        g.apply_throw(_dart("T20", 20, "triple"))
    g.new_visit()
    # Bob visit 2: miss
    for _ in range(3):
        g.apply_throw(_miss())
    g.new_visit()
    # Ann visit 3: 141 checkout
    g.apply_throw(_dart("T20", 20, "triple"))
    g.apply_throw(_dart("T19", 19, "triple"))
    assert not g.is_over
    g.apply_throw(_dart("D12", 12, "double"))
    st = g.state()
    assert g.is_over and st["is_over"] and st["winner"] == "ann"
    assert g.games[0].score == 0 and g.games[1].score == 501


def test_everyone_gets_a_finished_row_and_only_a_checkout_is_posted():
    from trainer.pipeline.score import record_highscore

    g = _g(["ann", "bob", "cat", "dan", "eve"])
    g._over = True
    g._winner = 0
    for sub in g.games[:1]:
        sub._over = True
    posted, finished = [], []
    st = SimpleNamespace(game=g, run_id="r-party", player="ann",
                         config={"players": g.players})
    stats = SimpleNamespace(finish_game=lambda **kw: finished.append(kw))
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig", identity=None, post_board=posted.append,
        stats_safe=lambda fn: fn(), stats=stats, submitter=None,
        player_is_guest=lambda n: False, elog=lambda *a, **k: None)))
    assert len(finished) == 5 and posted == []


def _frames():
    import numpy as np
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


def _new(cl, players):
    return cl.post("/game/new", json={
        "mode": "party501", "player": players[0],
        "config": {"players": list(players)},
    })


def test_route_starts_six_players_and_persists_the_skip_log(mk_client):
    cl = mk_client(_frames)
    r = _new(cl, NAMES8[:6])
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["game"] == "party501" and st["players"] == NAMES8[:6]
    assert st["current_player"] == "ann" and st["can_skip"] is True

    r = cl.post("/game/skip", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["skipped"] == "ann" and body["next"] == "bob"
    assert body["state"]["current_player"] == "bob"
    rows = [g for g in cl.app.state.ctx.stats.active_games()
            if (g.get("mode") == "party501")]
    assert len(rows) == 6
    assert all((row.get("config") or {}).get("skips") == [{"after": 0, "from": 0, "to": 1}]
               for row in rows)
    from trainer.game_resume import replay_game as _replay
    assert _replay("party501", rows[0]["config"], []).current_player == "bob"


def test_route_still_caps_ordinary_modes_at_four(mk_client):
    cl = mk_client(_frames)
    r = cl.post("/game/new", json={"mode": "x01", "config": {"players": NAMES8[:5], "start": 501}})
    assert r.status_code == 422
    assert "up to 4 players" in r.json()["detail"]
    assert _new(cl, NAMES8[:5]).status_code == 200


def test_route_refuses_skip_once_a_dart_is_thrown_and_when_disabled(mk_client):
    cl = mk_client(_frames)
    assert _new(cl, ["ann", "bob", "cat"]).status_code == 200
    r = cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}})
    assert r.status_code == 200, r.text
    r = cl.post("/game/skip", json={})
    assert r.status_code == 409 and "pull or confirm" in r.json()["detail"]
    assert cl.get("/status").json()["state"]["current_player"] == "ann"

    cl2 = mk_client(_frames)
    r = cl2.post("/game/new", json={
        "mode": "party501", "player": "ann",
        "config": {"players": ["ann", "bob"], "skip": False},
    })
    assert r.status_code == 200, r.text
    assert r.json()["state"]["can_skip"] is False
    assert cl2.post("/game/skip", json={}).status_code == 409


def test_consecutive_skips_at_the_same_throw_count_replay_in_order():
    g = _g(["ann", "bob", "cat"])
    log = [g.skip_turn(), g.skip_turn(), g.skip_turn()]
    assert [e["after"] for e in log] == [0, 0, 0]
    assert [e["to"] for e in log] == [1, 2, 0]
    assert g.current_player == "ann" and g.can_skip() is True
    replayed = replay_game("party501", {"players": ["ann", "bob", "cat"], "skips": log}, [])
    assert replayed.current_player == "ann"
    assert replayed.skip_log == log
    # Two skips, then a visit, then another skip: both `after` values stay distinct.
    g = _g(["ann", "bob", "cat"])
    g.skip_turn()
    g.skip_turn()
    for _ in range(3):
        g.apply_throw(_miss())
    g.new_visit()
    g.skip_turn()
    throws = [{"round_idx": 1, "score": "MISS", "sector": None, "ring": "miss"}] * 3
    replayed = replay_game("party501", {"players": ["ann", "bob", "cat"], "skips": g.skip_log},
                           throws)
    assert replayed.current_player == g.current_player
    assert replayed.skip_log == g.skip_log


def test_skip_after_is_the_committed_dart_count_and_undo_rolls_it_back():
    g = _g(["ann", "bob"])
    g.skip_turn()
    g.apply_throw(_dart("S20", 20, "single"))
    assert g._committed_throws() == 1
    # Live undo restores the pre-throw snapshot; the dart count (and so the next skip's
    # `after`) rolls back with it. A skip cannot fire mid-visit.
    import copy
    snap = copy.deepcopy(g)
    g.apply_throw(_dart("S20", 20, "single"))
    assert g._committed_throws() == 2
    g = snap
    assert g._committed_throws() == 1 and g.current_player == "bob"
    assert g.skip_log == [{"after": 0, "from": 0, "to": 1}]
    g.apply_throw(_dart("S20", 20, "single"))
    g.apply_throw(_miss())
    g.new_visit()
    entry = g.skip_turn()
    assert entry["after"] == 3


def test_round_holds_until_the_pull_and_skip_uses_the_pulled_round():
    g = _g(["ann", "bob"])
    for _ in range(3):
        g.apply_throw(_dart("S20", 20, "single"))
    assert g.can_skip() is False
    assert g.games[0].round == 1 and g.games[0].live_round == 2
    assert g.state()["round"] == 1
    g.catch_up_display()
    assert g.cur == 0 and g.games[0].round == 2     # display only; seat stays
    g.new_visit()
    assert g.current_player == "bob" and g.can_skip() is True
    assert g.state()["round"] == 1
    g.skip_turn()
    assert g.current_player == "ann"
    assert g.games[0].round == 2 and g.state()["round"] == 2
    # Checkout ends the game on the dart; skip stays off, round stays on the finish.
    g.games[0].score = 40
    g.apply_throw(_dart("S20", 20, "single"))
    g.apply_throw(_dart("D10", 10, "double"))
    assert g.is_over and g.can_skip() is False and g.state()["can_skip"] is False
    assert g.state()["winner"] == "ann"


def test_replay_refuses_a_skip_log_that_does_not_match_the_throws():
    throws = [{"round_idx": 1, "score": "MISS", "sector": None, "ring": "miss"}] * 3
    with pytest.raises(ValueError, match="skip log"):
        replay_game("party501",
                    {"players": ["ann", "bob"],
                     "skips": [{"after": 3, "from": 1, "to": 0}]},
                    [])
    with pytest.raises(ValueError, match="bad skip"):
        replay_game("party501",
                    {"players": ["ann", "bob"],
                     "skips": [{"after": 0, "from": 0, "to": 9}]},
                    [])
    with pytest.raises(ValueError, match="bad skip"):
        replay_game("party501",
                    {"players": ["ann", "bob"],
                     "skips": [{"after": "0", "from": 0, "to": 1}]},
                    [])
    # A well-formed log still replays after those refusals.
    g = replay_game("party501",
                    {"players": ["ann", "bob"],
                     "skips": [{"after": 0, "from": 0, "to": 1}]},
                    throws)
    # Last visit is not pulled on replay: bob threw the three misses and still holds the turn.
    assert g.games[1].score == 501 and g.current_player == "bob"


def test_undo_then_resume_keeps_the_skip_and_the_rewound_dart(mk_client):
    cl = mk_client(_frames)
    r = _new(cl, ["ann", "bob"])
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    assert cl.post("/game/skip", json={}).status_code == 200
    assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}}).status_code == 200
    assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}}).status_code == 200
    u = cl.post("/undo", json={})
    assert u.status_code == 200, u.text
    assert u.json()["state"]["current_player"] == "bob"
    assert u.json()["state"]["can_skip"] is False
    g = cl.app.state.ctx.st.game
    assert g._committed_throws() == 1
    assert g.skip_log == [{"after": 0, "from": 0, "to": 1}]
    rows = [row for row in cl.app.state.ctx.stats.active_games()
            if row.get("mode") == "party501"]
    assert rows and all((row.get("config") or {}).get("skips") == g.skip_log for row in rows)

    from fastapi.testclient import TestClient
    from trainer.server import create_app
    # Same stats dir as mk_client's tmp_path: the fixture client already wrote it.
    app2 = create_app(str(cl.app.state.ctx.out_dir), capture_fn=_frames, ts_fn=lambda: "1")
    cl2 = TestClient(app2)
    out = cl2.post("/game/resume", json={"run_id": run_id})
    assert out.status_code == 200, out.text
    st = out.json()["state"]
    assert st["current_player"] == "bob" and st["can_skip"] is False
    g2 = app2.state.ctx.st.game
    assert isinstance(g2, Party501)
    assert g2._committed_throws() == 1 and g2.games[1].score == 481
    assert g2.skip_log == [{"after": 0, "from": 0, "to": 1}]


def test_resume_after_a_skip_with_no_darts_restores_the_next_player(mk_client):
    cl = mk_client(_frames)
    r = _new(cl, ["ann", "bob", "cat"])
    run_id = r.json()["run_id"]
    assert cl.post("/game/skip", json={}).json()["next"] == "bob"
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    app2 = create_app(str(cl.app.state.ctx.out_dir), capture_fn=_frames, ts_fn=lambda: "1")
    cl2 = TestClient(app2)
    cand = cl2.get("/game/resumable").json()["resumable"]
    assert cand and cand["run_id"] == run_id and cand["throws_n"] == 0
    assert "bob to throw" in cand["label"]
    out = cl2.post("/game/resume", json={"run_id": run_id})
    assert out.status_code == 200, out.text
    assert out.json()["state"]["current_player"] == "bob"
    assert out.json()["state"]["can_skip"] is True


def test_skip_then_revert_pull_keeps_stats_and_resume_in_agreement(mk_client):
    """Skip after an auto-pull, then ↩ Revert pull: the snapshot restores the pre-pull
    skip log, and stats.db must follow it or a restart would put the wrong player up."""
    cl = mk_client(_frames)
    r = _new(cl, ["ann", "bob", "cat"])
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    for _ in range(3):
        assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}}).status_code == 200
    pipe = cl.app.state.test_hooks["pipe"]
    pipe.do_takeout(_frames(), "test_pull", {"empty_change": 0})
    st = cl.app.state.ctx.st
    assert st.takeout_snapshot is not None
    assert st.game.current_player == "bob" and st.game.can_skip() is True
    skipped = cl.post("/game/skip", json={})
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["next"] == "cat"
    assert st.game.skip_log == [{"after": 3, "from": 1, "to": 2}]
    rows = [row for row in cl.app.state.ctx.stats.active_games()
            if row.get("mode") == "party501"]
    assert rows and all((row.get("config") or {}).get("skips") == st.game.skip_log
                        for row in rows)

    reverted = cl.post("/visit/resume", json={})
    assert reverted.status_code == 200, reverted.text
    assert st.game.current_player == "ann"
    assert st.game.skip_log == []
    assert st.throw_in_visit == 3
    rows = [row for row in cl.app.state.ctx.stats.active_games()
            if row.get("mode") == "party501"]
    assert rows and all((row.get("config") or {}).get("skips") == [] for row in rows)

    # Restart while the restored visit is still open. The pull flushed those three
    # darts and the revert voided them, so resume rebuilds from the skip log: it
    # must put ann up with an empty log, matching the live turn. A leftover
    # post-pull skip in stats would make replay refuse the family.
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    app2 = create_app(str(cl.app.state.ctx.out_dir), capture_fn=_frames, ts_fn=lambda: "1")
    cl2 = TestClient(app2)
    out = cl2.post("/game/resume", json={"run_id": run_id})
    assert out.status_code == 200, out.text
    assert out.json()["state"]["current_player"] == "ann"
    g2 = app2.state.ctx.st.game
    assert isinstance(g2, Party501) and g2.skip_log == []


def test_the_board_calls_a_party_501_visit_and_the_next_players_finish(mk_client):
    """Through the board itself: three held darts, the pull, a skip."""
    cl = mk_client(_frames, batch_review=True)
    ctx = cl.app.state.ctx
    said = []
    ctx.caller.settings.update({"mode": "tablet"})
    ctx.caller.voice_ok = lambda: True
    ctx.caller.publish = lambda call: said.append((call["reason"], call["player"], list(call["clips"])))
    assert _new(cl, ["ann", "bob", "cat"]).status_code == 200
    assert [reason for reason, _, _ in said] == ["game_start"]
    said.clear()

    for _ in range(3):
        r = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 103.0}})
        assert r.status_code == 200, r.text
    totals = [(player, clips[0].split("+")[0]) for reason, player, clips in said if reason == "total"]
    assert totals == [("ann", "180")]
    said.clear()

    ctx.st.game.games[1].score, ctx.st.game.games[2].score = 40, 32
    assert cl.post("/visit/new", json={}).status_code == 200
    assert [(reason, player, clips[-1]) for reason, player, clips in said] == [("turn", "bob", "c_40")]
    assert cl.post("/game/skip", json={}).status_code == 200
    # right after a pull the change of turn waits a moment; the board's own loop then says it
    due, player, run_id = ctx.st.turn_pub_due
    ctx.st.turn_pub_due = (due - 60.0, player, run_id)
    cl.app.state.pipe.decide_once()
    assert (said[-1][0], said[-1][1], said[-1][2][-1]) == ("turn", "cat", "c_32") and len(said) == 2
