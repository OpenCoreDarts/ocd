"""When a live run is signed. The real pipeline, the real signer."""
import json
import secrets
import threading
import time

import pytest
from fastapi.testclient import TestClient

from trainer import board_residents, guest_pass as gp, identity, result_event, rig_key, sign_run
from trainer.games.base import Throw
from trainer.games.registry import make_game
from trainer.games.x01 import X01
from trainer.ocd_verify import base_run
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests._clock import FakeClock
from trainer.tests.test_batch_review import D20, FixedModel, S20
from trainer.tests.test_multi_dart import _Mon, _board

needs_key = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
RULES = "ocd-rules-1"


def _started(tmp_path, monkeypatch, xy, *, mode="x01", config=None, keyed=True,
            batch=False):
    monkeypatch.setenv("DT_STEP3", "off")
    if keyed:
        assert rig_key.load_or_create(str(tmp_path)) is not None
    mon = _Mon()
    app = create_app(
        str(tmp_path), capture_fn=lambda: mon.board_now, ts_fn=lambda: "1",
        throw_source=FixedModel(xy), monitor=mon, batch_review=batch)
    cl = TestClient(app)
    pipe = cl.app.state.test_hooks["pipe"]
    clock = FakeClock(monkeypatch)
    cfg = {"start": 40, "double_out": True} if config is None else config
    pipe.start_game(mode, "ann", cfg)
    clock.advance(3.0)
    pipe.decide_once()
    return cl, pipe, mon, clock


def _dart(pipe, mon, clock):
    clock.advance(3.0)
    mon.land(_board(1))
    return pipe.decide_once()


def _pull(pipe, mon, clock):
    """Empty the board. This is a takeout only while the game is not already over."""
    clock.advance(3.0)
    mon.land(_board(0))
    pipe.decide_once()
    clock.advance(3.0)
    pipe.decide_once()


def _visit_new(cl):
    """The Pull button. It still runs after a committed finish; the camera loop does not."""
    got = cl.post("/visit/new")
    assert got.status_code == 200, got.text
    return got


def _checkout(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _started(tmp_path, monkeypatch, D20)
    _dart(pipe, mon, clock)
    assert pipe.st.game.is_over
    return cl, pipe, mon, clock


def _events(stats, run_id):
    return stats.signed_events_for_gid(base_run(run_id))


def _body(evt):
    raw = evt["content"]
    assert type(raw) is str
    return json.loads(raw)


def _leg_text(body):
    return "|".join(leg["t"] for leg in body["legs"])


def _log(tmp_path, kind=None):
    rows = []
    for path in sorted(tmp_path.glob("events-*.jsonl")):
        for line in path.read_text().splitlines():
            if line.strip():
                rows.append(json.loads(line))
    if kind is None:
        return rows
    return [row for row in rows if row.get("type") == kind]


def _one(stats, run_id):
    found = _events(stats, run_id)
    assert [evt["kind"] for evt in found] == [1701]
    return _body(found[0]), found[0]


@needs_key
def test_a_finished_x01_is_signed_when_the_winning_dart_commits(tmp_path, monkeypatch):
    """Batch review off: the winning dart signs. The pull and the quiet timer do not."""
    cl, pipe, mon, clock = _checkout(tmp_path, monkeypatch)
    gid = pipe.st.run_id
    stats = cl.app.state.ctx.stats
    finished_at = time.time()
    sign_run.wait()
    body, evt = _one(stats, gid)
    assert body["outcome"] == "finished" and body["rules"] == RULES
    assert "D20" in _leg_text(body)
    assert time.time() - finished_at < sign_run.QUIET_S
    assert pipe.st.sign_after is None
    signed = _log(tmp_path, "result_signed")
    assert len(signed) == 1
    row = signed[0]
    assert row["gid"] == gid and row["outcome"] == "finished" and row["rules"] == RULES
    assert row["kind"] == 1701 and type(row["tu"]) is bool and type(row["ms"]) is int
    games = [g for g in stats.games() if base_run(g["run_id"]) == gid]
    assert games and all(g["source_event_id"] == evt["id"] for g in games)
    _visit_new(cl)
    clock.advance(sign_run.QUIET_S)
    pipe.decide_once()
    sign_run.sign_run(cl.app.state.ctx, pipe.st, trigger="pull")
    sign_run.sign_run(cl.app.state.ctx, pipe.st, trigger="quiet")
    sign_run.sign_run(cl.app.state.ctx, pipe.st, trigger="over")
    sign_run.wait()
    again, evt2 = _one(stats, gid)
    assert evt2["id"] == evt["id"] and again["outcome"] == "finished"
    assert len(_log(tmp_path, "result_signed")) == 1


@needs_key
def test_a_held_winning_card_signs_on_the_camera_takeout(tmp_path, monkeypatch):
    """Batch review on: the dart stays on the card. The camera takeout commits it and signs."""
    cl, pipe, mon, clock = _started(tmp_path, monkeypatch, D20, batch=True)
    gid = pipe.st.run_id
    stats = cl.app.state.ctx.stats
    _dart(pipe, mon, clock)
    assert pipe.game_ended() and pipe.st.game.is_over is False and pipe.st.held
    sign_run.wait()
    assert _events(stats, gid) == []
    held_at = time.time()
    _pull(pipe, mon, clock)
    assert pipe.st.game.is_over
    sign_run.wait()
    body, _evt = _one(stats, gid)
    assert body["outcome"] == "finished" and "D20" in _leg_text(body)
    assert time.time() - held_at < sign_run.QUIET_S


@needs_key
def test_a_held_winning_card_signs_on_the_pull_button(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _started(tmp_path, monkeypatch, D20, batch=True)
    gid = pipe.st.run_id
    stats = cl.app.state.ctx.stats
    _dart(pipe, mon, clock)
    assert pipe.game_ended() and pipe.st.game.is_over is False
    sign_run.wait()
    assert _events(stats, gid) == []
    held_at = time.time()
    _visit_new(cl)
    assert pipe.st.game.is_over
    sign_run.wait()
    body, _evt = _one(stats, gid)
    assert body["outcome"] == "finished"
    assert time.time() - held_at < sign_run.QUIET_S


@needs_key
def test_a_held_winning_card_never_pulled_signs_at_60s(tmp_path, monkeypatch):
    """The quiet timer is only the fallback for a winning card that stays on the board."""
    cl, pipe, mon, clock = _started(tmp_path, monkeypatch, D20, batch=True)
    gid = pipe.st.run_id
    stats = cl.app.state.ctx.stats
    _dart(pipe, mon, clock)
    assert pipe.game_ended() and pipe.st.game.is_over is False
    armed = pipe.st.sign_after
    assert type(armed) is float
    gap = armed - time.time()
    assert 59 < gap <= 60
    clock.advance(gap - 1)
    pipe.decide_once()
    sign_run.wait()
    assert _events(stats, gid) == []
    left = pipe.st.sign_after - time.time()
    assert 0 < left <= 1
    clock.advance(left)
    pipe.decide_once()
    sign_run.wait()
    body, _evt = _one(stats, gid)
    assert body["outcome"] == "finished" and pipe.st.game.is_over


@needs_key
def test_a_card_left_on_the_board_is_signed_once(tmp_path, monkeypatch):
    """Its commit signs it. A second signature a moment later would name another second as the end."""
    cl, pipe, mon, clock = _started(tmp_path, monkeypatch, D20, batch=True)
    _dart(pipe, mon, clock)
    commit = pipe.commit_held

    def slow_commit(*a, **k):
        out = commit(*a, **k)
        clock.advance(1.0)
        return out
    monkeypatch.setattr(pipe, "commit_held", slow_commit)
    clock.advance(61)
    pipe.decide_once()
    sign_run.wait()
    _one(cl.app.state.ctx.stats, pipe.st.run_id)


@needs_key
def test_a_dart_after_the_game_is_over_is_not_in_the_result(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _checkout(tmp_path, monkeypatch)
    gid = pipe.st.run_id
    stats = cl.app.state.ctx.stats
    sign_run.wait()
    before = len(stats.throws_for_runs([gid]))
    assert before >= 1
    _dart(pipe, mon, clock)
    assert len(stats.throws_for_runs([gid])) == before
    body, _evt = _one(stats, gid)
    assert _leg_text(body).count("D20") == 1


@needs_key
def test_end_game_after_the_finish_stays_finished_and_drops_a_later_dart(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _checkout(tmp_path, monkeypatch)
    st = pipe.st
    gid = st.run_id
    stats = cl.app.state.ctx.stats
    sign_run.wait()
    stats.add_throw(
        gid, 99, 1, time.time(), "S1", 1, "single", 0.0, 50.0, None,
        "manual", False, False, {})
    got = cl.post("/game/abandon", json={})
    assert got.status_code == 200, got.text
    sign_run.wait()
    body, _evt = _one(stats, gid)
    assert body["outcome"] == "finished"
    text = _leg_text(body)
    assert "D20" in text and "S1" not in text


@needs_key
def test_end_game_mid_game_is_abandoned(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _started(tmp_path, monkeypatch, S20, config={"start": 501, "double_out": True})
    _dart(pipe, mon, clock)
    assert pipe.st.game.is_over is False
    gid = pipe.st.run_id
    got = cl.post("/game/abandon", json={})
    assert got.status_code == 200, got.text
    sign_run.wait()
    body, _evt = _one(cl.app.state.ctx.stats, gid)
    assert body["outcome"] == "abandoned" and body["win"] is None


@needs_key
def test_new_game_mid_game_is_abandoned(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _started(tmp_path, monkeypatch, S20, config={"start": 501, "double_out": True})
    _dart(pipe, mon, clock)
    gid = pipe.st.run_id
    pipe.start_game("x01", "ann", {"start": 501, "double_out": True})
    sign_run.wait()
    body, _evt = _one(cl.app.state.ctx.stats, gid)
    assert body["outcome"] == "abandoned" and body["win"] is None
    assert _events(cl.app.state.ctx.stats, pipe.st.run_id) == []


@needs_key
def test_a_second_trigger_does_not_sign_a_second_root(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _checkout(tmp_path, monkeypatch)
    gid = pipe.st.run_id
    stats = cl.app.state.ctx.stats
    sign_run.wait()
    _visit_new(cl)
    sign_run.wait()
    got = cl.post("/game/abandon", json={})
    assert got.status_code == 200, got.text
    sign_run.wait()
    assert [evt["kind"] for evt in _events(stats, gid)] == [1701]
    assert len(_log(tmp_path, "result_signed")) == 1


@needs_key
def test_a_correction_after_signing_is_one_amendment(tmp_path, monkeypatch):
    """The winning commit signs without a pull, so /correct still sees the dart."""
    cl, pipe, mon, clock = _checkout(tmp_path, monkeypatch)
    gid = pipe.st.run_id
    stats = cl.app.state.ctx.stats
    assert pipe.st.history
    sign_run.wait()
    root_id = _events(stats, gid)[0]["id"]
    got = cl.post("/correct", json={"contact_mm": {"x": 20.0, "y": 166.0}})
    assert got.status_code == 200, got.text
    assert got.json()["score"] == "D20" and got.json()["corrected"] is True
    sign_run.wait()
    found = _events(stats, gid)
    assert [evt["kind"] for evt in found] == [1701, 1706]
    assert ["corrects", root_id] in found[1]["tags"]
    clock.advance(2)
    got = cl.post("/game/abandon", json={})
    assert got.status_code == 200, got.text
    sign_run.wait()
    found = _events(stats, gid)
    assert [evt["kind"] for evt in found] == [1701, 1706]
    games = [g for g in stats.games() if base_run(g["run_id"]) == gid]
    assert games and all(g["source_event_id"] == root_id for g in games)


@needs_key
def test_a_match_with_legs_is_one_event(tmp_path, monkeypatch):
    """First to 2: three checkouts, one result. A pull between legs does not sign."""
    cl, pipe, _mon, _clock = _started(
        tmp_path, monkeypatch, D20, mode="match501",
        config={"players": ["ann", "bob"], "legs": 2, "start": 40, "double_out": True,
                "starter_mode": "off", "leg_starter": 0})
    gid = pipe.st.run_id
    stats = cl.app.state.ctx.stats
    want = ([1, 0], [1, 1], [2, 1])
    for legs in want:
        got = cl.post("/throw", json={"confirmed_mm": {"x": D20[0], "y": D20[1]}})
        assert got.status_code == 200, got.text
        assert list(pipe.st.game.legs) == legs
        sign_run.wait()
        if pipe.st.game.is_over:
            body, _evt = _one(stats, gid)
            assert body["outcome"] == "finished"
            break
        assert _events(stats, gid) == []
        _visit_new(cl)
        sign_run.wait()
        assert _events(stats, gid) == []
    assert pipe.st.game.is_over and list(pipe.st.game.legs) == [2, 1]
    _visit_new(cl)
    sign_run.wait()
    body, _evt = _one(stats, gid)
    assert body["outcome"] == "finished" and body["gid"] == gid
    assert len(body["legs"]) >= 2


@needs_key
def test_a_ranked_finish_makes_the_elo_job_postable_before_the_quiet_timer(
        tmp_path, monkeypatch):
    """The elo job carries the 1701 as soon as the signer stores it.

    The clock is not moved after the win, so neither the 60 s quiet timer nor the
    120 s result wait can be what released the job.
    """
    from trainer import clock
    from trainer.m13_send import shape_upload
    from trainer.pipeline import core as pipe_core
    monkeypatch.setattr(clock, "clock_synced", lambda: True)
    monkeypatch.setattr(pipe_core, "clock_synced", lambda: True)
    monkeypatch.setattr(sign_run, "clock_synced", lambda: True)
    cl, pipe, _mon, _clock = _started(
        tmp_path, monkeypatch, D20, mode="match501",
        config={"players": ["ann", "bob"], "legs": 2, "start": 40, "double_out": True,
                "ranked": True, "starter_mode": "off", "leg_starter": 0})

    class Grab:
        configured = True

        def __init__(self, inner):
            self.inner = inner
            self.posted: list[dict[str, object]] = []
            self.wakes = 0

        def post_elo(self, payload: dict[str, object]) -> None:
            self.posted.append(payload)

        def wake(self) -> None:
            self.wakes += 1

        def __getattr__(self, name):
            return getattr(self.inner, name)

    ctx = cl.app.state.ctx
    grab = Grab(ctx.submitter)
    ctx.submitter = grab
    stats = ctx.stats
    for legs in ([1, 0], [1, 1], [2, 1]):
        got = cl.post("/throw", json={"confirmed_mm": {"x": D20[0], "y": D20[1]}})
        assert got.status_code == 200, got.text
        assert list(pipe.st.game.legs) == legs
        if pipe.st.game.is_over:
            break
        _visit_new(cl)
    assert pipe.st.game.is_over and grab.posted
    finished_at = time.time()
    sign_run.wait()
    assert grab.wakes >= 1
    assert time.time() - finished_at < sign_run.QUIET_S
    action, uploaded = shape_upload("elo", grab.posted[0], stats, time.time(), True)
    event = uploaded.get("result_event") if type(uploaded) is dict else None
    assert action == "post" and type(event) is dict and event.get("kind") == 1701
    assert time.time() - finished_at < 120


_MATCH = {
    "players": ["ann", "bob"], "legs": 1, "start": 40, "double_out": True,
    "starter_mode": "off", "leg_starter": 0,
}


def _finished_match(tmp_path, monkeypatch, run_id):
    """A finished first-to-1 match501 with its games row, seated under ``run_id``.

    The same builder for a normal ``r-`` id and for an excluded one. The row is what a
    local match has after the winning dart, so the only difference left is the id.
    """
    board = tmp_path / "board"
    board.mkdir(parents=True)
    cl, pipe, _mon, clock = _started(board, monkeypatch, D20)
    pipe.resume_board(make_game("match501", _MATCH), run_id, fresh=True, config=_MATCH)
    assert pipe.open_external_run(run_id, "match501", _MATCH, "ann") is True
    got = cl.post("/throw", json={"confirmed_mm": {"x": D20[0], "y": D20[1]}})
    assert got.status_code == 200, got.text
    assert pipe.st.run_id == run_id and pipe.st.game.is_over
    stats = cl.app.state.ctx.stats
    rows = [g for g in stats.games() if g["run_id"] == run_id]
    assert len(rows) == 1 and rows[0]["status"] == "finished"
    assert stats.throws_for_runs([run_id])
    return cl, pipe, clock


def _assert_unsigned(cl, pipe, clock, gid):
    """Pull, the 60 s quiet, End game, and New game. Each would sign a finished local match."""
    stats = cl.app.state.ctx.stats
    _visit_new(cl)
    sign_run.wait()
    assert stats.signed_events_for_gid(gid) == []
    pipe.decide_once()
    sign_run.wait()
    assert stats.signed_events_for_gid(gid) == []
    clock.advance(60)
    pipe.decide_once()
    sign_run.wait()
    assert stats.signed_events_for_gid(gid) == []
    got = cl.post("/game/abandon", json={})
    assert got.status_code == 200, got.text
    sign_run.wait()
    assert stats.signed_events_for_gid(gid) == []


@needs_key
def test_an_online_match_signs_nothing(tmp_path, monkeypatch):
    twin = "r-" + "ab" * 12
    cl, pipe, _clock = _finished_match(tmp_path / "twin", monkeypatch, twin)
    _visit_new(cl)
    sign_run.wait()
    body, _evt = _one(cl.app.state.ctx.stats, twin)
    assert body["outcome"] == "finished" and body["gid"] == twin

    cl, pipe, clock = _finished_match(tmp_path / "online", monkeypatch, "online-m1")
    _assert_unsigned(cl, pipe, clock, "online-m1")
    cl, pipe, _clock = _finished_match(tmp_path / "online-new", monkeypatch, "online-m1")
    gid = pipe.st.run_id
    pipe.start_game("x01", "ann", {"start": 501, "double_out": True})
    sign_run.wait()
    assert cl.app.state.ctx.stats.signed_events_for_gid(gid) == []


@needs_key
def test_a_bull_run_signs_nothing(tmp_path, monkeypatch):
    twin = "r-" + "cd" * 12
    cl, pipe, _clock = _finished_match(tmp_path / "twin", monkeypatch, twin)
    _visit_new(cl)
    sign_run.wait()
    body, _evt = _one(cl.app.state.ctx.stats, twin)
    assert body["outcome"] == "finished" and body["gid"] == twin

    bull = "r-" + "ef" * 12 + "-bull"
    cl, pipe, clock = _finished_match(tmp_path / "bull", monkeypatch, bull)
    _assert_unsigned(cl, pipe, clock, bull)
    cl, pipe, _clock = _finished_match(tmp_path / "bull-new", monkeypatch, bull)
    gid = pipe.st.run_id
    pipe.start_game("x01", "ann", {"start": 501, "double_out": True})
    sign_run.wait()
    assert cl.app.state.ctx.stats.signed_events_for_gid(gid) == []


@needs_key
def test_an_abandon_with_no_dart_signs_nothing(tmp_path, monkeypatch):
    cl, pipe, _mon, _clock = _started(tmp_path, monkeypatch, S20, config={"start": 501})
    gid = pipe.st.run_id
    got = cl.post("/game/abandon", json={})
    assert got.status_code == 200, got.text
    sign_run.wait()
    assert _events(cl.app.state.ctx.stats, gid) == []


def test_no_key_signs_nothing_and_the_game_still_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(identity, "AVAILABLE", False)
    cl, pipe, mon, clock = _started(
        tmp_path, monkeypatch, D20, keyed=False, config={"start": 40, "double_out": True})
    _dart(pipe, mon, clock)
    assert pipe.st.game.is_over
    got = cl.post("/game/abandon", json={})
    assert got.status_code == 200, got.text
    sign_run.wait()
    assert cl.app.state.ctx.stats.signed_events_for_gid(pipe.st.run_id) == []
    assert not (tmp_path / ".rig-key").exists()
    assert cl.get("/status").status_code == 200


@needs_key
def test_a_signer_that_raises_leaves_the_game_and_logs_the_class(tmp_path, monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("sign-broke")

    monkeypatch.setattr(result_event, "sign_or_amend", boom)
    cl, pipe, mon, clock = _started(tmp_path, monkeypatch, S20, config={"start": 501})
    _dart(pipe, mon, clock)
    gid = pipe.st.run_id
    got = cl.post("/game/abandon", json={})
    assert got.status_code == 200, got.text
    sign_run.wait()
    assert _events(cl.app.state.ctx.stats, gid) == []
    failed = _log(tmp_path, "sign_failed")
    assert failed and failed[-1]["error"] == "RuntimeError"
    assert "sign-broke" not in json.dumps(failed)
    assert cl.get("/status").status_code == 200


@needs_key
def test_signing_runs_off_the_decision_thread(tmp_path, monkeypatch):
    seen = {}

    def grab(*_args, **_kwargs):
        seen["name"] = threading.current_thread().name
        return None

    monkeypatch.setattr(result_event, "sign_or_amend", grab)
    cl, pipe, mon, clock = _started(tmp_path, monkeypatch, S20, config={"start": 501})
    _dart(pipe, mon, clock)

    def go():
        threading.current_thread().name = "decision-worker"
        sign_run.sign_run(cl.app.state.ctx, pipe.st, trigger="end")

    worker = threading.Thread(target=go)
    worker.start()
    worker.join()
    sign_run.wait()
    assert "sign-run" in seen["name"]
    assert "decision-worker" not in seen["name"]


@needs_key
def test_a_restart_signs_a_finished_run_when_the_replay_matches(tmp_path, monkeypatch):
    """The winning dart already signed. A restart must not mint a second event."""
    cl, pipe, _mon, _clock = _checkout(tmp_path, monkeypatch)
    gid = pipe.st.run_id
    stats = cl.app.state.ctx.stats
    sign_run.wait()
    body, evt = _one(stats, gid)
    assert body["outcome"] == "finished"
    assert any(row["status"] == "finished" and row["run_id"] == gid for row in stats.games())
    stats.close()
    app2 = create_app(str(tmp_path), capture_fn=lambda: _board(0), ts_fn=lambda: "1")
    pipe2 = app2.state.test_hooks["pipe"]
    pipe2.start_game("x01", "ann", {"start": 501})
    sign_run.wait()
    found = _events(app2.state.ctx.stats, gid)
    assert [row["kind"] for row in found] == [1701]
    assert found[0]["id"] == evt["id"]
    assert len(_log(tmp_path, "result_signed")) == 1


@needs_key
def test_a_restart_whose_replay_fails_signs_nothing(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _started(
        tmp_path, monkeypatch, D20, config={"start": 40, "double_out": True})
    real = sign_run.sign_run
    monkeypatch.setattr(sign_run, "sign_run", lambda *_a, **_k: None)
    _dart(pipe, mon, clock)
    assert pipe.st.game.is_over
    monkeypatch.setattr(sign_run, "sign_run", real)
    gid = pipe.st.run_id
    cl.app.state.ctx.stats.close()

    def explode(*_args, **_kwargs):
        raise RuntimeError("replay-broke")

    monkeypatch.setattr("trainer.game_resume.replay_game", explode)
    app2 = create_app(str(tmp_path), capture_fn=lambda: _board(0), ts_fn=lambda: "1")
    pipe2 = app2.state.test_hooks["pipe"]
    pipe2.start_game("x01", "ann", {"start": 501})
    sign_run.wait()
    assert _events(app2.state.ctx.stats, gid) == []
    skipped = _log(tmp_path, "sign_skipped_restart")
    assert skipped and skipped[-1]["reason"] == "replay" and skipped[-1]["error"] == "RuntimeError"
    assert "replay-broke" not in json.dumps(skipped)
    assert pipe2.st.game is not None


@needs_key
def test_signing_a_full_501_on_this_box(tmp_path):
    """A complete 501 (23 darts). The printed time is the self-check, not a bound."""
    scores = ["S20"] * 21 + ["T19", "D12"]
    game = X01(501, True)
    rows = []
    for n, score in enumerate(scores, start=1):
        sector = 19 if score == "T19" else 12 if score == "D12" else 20
        ring = "triple" if score.startswith("T") else "double" if score.startswith("D") else "single"
        game.apply_throw(Throw(score, sector, ring))
        rows.append({
            "id": n, "score": score, "ring": ring, "bounce": 0, "voided": 0,
            "context": {}, "round_idx": (n - 1) // 3,
        })
    assert game.is_over and game.score == 0
    out = tmp_path / "board"
    out.mkdir()
    store = StatsStore(str(out))
    try:
        key = rig_key.load_or_create(str(out))
        assert key is not None
        store.new_game("r-" + "ab" * 12, "x01", {"start": 501}, "ann", "dev", 1_790_000_000.0)
        started = time.perf_counter()
        evt = result_event.sign_or_amend(
            store, game, [{"run_id": "r-" + "ab" * 12}], rows, [None],
            rig_id="dev", rig_key=key, played_ts=1_790_000_000, ended_ts=1_790_000_400,
            outcome="finished", clock_synced_at_start=True, clock_synced_now=True,
            created_at=1_790_000_400, received_ts=1_790_000_400.0)
        elapsed = time.perf_counter() - started
    finally:
        store.close()
    assert evt is not None and evt["kind"] == 1701
    body = _body(evt)
    assert body["outcome"] == "finished" and body["rules"] == RULES
    assert "D12" in _leg_text(body)
    print("SIGN_MS", round(elapsed * 1000, 1))
    assert elapsed < 30


class _Ctx:
    def __init__(self, out, stats):
        self.out_dir: object = str(out)
        self.stats: object = stats
        self.rig_id = "seat-n1"
        self.lines: list[dict[str, object]] = []
        self.guests: object = None
        self.upload_identity: object = None
        self.play_ids_from_config: object = None

    def elog(self, ev_type, **fields):
        self.lines.append({"type": ev_type, **fields})


class _St:
    def __init__(self, run_id, game, player="Ada"):
        self.run_id = run_id
        self.game = game
        self.player = player
        self.sign_after = None
        self.sign_after_run = ""
        self.held = None
        self.game_started_ts: object = None


class _Pipe:
    def __init__(self, st):
        self.st = st

    def game_ended(self):
        return True


class _Guests:
    def __init__(self, events):
        self.events = events

    def event(self, grant):
        return self.events.get(grant)


def _store(tmp_path, name="board", keyed=True):
    out = tmp_path / name
    out.mkdir()
    stats = StatsStore(str(out))
    if keyed:
        assert rig_key.load_or_create(str(out)) is not None
    return out, stats


def _gid(tag):
    return "r-" + tag * 12


def _put(stats, gid, score, sector, ring, *, mode="x01", config=None, player="Ada",
         started=1_790_000_600.0, x=1.0, y=1.0):
    cfg = {"start": 501, "double_out": True} if config is None else config
    stats.new_game(gid, mode, cfg, player, "seat-n1", started)
    stats.add_throw(
        gid, 0, 0, started, score, sector, ring, x, y, None,
        "auto", False, False, {})


def _s20(stats, gid, **kw):
    _put(stats, gid, "S20", 20, "single", **kw)


def _d20(stats, gid, **kw):
    cfg = kw.pop("config", {"start": 40, "double_out": True})
    _put(stats, gid, "D20", 20, "double", config=cfg, **kw)


def _kinds(stats, gid):
    return [evt["kind"] for evt in stats.signed_events_for_gid(gid)]


def _signed(stats, gid):
    found = stats.signed_events_for_gid(gid)
    assert [evt["kind"] for evt in found] == [1701], _kinds(stats, gid)
    return _body(found[0])


def _skipped(ctx, reason):
    return [row for row in ctx.lines if row.get("type") == "sign_skipped_restart"
            and row.get("reason") == reason]


def _consent(key, name, when, grant):
    signer = identity.generate()[1]
    tags = gp.build_tags(
        grant, signer.pubkey_xonly.hex(), "seat-n1", when + 36000, name, secrets.token_hex(16))
    evt = identity.sign_event(signer, {
        "kind": gp.KIND_PASS, "created_at": when,
        "content": "ocd-consent:v1:" + key.pubkey, "tags": tags,
    })
    return signer, evt


@needs_key
def test_quiet_tick_ignores_a_missing_session_and_an_opening_game():
    sign_run.quiet_tick(_Pipe(None))
    opening = X01(40, True)
    opening.apply_throw(Throw("D20", 20, "double"))
    setattr(opening, "is_opening_phase", True)
    st = _St(_gid("q1"), opening)
    sign_run.quiet_tick(_Pipe(st))
    assert st.sign_after is None
    bare = _St(_gid("q2"), None)
    sign_run.quiet_tick(_Pipe(bare))
    assert bare.sign_after is None


@needs_key
def test_pull_and_quiet_before_the_end_sign_nothing(tmp_path):
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        for n, trigger in enumerate(("pull", "quiet", "over")):
            gid = _gid("p%d" % n)
            _s20(stats, gid, started=1_790_000_100.0 + n)
            sign_run.sign_run(ctx, _St(gid, X01(501, True)), trigger=trigger)
        sign_run.wait()
        assert _kinds(stats, _gid("p0")) == []
        assert _kinds(stats, _gid("p1")) == []
        assert _kinds(stats, _gid("p2")) == []
        assert [row for row in ctx.lines if row.get("type") == "sign_failed"] == []
    finally:
        stats.close()


@needs_key
def test_an_unknown_trigger_and_a_correction_without_a_root_sign_nothing(tmp_path):
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        gid = _gid("u1")
        _d20(stats, gid)
        game = X01(40, True)
        game.apply_throw(Throw("D20", 20, "double"))
        assert game.is_over
        sign_run.sign_run(ctx, _St(gid, game), trigger="noon")
        sign_run.sign_run(ctx, _St(gid, game), trigger="correction")
        sign_run.wait()
        assert _kinds(stats, gid) == []
        assert [row for row in ctx.lines if row.get("type") == "sign_failed"] == []
    finally:
        stats.close()


@needs_key
def test_no_stats_and_no_key_sign_nothing(tmp_path, monkeypatch):
    out, stats = _store(tmp_path)
    notes: list[str] = []
    monkeypatch.setattr(
        result_event, "log_decision",
        lambda kind, **_fields: notes.append(kind))
    try:
        ctx = _Ctx(out, stats)
        gid = _gid("k1")
        _d20(stats, gid)
        game = X01(40, True)
        game.apply_throw(Throw("D20", 20, "double"))
        ctx.stats = None
        sign_run.sign_run(ctx, _St(gid, game), trigger="end")
        sign_run.wait()
        assert _kinds(stats, gid) == []
        assert notes == []
        assert [row for row in ctx.lines if row.get("type") == "sign_failed"] == []

        ctx.stats = stats
        ctx.out_dir = None
        sign_run.sign_restart(ctx, abandoning=False)
        sign_run.wait()
        assert [row for row in ctx.lines if row.get("type") == "sign_failed"] == []
    finally:
        stats.close()

    bare, quiet = _store(tmp_path, "nokey", keyed=False)
    try:
        ctx2 = _Ctx(bare, quiet)
        gid2 = _gid("k2")
        _d20(quiet, gid2)
        sign_run.sign_restart(ctx2, abandoning=False)
        sign_run.wait()
        assert _kinds(quiet, gid2) == []
        assert notes == []
        assert [row for row in ctx2.lines if row.get("type") == "sign_failed"] == []
    finally:
        quiet.close()


@needs_key
def test_a_named_run_that_is_not_stored_does_not_fail(tmp_path):
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        sign_run.sign_ids(ctx, ["no-such-run"])
        sign_run.wait()
        assert [row for row in ctx.lines if row.get("type") == "sign_failed"] == []
    finally:
        stats.close()


@needs_key
def test_opening_phase_is_not_signed_live_or_after_restart(tmp_path):
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        live = _gid("o1")
        _d20(stats, live)
        game = X01(40, True)
        game.apply_throw(Throw("D20", 20, "double"))
        setattr(game, "is_opening_phase", True)
        sign_run.sign_run(ctx, _St(live, game), trigger="end")
        sign_run.wait()
        assert _kinds(stats, live) == []
        assert [row for row in ctx.lines if row.get("type") == "sign_failed"] == []
    finally:
        stats.close()
    out2, stats2 = _store(tmp_path, "opening")
    try:
        ctx2 = _Ctx(out2, stats2)
        stored = _gid("o2")
        _s20(stats2, stored, mode="opening", config={"players": ["Ada"]})
        sign_run.sign_restart(ctx2, abandoning=False)
        sign_run.wait()
        assert _kinds(stats2, stored) == []
        assert _skipped(ctx2, "replay") == []
        assert [row for row in ctx2.lines if row.get("type") == "sign_failed"] == []
    finally:
        stats2.close()


@needs_key
def test_a_bull_off_family_and_a_family_with_no_live_darts_sign_nothing(tmp_path):
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        bull = _gid("b0")
        _put(
            stats, bull, "50", None, "bull", mode="bulloff",
            config={"players": ["ann", "bob"]}, x=10.0, y=12.0)
        sign_run.sign_ids(ctx, [bull])
        empty = _gid("b1")
        stats.new_game(empty, "x01", {"start": 501, "double_out": True}, "Ada", "seat-n1", 1.0)
        sign_run.sign_ids(ctx, [empty])
        voided = _gid("b2")
        _s20(stats, voided)
        with stats._lock, stats._db:
            stats._db.execute("UPDATE throws SET voided=1 WHERE run_id=?", (voided,))
        sign_run.sign_ids(ctx, [voided])
        sign_run.wait()
        assert _kinds(stats, bull) == []
        assert _kinds(stats, empty) == []
        assert _kinds(stats, voided) == []
        assert [row for row in ctx.lines if row.get("type") == "sign_failed"] == []
    finally:
        stats.close()


@needs_key
def test_after_restart_outcome_table(tmp_path):
    """Every stored outcome: finished, active+over, active+not, abandoned+not, abandoned+over."""
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        active_over = _gid("s1")
        _d20(stats, active_over, started=1_790_000_100.0)
        sign_run.sign_restart(ctx, abandoning=False)
        sign_run.wait()
        body = _signed(stats, active_over)
        assert body["outcome"] == "finished"
        row = [g for g in stats.games() if g["run_id"] == active_over][0]
        assert row["status"] == "finished"
        assert row["metric"] == 1.0
        assert row["metric_kind"] == "lower_better"

        with stats._lock, stats._db:
            stats._db.execute(
                "UPDATE throws SET corrected=1 WHERE run_id=?", (active_over,))
        sign_run.sign_restart(ctx, abandoning=False)
        sign_run.wait()
        assert _kinds(stats, active_over) == [1701]

        fresh = _gid("s2")
        _s20(stats, fresh, started=1_790_000_200.0)
        sign_run.sign_restart(ctx, abandoning=True)
        sign_run.wait()
        assert _signed(stats, fresh)["outcome"] == "abandoned"

        held, held_stats = _store(tmp_path, "held")
        try:
            held_ctx = _Ctx(held, held_stats)
            staying = _gid("s3")
            _s20(held_stats, staying)
            sign_run.sign_restart(held_ctx, abandoning=False)
            sign_run.wait()
            assert _kinds(held_stats, staying) == []
            assert held_ctx.lines == []
        finally:
            held_stats.close()

        left = _gid("s4")
        _s20(stats, left, started=1_790_000_300.0)
        assert stats.abandon_runs([left], 1_790_000_700.0) == 1
        sign_run.sign_restart(ctx, abandoning=True)
        sign_run.wait()
        assert _signed(stats, left)["outcome"] == "abandoned"

        done = _gid("s5")
        _s20(stats, done, started=1_790_000_400.0)
        stats.finish_game(done, 1_790_000_450.0, 1.0, "lower_better", {})
        before = len(_skipped(ctx, "mismatch"))
        sign_run.sign_restart(ctx, abandoning=False)
        sign_run.wait()
        assert _kinds(stats, done) == []
        assert len(_skipped(ctx, "mismatch")) == before + 1

        closed = _gid("s6")
        _d20(stats, closed, started=1_790_000_500.0)
        assert stats.abandon_runs([closed], 1_790_000_800.0) == 1
        sign_run.sign_restart(ctx, abandoning=False)
        sign_run.wait()
        assert _kinds(stats, closed) == []
        assert len(_skipped(ctx, "mismatch")) == before + 2
    finally:
        stats.close()


@needs_key
def test_a_finished_row_reuses_its_stored_end(tmp_path):
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        gid = _gid("t1")
        _d20(stats, gid, started=1_700_000_000.0)
        stats.finish_game(gid, 1_700_000_500.0, 1.0, "lower_better", {})
        sign_run.sign_restart(ctx, abandoning=False)
        sign_run.wait()
        body = _signed(stats, gid)
        assert body["played_ts"] == 1_700_000_000
        assert body["ended_ts"] == 1_700_000_500
        assert body["outcome"] == "finished"
    finally:
        stats.close()


def _finish_checkout(stats, gid, *, config):
    _d20(stats, gid, started=1_700_000_000.0, config=config)
    stats.finish_game(gid, 1_700_000_100.0, 1.0, "lower_better", {})


@needs_key
def test_a_synced_start_signed_on_restart_while_synced_has_no_tu(tmp_path, monkeypatch):
    monkeypatch.setattr(sign_run, "clock_synced", lambda: True)
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        gid = _gid("c1")
        _finish_checkout(stats, gid, config={
            "start": 40, "double_out": True, "clock_synced_at_start": True})
        sign_run.sign_restart(ctx, abandoning=False)
        sign_run.wait()
        assert "tu" not in _signed(stats, gid)
    finally:
        stats.close()


@needs_key
def test_an_unsynced_start_signed_on_restart_is_tu(tmp_path, monkeypatch):
    monkeypatch.setattr(sign_run, "clock_synced", lambda: True)
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        gid = _gid("c2")
        _finish_checkout(stats, gid, config={
            "start": 40, "double_out": True, "clock_synced_at_start": False})
        sign_run.sign_restart(ctx, abandoning=False)
        sign_run.wait()
        assert _signed(stats, gid)["tu"] is True
    finally:
        stats.close()


@needs_key
def test_a_restart_with_no_stored_clock_sample_is_tu(tmp_path, monkeypatch):
    monkeypatch.setattr(sign_run, "clock_synced", lambda: True)
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        missing = _gid("c3")
        _finish_checkout(stats, missing, config={"start": 40, "double_out": True})
        sign_run.sign_restart(ctx, abandoning=False)
        sign_run.wait()
        assert _signed(stats, missing)["tu"] is True
    finally:
        stats.close()


@needs_key
def test_a_restart_with_a_damaged_clock_sample_is_tu(tmp_path, monkeypatch):
    monkeypatch.setattr(sign_run, "clock_synced", lambda: True)
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        gid = _gid("c4")
        _finish_checkout(stats, gid, config={
            "start": 40, "double_out": True, "clock_synced_at_start": 1})
        sign_run.sign_restart(ctx, abandoning=False)
        sign_run.wait()
        assert _signed(stats, gid)["tu"] is True
    finally:
        stats.close()


@needs_key
def test_a_later_correction_keeps_the_root_clock(tmp_path):
    out, stats = _store(tmp_path)
    try:
        key = rig_key.load(str(out))
        assert key is not None
        gid = _gid("t2")
        started = 1_790_000_100.0
        stats.new_game(gid, "x01", {"start": 501, "double_out": True}, "Ada", "seat-n1", started)
        stats.add_throw(
            gid, 0, 0, started, "T20", 20, "triple", 1.0, 1.0, None,
            "auto", False, False, {})
        now = int(time.time())
        root = result_event.sign_or_amend(
            stats, X01(501, True), [{"run_id": gid}],
            [{"id": 1, "score": "T20", "ring": "triple", "bounce": 0, "voided": 0,
              "round_idx": 0, "context": {}}],
            [None], rig_id="seat-n1", rig_key=key, played_ts=1_790_000_100,
            ended_ts=1_790_000_200, outcome="abandoned",
            clock_synced_at_start=False, clock_synced_now=False,
            created_at=now, received_ts=float(now))
        assert root is not None and _body(root)["tu"] is True
        with stats._lock, stats._db:
            stats._db.execute("UPDATE throws SET corrected=1 WHERE run_id=?", (gid,))
        game = X01(501, True)
        st = _St(gid, game)
        st.game_started_ts = 9
        ctx = _Ctx(out, stats)
        sign_run.sign_run(ctx, st, trigger="correction")
        sign_run.wait()
        found = stats.signed_events_for_gid(gid)
        assert [evt["kind"] for evt in found] == [1701, 1706]
        body = _body(found[1])
        assert body["played_ts"] == 1_790_000_100
        assert body["ended_ts"] == 1_790_000_200
        assert body["tu"] is True
        assert "T20!" in _leg_text(body)
    finally:
        stats.close()


@needs_key
def test_live_times_prefer_an_int_stamp_and_fall_back_to_the_row(tmp_path):
    out, stats = _store(tmp_path)
    try:
        ctx = _Ctx(out, stats)
        stamped = _gid("t3")
        _s20(stats, stamped, started=1_700_000_000.0)
        st = _St(stamped, X01(501, True))
        st.game_started_ts = 1_790_000_600
        sign_run.sign_run(ctx, st, trigger="end")
        sign_run.wait()
        assert _signed(stats, stamped)["played_ts"] == 1_790_000_600

        fallback = _gid("t4")
        _s20(stats, fallback, started=1_700_000_000.0)
        sign_run.sign_run(ctx, _St(fallback, X01(501, True)), trigger="end")
        sign_run.wait()
        assert _signed(stats, fallback)["played_ts"] == 1_700_000_000
        assert [row for row in ctx.lines if row.get("type") == "sign_failed"] == []
    finally:
        stats.close()


@needs_key
def test_a_live_seat_uses_the_session_player_name(tmp_path):
    out, stats = _store(tmp_path)
    try:
        key = rig_key.load(str(out))
        assert key is not None
        when = int(time.time()) - 60
        _signer, evt = _consent(key, "Ada", when, "g-ada")
        gid = _gid("t5")
        _s20(stats, gid)
        ctx = _Ctx(out, stats)

        def upload_identity(name):
            if name == "Ada":
                return {"player_pass": evt}
            return {"player_npub": ""}

        ctx.upload_identity = upload_identity
        sign_run.sign_run(ctx, _St(gid, X01(501, True), player="Ada"), trigger="end")
        sign_run.wait()
        body = _signed(stats, gid)
        assert body["pl"] == [{
            "seat": 0, "pk": evt["pubkey"], "name": "Ada", "pass": evt["id"],
        }]
    finally:
        stats.close()


@needs_key
def test_recorded_seats_resolve_by_name_by_case_and_by_resident_file(tmp_path):
    out, stats = _store(tmp_path)
    try:
        key = rig_key.load(str(out))
        assert key is not None
        when = int(time.time()) - 60
        ada, ada_pass = _consent(key, "Ada", when, "g-ada")
        bea = identity.generate()[1]
        identity.save(str(out), "Bea", bea)
        assert board_residents.ensure(
            str(out), "seat-n1", time.time(), name_of=lambda _n, _s: "Bea") == [bea.npub]
        cal = identity.generate()[1]
        bad = out / "residents" / board_residents.resident_name(cal.npub)
        bad.write_text("[]", encoding="utf-8")
        gid = _gid("t6")
        stats.new_game(gid, "x01", {
            "start": 501, "double_out": True,
            "players": ["Ada", "Bea", "Cal"],
            "player_ids": {
                "Ada": {"npub": ada.npub, "grant_id": "g-ada"},
                "bea": {"npub": bea.npub},
                "Cal": {"npub": cal.npub},
            },
        }, "Ada", "seat-n1", 1_790_000_600.0)
        stats.add_throw(
            gid, 0, 0, 1_790_000_600.0, "S20", 20, "single", 1.0, 1.0, None,
            "auto", False, False, {})
        ctx = _Ctx(out, stats)
        ctx.guests = _Guests({"g-ada": ada_pass})

        def play_ids_from_config(cfg):
            ids = cfg.get("player_ids") if type(cfg) is dict else None
            return ids if type(ids) is dict else {}

        ctx.play_ids_from_config = play_ids_from_config
        sign_run.sign_restart(ctx, abandoning=True)
        sign_run.wait()
        body = _signed(stats, gid)
        assert body["outcome"] == "abandoned"
        assert body["pl"][0] == {
            "seat": 0, "pk": ada_pass["pubkey"], "name": "Ada", "pass": ada_pass["id"],
        }
        assert body["pl"][1]["name"] == "Bea" and body["pl"][1].get("anon") is not True
        assert body["pl"][2] == {"seat": 2, "anon": True}
        assert [row for row in ctx.lines if row.get("type") == "sign_failed"] == []
    finally:
        stats.close()


@needs_key
def test_a_successful_sign_with_no_log_hook_does_not_raise(tmp_path):
    out, stats = _store(tmp_path)
    try:
        gid = _gid("t7")
        _s20(stats, gid)

        class _Quiet:
            def __init__(self, out_dir, store):
                self.out_dir = out_dir
                self.stats = store
                self.rig_id = "seat-n1"

        sign_run.sign_run(_Quiet(str(out), stats), _St(gid, X01(501, True)), trigger="end")
        sign_run.wait()
        assert _kinds(stats, gid) == [1701]
    finally:
        stats.close()
