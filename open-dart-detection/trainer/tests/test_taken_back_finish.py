"""The dart that ended a game was read wrong and is taken back: the game goes on, and so do its lists."""
import json
from pathlib import Path

import pytest

from trainer.tests.conftest import StubMonitor, _blank_frames

AT = {"T20": {"x": 0.0, "y": 103.0}, "BULL": {"x": 0.0, "y": 1.0}, "MISS": {"x": 0.0, "y": 200.0}}
FINISH = ("T20", "T20", "BULL")
MODES = [("x01", {"start": 170, "catch_up": False}), ("party501", {"start": 170, "catch_up": False})]


@pytest.fixture
def play(mk_client, request):
    """A board on which ann and bob play from 170. With "review" darts wait on the card."""
    review = getattr(request, "param", "review") == "review"
    cl = mk_client(_blank_frames, **({"monitor": StubMonitor(), "batch_review": True} if review else {}))
    ctx = cl.app.state.ctx

    def ok(path, **body):
        r = cl.post(path, json=body)
        assert r.status_code == 200, r.text
        return r.json()

    def darts(*names):
        for name in names:
            ok("/review/add", contact_mm=AT[name]) if review else ok("/throw", confirmed_mm=AT[name])

    def lists():
        for f in Path(str(ctx.out_dir)).rglob("highscores.json"):
            return sorted({e["player"] for rows in json.loads(f.read_text()).values() for e in rows})
        return []

    cl.ok, cl.darts, cl.lists, cl.st = ok, darts, lists, ctx.st
    cl.pull = lambda: cl.app.state.test_hooks["pipe"].do_takeout(_blank_frames(), "pull", {"empty_change": 0})
    cl.rows = lambda: [(g["status"], g["metric"]) for g in ctx.stats.games(include_untracked=True)]
    cl.start = lambda mode, cfg: ok("/game/new", mode=mode, player="ann",
                                    config={"players": ["ann", "bob"], "double_out": True, **cfg})
    return cl


@pytest.mark.parametrize("mode, cfg", MODES)
def test_a_reverted_pull_takes_the_result_back(play, mode, cfg):
    play.start(mode, cfg)
    play.darts(*FINISH)
    play.pull()
    assert play.st.game.is_over and {s for s, _ in play.rows()} == {"finished"}
    before = play.lists()
    play.ok("/visit/resume")
    assert play.rows() == [("active", None)] * 2 and play.lists() == []
    play.ok("/review/correct", idx=2, contact_mm=AT["MISS"])
    play.ok("/visit/new")
    assert not play.st.game.is_over and play.st.game.current_player == "bob"
    play.darts(*FINISH)
    play.pull()
    assert play.st.game.is_over and {s for s, _ in play.rows()} == {"finished"}
    assert play.lists() == (["bob"] if before else [])


@pytest.mark.parametrize("play", ["at once"], indirect=True)
@pytest.mark.parametrize("path, body", [("/undo", {}), ("/correct", {"contact_mm": AT["MISS"]})])
def test_a_finish_booked_at_once_is_taken_back_too(play, path, body):
    play.start(*MODES[0])
    play.darts(*FINISH)
    assert play.lists() == ["ann"]
    play.ok(path, **body)
    assert not play.st.finished and play.rows() == [("active", None)] * 2 and play.lists() == []


@pytest.mark.parametrize("play", ["at once"], indirect=True)
def test_a_corrected_finish_that_still_ends_the_game_stays(play):
    play.start("x01", {**MODES[0][1], "double_out": False})
    play.darts(*FINISH)
    play.ok("/correct", contact_mm={"x": 1.0, "y": 2.0})
    assert play.st.finished and {s for s, _ in play.rows()} == {"finished"}


def test_a_leg_taken_back_keeps_the_legs_before_it(play):
    """Its score leaves the list, whether or not it was the last leg of the match."""
    def board():
        return sorted((e["player"], e["run_id"].rsplit("-", 1)[1])
                      for e in play.app.state.ctx.local_lb._data.get("x01_170", []))

    play.start("match501", {"start": 170, "legs": 2, "starter_mode": "off"})
    play.darts(*FINISH)
    play.pull()
    assert board() == [("ann", "l1")] and not play.st.finished
    play.ok("/visit/resume")
    assert board() == []
    play.pull()
    play.darts("MISS")
    play.pull()                                     # bob starts the second leg
    play.darts(*FINISH)
    play.pull()
    assert board() == [("ann", "l1"), ("ann", "l2")] and play.st.finished
    play.ok("/visit/resume")
    assert board() == [("ann", "l1")] and play.rows() == [("active", None)]


def test_only_this_games_scores_leave_the_list(play):
    play.app.state.ctx.local_lb.add({"player": "cat", "game_mode": "x01", "metric": 12,
                                     "metric_kind": "lower_better", "run_id": "other-p0"}, "1")
    play.start(*MODES[0])
    play.darts(*FINISH)
    play.pull()
    play.ok("/visit/resume")
    assert play.lists() == ["cat"]


def test_a_score_still_waiting_to_be_sent_stays_here(tmp_path):
    from trainer.central_client import Submitter
    from trainer.outbox import Outbox
    sub = Submitter(None, Outbox(str(tmp_path)), auto_flush=False)
    for kind, run in (("highscore", "g-p0"), ("elo", "g"), ("highscore", "h-p0"), ("throw", "g-p0")):
        sub.outbox.enqueue(kind, {"run_id": run})
    assert sub.withdraw_scores(["g", "g-p0", "g-p1"]) == 2
    left = [sub.outbox.load(p) for p in sub.outbox.pending()]
    assert [(j["kind"], j["payload"]["run_id"]) for j in left] == [("highscore", "h-p0"), ("throw", "g-p0")]
