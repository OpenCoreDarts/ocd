"""The one invariant every correction sequence must keep.

    central's live throws  ==  the board's live stats rows
    (latest label per capture id, minus every id a removed-dart record voids)

and no capture id ever carries two DIFFERENT darts (a correction relabels the same dart: its
proposal stays; another dart's label on these frames would change it).

A void of a valid throw is the worst outcome: it silently deletes a real dart from every count and
from training. Three releases in a row a sequence the hand-written tests missed still voided a dart, so
beside the named repros there is a property test: many seeded random sequences of detect / ✓ Confirm
/ pull / takeout / ↩ Revert / Undo / 👻 / ➕ front + end / 💥 / review correct / post-commit correct /
Clear / new game / abandon / typed-in throw / missed the board, batch review on and off, one and two
players. A failure prints the seed and the sequence, so it replays exactly.
"""
import os
import random
from collections import Counter
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_bounce import _frames
from trainer.tests.test_record_ids import _revert
from trainer.tests.test_removed_dart_record import _Sub, _Walk, _removed


#: x01 for the property test: 301 straight out, so a few visits reach a bust and a checkout
X01: dict[str, Any] = {"start": 301, "double_out": False}


def _cl(tmp_path, batch=True, rounds=5, players=None, mode="count_up"):
    sub = _Sub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", throw_source=_Walk(),
                     batch_review=batch, submitter=sub)
    cl = TestClient(app)
    cfg: dict[str, Any] = dict(X01) if mode == "x01" else {"rounds": rounds}
    if players:
        cfg["players"] = list(players)
    assert cl.post("/game/new", json={"mode": mode, "config": cfg}).status_code == 200
    return cl, sub


def _y(mm):
    return None if not mm else round(float(mm["y"]), 3)


def central(sub):
    latest = {}
    for t in sub.throws:
        if t.get("dart_index") and t.get("record") is None:
            latest[t["capture_id"]] = t
    voided = {m["voided_capture_id"] for m in _removed(sub) if m.get("voided_capture_id")}
    return {c: t for c, t in latest.items() if c not in voided}, voided


def local_rows(cl):
    stats = cl.app.state.ctx.stats
    out = []
    for g in stats.games():
        out += [r for r in stats.throws(g["run_id"]) if not r["voided"]]
    return out


def violations(cl, sub) -> list[str]:
    bad = []
    live, voided = central(sub)
    cen = Counter((t["score"], _y(t.get("confirmed_mm"))) for t in live.values())
    loc = Counter((r["score"], None if r["y_mm"] is None else round(float(r["y_mm"]), 3))
                  for r in local_rows(cl))
    if cen != loc:
        bad.append("central != local: only central %s, only local %s"
                   % (dict(cen - loc), dict(loc - cen)))
    darts = {}
    for t in sub.throws:
        if t.get("dart_index") and t.get("record") is None:
            darts.setdefault(t["capture_id"], set()).add(_y(t.get("proposed_mm")))
    two = {c: v for c, v in darts.items() if len(v) > 1}
    if two:
        bad.append("one capture id, two darts: %s" % two)
    sent = set(darts)
    stray = voided - sent
    if stray:
        bad.append("a void names a throw central never got: %s" % sorted(stray))
    return bad


def game_darts(st):
    """The darts the running game itself counted (its own state), across every seat."""
    s = st.game.state() if st.game is not None else None
    if not s:
        return None
    pp = s.get("per_player")
    rows = pp if isinstance(pp, list) else [s]
    n = 0
    for r in rows:
        v = r.get("darts_thrown", r.get("darts"))
        if not isinstance(v, int):
            return None
        n += v
    return n


def game_rows(cl):
    """The board's live stats rows of the running game (every seat's run)."""
    st, stats = cl.app.state.ctx.st, cl.app.state.ctx.stats
    rid = st.run_id or ""
    return [r for g in stats.games() if rid and (g["run_id"] == rid or g["run_id"].startswith(rid + "-p"))
            for r in stats.throws(g["run_id"]) if not r["voided"]]


def _drain(cl):
    """End the session the way a board does: confirm what is held, pull."""
    st = cl.app.state.ctx.st
    if st.game is None:
        return
    if st.held and cl.app.state.ctx.batch_review:
        cl.post("/visit/commit")
    cl.post("/visit/new")


def _assert_ok(cl, sub, what="", game_count=None):
    _drain(cl)
    bad = violations(cl, sub)
    # A dart dropped from BOTH sides keeps central == local; the game's own count catches it.
    if game_count is None:
        game_count = True
    n = game_darts(cl.app.state.ctx.st) if game_count else None
    if n is not None and n != len(game_rows(cl)):
        bad.append("the game counted %d darts, the board's stats hold %d" % (n, len(game_rows(cl))))
    assert not bad, "%s\n%s" % (what, "\n".join(bad))


def _resume_unpaired(cl):
    """↩ Revert pull whose card restore_record_ids could not pair: everything the real function
    does first (the history darts the flush sent are marked flushed) happens, then the card is left
    without stamps and the call answers "unpaired" — the state a real mismatch leaves."""
    import trainer.routes.game as g
    real = g._restore_record_ids

    def unpaired(st, snap):
        real(st, snap)
        for h in snap["held"]:
            h.pop("record_index", None)
            h.pop("flushed_capture_id", None)
        return False
    with mock.patch.object(g, "_restore_record_ids", unpaired):
        return cl.post("/visit/resume")


# ── the repros ─────────────────────────────────────────────

def test_b1_nonbatch_game_over_then_revert_then_pull(tmp_path):
    """Batch review OFF: dart 3 ends the game and commit flushes the visit INLINE, before the pull.
    The snapshot holds those darts in history only — never owed by the revert, never voided."""
    cl, sub = _cl(tmp_path, batch=False, rounds=1)
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    assert st.finished
    _revert(cl)
    assert st.revert_open == {}
    cl.app.state.pipe.do_takeout(_frames(), "test", {})
    assert [m["reason"] for m in _removed(sub)] == []
    _assert_ok(cl, sub)


def test_b1_nonbatch_game_over_revert_new_game(tmp_path):
    cl, sub = _cl(tmp_path, batch=False, rounds=1)
    for _ in range(3):
        cl.post("/detect")
    _revert(cl)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    assert _removed(sub) == []
    _assert_ok(cl, sub)


def test_b1_batch_all_typed_in_game_over(tmp_path):
    cl, sub = _cl(tmp_path, batch=True, rounds=1)
    for y in (40.0, 41.0, 42.0):
        assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": y}}).status_code == 200
    _revert(cl)
    cl.app.state.pipe.do_takeout(_frames(), "test", {})
    assert _removed(sub) == []
    _assert_ok(cl, sub)


def test_s1_revert_then_confirm_then_undo(tmp_path):
    """The card comes back, ✓ Confirm re-commits it under its own ids, then /undo the last dart: a
    throw central has — it gets a void and its folder stays for the upload job."""
    cl, sub = _cl(tmp_path)
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    _revert(cl)
    st.empty_anchor = None          # the board cannot be proven empty: the visit stays open
    assert cl.post("/visit/commit").status_code == 200
    t03 = Path(st.round_dir) / "throw-03"
    assert cl.post("/undo").status_code == 200
    assert t03.exists()
    assert [m["reason"] for m in _removed(sub)] == ["undone"]
    _assert_ok(cl, sub)


def test_s1_batch_revert_undo_kept_then_card(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    for step in ("det", "det", "confirm", "det"):
        _step(cl, step)
    _revert(cl)
    st.empty_anchor = None
    cl.post("/visit/commit")
    cl.post("/undo")
    cl.post("/undo")
    _assert_ok(cl, sub)


def test_s2_a_typed_in_game_ender_after_a_confirm_then_revert_then_pull(tmp_path):
    """✓ Confirm darts 1-2, dart 3 typed in ends the game (inline flush), pull, revert, pull: the
    staged Confirm no longer describes the visit, so the board's own stats must not void dart 1
    twice and lose the typed-in dart."""
    cl, sub = _cl(tmp_path, batch=True, rounds=1)
    st = cl.app.state.ctx.st
    _step(cl, "det")
    _step(cl, "det")
    assert cl.post("/visit/commit").status_code == 200
    assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 40.0}}).status_code == 200
    assert st.confirm_snapshot is None
    _revert(cl)
    cl.app.state.pipe.do_takeout(_frames(), "test", {})
    _assert_ok(cl, sub)


def test_s3_new_game_after_an_unpaired_revert_records_the_card_and_supersedes_the_originals(tmp_path):
    """The held darts of an unpaired revert carry no stamp: each gets its own `cleared` record, and
    the originals on central are duplicates of those darts — `superseded`, not a second `cleared`."""
    cl, sub = _cl(tmp_path, batch=True)
    _step(cl, "det")
    _step(cl, "det")
    cl.app.state.pipe.do_takeout(_frames(), "test", {})
    assert _resume_unpaired(cl).status_code == 200
    assert cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 5}}).status_code == 200
    reasons = Counter((m["reason"], bool(m.get("voided_capture_id"))) for m in _removed(sub))
    assert reasons == {("cleared", False): 2, ("superseded", True): 2}, reasons
    _assert_ok(cl, sub)


def test_s3_abandon_after_a_revert_records_each_held_dart(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    _step(cl, "det")
    _step(cl, "det")
    _revert(cl)
    assert cl.post("/game/abandon", json={}).status_code == 200
    ms = _removed(sub)
    assert [m["reason"] for m in ms] == ["cleared", "cleared"]
    assert all(m["voided_capture_id"] and m["has_frames"] for m in ms)
    assert violations(cl, sub) == []


def test_a_revert_that_cannot_prove_its_owed_throws_voids_nothing(tmp_path):
    """Fail closed: the flush holds more card throws than the card had darts — nothing is owed."""
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    _step(cl, "det")
    _step(cl, "det")
    cl.app.state.pipe.do_takeout(_frames(), "test", {})
    st.takeout_snapshot["n_flushed"] = 1
    st.takeout_snapshot["held"] = st.takeout_snapshot["held"][:1]
    assert cl.post("/visit/resume").status_code == 200
    assert st.revert_open == {}


# ── A dart typed in after a pull ends the revert window ──────
#
# Two 3-dart visits, pull, ➕ on the empty card, ↩ Revert pull, pull, ↩ Revert, pull: the board's
# stats ended [51,52,54,55,56] while central had all six. ➕ / 💥 / missed did not end the revert
# window (only hold() did), the revert put the typed-in dart on top of the restored card (4 darts),
# the pull kept 3 and dropped the 4th, and the snapshot counted 4 flushed so the next revert voided
# a valid row of the visit before.

def _two_visits_then_pull(cl):
    pipe = cl.app.state.pipe
    for _ in range(2):
        for _ in range(3):
            cl.post("/detect")
        pipe.do_takeout(_frames(), "test", {})


@pytest.mark.parametrize("verb", ["add", "bounce", "missed"])
def test_a_dart_typed_in_after_a_pull_ends_the_revert_window(tmp_path, verb):
    cl, sub = _cl(tmp_path)
    st = cl.app.state.ctx.st
    _two_visits_then_pull(cl)
    assert st.takeout_snapshot is not None
    path, body = {"add": ("/review/add", {"contact_mm": {"x": 0.0, "y": 77.0}}),
                  "bounce": ("/review/bounce", {}),
                  "missed": ("/review/missed", {})}[verb]
    assert cl.post(path, json=body).status_code == 200
    assert st.takeout_snapshot is None                     # the next visit has begun, as hold() does
    assert cl.get("/status").json()["resumable"] is False  # ↩ Revert pull is not offered
    assert cl.post("/visit/resume").status_code == 409
    _assert_ok(cl, sub, verb)
    assert len(local_rows(cl)) == 7


def test_add_after_pull_revert_twice_sequence(tmp_path):
    cl, sub = _cl(tmp_path)
    pipe = cl.app.state.pipe
    _two_visits_then_pull(cl)
    cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 77.0}})
    for _ in range(2):
        cl.post("/visit/resume")
        pipe.do_takeout(_frames(), "test", {})
    _assert_ok(cl, sub, "add after pull, revert twice")


def test_a_revert_snapshot_counts_only_the_darts_a_commit_keeps():
    """commit_held keeps 3 darts; a snapshot of a 4-dart card must not claim 4 were flushed, or the
    revert voids a valid row of the visit before."""
    from types import SimpleNamespace
    from trainer.pipeline.takeout import visit_snapshot
    st = SimpleNamespace(game=None, history=[], ref_frames=None, empty_anchor=None,
                         held=[{"source": "model"}] * 4, round_dir="r", round_idx=1, visit_buf=[],
                         visit_frames=[], throw_in_visit=0, finished=False, throws_in_session=0,
                         run_id="x")
    assert visit_snapshot(st)["n_flushed"] == 3


def test_an_auto_bounce_after_the_pull_of_a_full_card_cannot_make_a_fourth_dart(tmp_path):
    """The other door: an auto-bounce after a takeout keeps the revert window open on purpose
    (decide._hold_auto_bounce). Reverting a full card would put it 4th, and the pull would drop it
    — so that revert is refused, the pull stands, and nothing is lost."""
    from trainer.pipeline.decide import _hold_auto_bounce
    cl, sub = _cl(tmp_path)
    st, pipe = cl.app.state.ctx.st, cl.app.state.pipe
    _two_visits_then_pull(cl)
    _hold_auto_bounce(pipe, 400, {}, "bounce", frames=_frames())
    assert len(st.held) == 1 and st.takeout_snapshot is not None
    assert cl.get("/status").json()["resumable"] is False     # ↩ is not offered
    r = cl.post("/visit/resume")
    assert r.status_code == 409 and "pull stands" in r.json()["detail"]
    assert st.takeout_snapshot is None and len(st.held) == 1   # no dead ↩ key, the bounce kept
    _assert_ok(cl, sub, "auto-bounce after a full pull")
    assert len(local_rows(cl)) == 7


@pytest.mark.parametrize("path,body", [
    ("/review/add", {"contact_mm": {"x": 0.0, "y": 70.0}}), ("/review/bounce", {}), ("/review/missed", {})])
def test_no_dart_is_typed_into_a_finished_game(tmp_path, path, body):
    """The game-count invariant found it (seed 4348): after the pull of a game's last visit, 💥 added a
    dart to the finished game. The game did not count it, the board's stats and central both kept
    it — a dart on both sides that no game holds."""
    cl, sub = _cl(tmp_path, rounds=1)
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    cl.post("/visit/commit")
    cl.app.state.pipe.do_takeout(_frames(), "test", {})
    assert st.game.is_over
    r = cl.post(path, json=body)
    assert r.status_code == 409 and r.json()["detail"] == "the game is over — start a new game"
    _assert_ok(cl, sub, path)
    assert len(game_rows(cl)) == 3


@pytest.mark.parametrize("path,body", [
    ("/review/add", {"contact_mm": {"x": 0.0, "y": 70.0}}), ("/review/bounce", {}), ("/review/missed", {})])
def test_no_dart_is_typed_in_after_the_dart_that_ended_the_game(tmp_path, path, body):
    """The fresh range found it (seeds 20028, 20069, 20113, 20221): a held dart had already ended
    the game (preview), and ➕ / 💥 / missed appended one more. hold() refuses that dart
    (visit_closed); the typed-in one was committed past the game's end — counted by no game, kept
    by the board's stats and central. An insert before the closing dart stays allowed: it is a
    dart of the visit, and the game re-reads the order."""
    cl, sub = _cl(tmp_path, rounds=1)
    cl.post("/detect")
    cl.post("/visit/commit")
    cl.post("/visit/new")                               # a one-dart visit; the round has 2 left
    cl.post("/detect")
    cl.post("/detect")
    assert cl.app.state.pipe.preview()["preview_visit_closed"]
    r = cl.post(path, json=body)
    assert r.status_code == 409 and "pull the darts" in r.json()["detail"]
    _assert_ok(cl, sub, path)
    assert len(game_rows(cl)) == 3


def test_an_insert_before_the_closing_dart_is_allowed_one_past_it_is_not(tmp_path):
    """x01 170 straight out, 40 left, then S20 S20 on the card: the second S20 checks out. A missed
    dart 1 recovered at slot 1 keeps the checkout last — allowed. A scoring one there would check
    out at dart 2 and leave a dart past it — refused, the card unchanged."""
    from trainer.tests.test_batch_review import S10, S20, T20, FixedModel
    sub = _Sub()
    cl = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                               throw_source=FixedModel(T20, T20, S10, S20, S20), batch_review=True,
                               submitter=sub))
    cl.post("/game/new", json={"mode": "x01", "config": {"start": 170, "double_out": False}})
    for _ in range(3):
        cl.post("/detect")
    cl.post("/visit/commit")
    cl.post("/visit/new")
    cl.post("/detect")
    cl.post("/detect")
    st = cl.app.state.ctx.st
    r = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 60.0}, "idx": 0})
    assert r.status_code == 409 and len(st.held) == 2
    assert cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 200.0}, "idx": 0}).status_code == 200
    assert len(st.held) == 3
    _assert_ok(cl, sub, "insert before the checkout")


def test_a_typed_throw_never_jumps_ahead_of_darts_on_the_card(tmp_path):
    """The fresh range found it (seeds 20113, 20221): two darts on the card, then POST /throw
    committed a typed dart AHEAD of them — a 4-dart visit whose last dart lay past the game's end,
    counted by no game, kept by the board's stats and central. Batch review never sends /throw
    (✓ Confirm commits the card); with darts on the card it is refused."""
    cl, sub = _cl(tmp_path, rounds=1)
    cl.post("/detect")
    cl.post("/detect")
    r = cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 30.0}})
    assert r.status_code == 409 and "Confirm" in r.json()["detail"]
    _assert_ok(cl, sub, "throw ahead of the card")
    assert len(game_rows(cl)) == 2


_STEPS = {
    "plain": ["det", "det", "det", "revert"],
    "confirm": ["det", "det", "det", "revert", "confirm"],
    "midconfirm": ["det", "det", "confirm", "det", "pull", "revert"],
    "twice": ["det", "det", "det", "revert", "revert"],
    "edits": ["det", "det", "det", "revert", "rm1", "add_front70", "pull", "revert", "rm0", "add_end80"],
    "correct-bounce": ["det", "det", "det", "revert", "correct0", "bounce2"],
    "clear": ["det", "det", "det", "revert", "clear", "det", "det", "det"],
    "gameover": ["det", "det", "det", "confirm", "pull", "revert", "confirm"],
    "nonbatch": ["det", "det", "det", "revert"],
    "nonbatch-undo": ["det", "det", "det", "revert", "pull", "revert", "undo", "det"],
}


def _step(cl, step):
    calls = {
        "det": ("/detect", None), "confirm": ("/visit/commit", None), "pull": ("/visit/new", None),
        "undo": ("/undo", None), "clear": ("/review/clear", None),
        "rm0": ("/review/remove", {"idx": 0, "reason": "phantom"}),
        "rm1": ("/review/remove", {"idx": 1, "reason": "phantom"}),
        "add_front70": ("/review/add", {"contact_mm": {"x": 0.0, "y": 70.0}, "idx": 0}),
        "add_end80": ("/review/add", {"contact_mm": {"x": 0.0, "y": 80.0}}),
        "correct0": ("/review/correct", {"idx": 0, "contact_mm": {"x": 0.0, "y": 90.0}}),
        "bounce2": ("/review/bounce", {"idx": 2}),
    }
    if step == "revert":
        _revert(cl)
        return
    path, body = calls[step]
    cl.post(path, json=body) if body is not None else cl.post(path)


@pytest.mark.parametrize("seq", sorted(_STEPS))
def test_the_revert_paths_keep_the_invariant(tmp_path, seq):
    cl, sub = _cl(tmp_path, batch=not seq.startswith("nonbatch"), rounds=1 if seq == "gameover" else 5)
    for step in _STEPS[seq]:
        _step(cl, step)
    _assert_ok(cl, sub, seq)
    assert not [m for m in _removed(sub) if m["reason"] == "superseded"], seq


# ── the property test ───────────────────────────────────────────────────────────────────────────

def _op(cl, rng, name, mode="count_up"):
    st = cl.app.state.ctx.st
    n = len(st.held or [])
    if name == "detect":
        cl.post("/detect")
    elif name == "confirm":
        cl.post("/visit/commit")
    elif name == "pull":
        cl.post("/visit/new")
    elif name == "takeout":
        if st.game is not None:
            cl.app.state.pipe.do_takeout(_frames(), "test", {})
    elif name == "revert":
        cl.post("/visit/resume")
    elif name == "takeout_revert":
        if st.game is not None:
            cl.app.state.pipe.do_takeout(_frames(), "test", {})
            cl.post("/visit/resume")
    elif name == "unpaired_revert":
        # ↩ Revert pull whose card cannot be paired with the flush (restore_record_ids says no)
        if st.game is not None:
            cl.app.state.pipe.do_takeout(_frames(), "test", {})
            _resume_unpaired(cl)
    elif name == "revert_unproven_board":
        st.empty_anchor = None              # the next revert's board cannot be proven empty
        cl.post("/visit/resume")
    elif name == "undo":
        cl.post("/undo")
    elif name == "phantom" and n:
        cl.post("/review/remove", json={"idx": rng.randrange(n), "reason": rng.choice(["phantom", "remove"])})
    elif name == "add_front":
        cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 60.0 + rng.random() * 30}, "idx": 0})
    elif name == "add_end":
        cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 60.0 + rng.random() * 30}})
    elif name == "bounce":
        cl.post("/review/bounce", json={"idx": rng.randrange(n) if n and rng.random() < 0.6 else None})
    elif name == "review_correct" and n:
        cl.post("/review/correct", json={"idx": rng.randrange(n),
                                         "contact_mm": {"x": 0.0, "y": 100.0 + rng.random() * 50}})
    elif name == "correct":
        cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 100.0 + rng.random() * 50}})
    elif name == "clear":
        cl.post("/review/clear")
    elif name == "new_game":
        cfg: dict[str, Any] = dict(X01) if mode == "x01" else {"rounds": rng.choice([1, 2])}
        if rng.random() < 0.4:
            cfg["players"] = ["ann", "bob"]
        cl.post("/game/new", json={"mode": mode, "config": cfg})
    elif name == "t20":                  # x01: big darts, so a visit can bust or check out
        cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 103.0}})
    elif name == "abandon":
        cl.post("/game/abandon", json={})
    elif name == "typed":
        cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 20.0 + rng.random() * 20}})
    elif name == "missed":
        cl.post("/review/missed", json={})


OPS = (["detect"] * 6 + ["confirm"] * 2 + ["pull"] * 2 + ["takeout", "revert"] * 2
       + ["takeout_revert"] * 4 + ["unpaired_revert"] * 2
       + ["revert_unproven_board", "undo", "undo", "phantom", "add_front", "add_end", "bounce",
          "review_correct", "correct", "clear", "new_game", "abandon", "typed", "missed"])
N_SEQ = int(os.environ.get("DT_REVERT_PROPERTY_N", "160"))


#: x01 runs add big darts (T20 by ➕, and the throw source's own) so a 301 busts and checks out
OPS_X01 = OPS + ["t20"] * 6


def _run_seed(tmp_path, seed, mode="count_up", game_count=None):
    """count_up keeps its random stream exactly as before (the pinned seeds replay); x01 draws
    from its own op list."""
    rng = random.Random(seed)
    batch = rng.random() < 0.7
    players = ["ann", "bob"] if rng.random() < 0.35 else None
    cl, sub = _cl(tmp_path / ("s%d%s" % (seed, mode)), batch=batch, rounds=rng.choice([1, 2, 3]),
                  players=players, mode=mode)
    ops = OPS_X01 if mode == "x01" else OPS
    seq = []
    for _ in range(rng.randrange(8, 26)):
        name = rng.choice(ops)
        seq.append(name)
        _op(cl, rng, name, mode)
        if cl.app.state.ctx.st.game is None and rng.random() < 0.7:
            _op(cl, rng, "new_game", mode)
            seq.append("new_game")
    _assert_ok(cl, sub, "seed %d mode=%s batch=%s players=%s seq=%s"
               % (seed, mode, batch, players, seq), game_count=game_count)


# A fresh range, outside CI (the fixed seeds stay small):
#   DT_REVERT_PROPERTY_N=2000 DT_REVERT_PROPERTY_BASE=20000 python3 -m pytest \
#       trainer/tests/test_revert_invariant.py -q -k random
# A failure names its seed and mode; pin it in test_seeds_the_long_run_found.
BASE = int(os.environ.get("DT_REVERT_PROPERTY_BASE", "4300"))
N_X01 = int(os.environ.get("DT_REVERT_PROPERTY_N_X01", str(max(N_SEQ // 4, 8))))


@pytest.mark.parametrize("chunk", range(8))
def test_random_review_sequences_keep_the_invariant(tmp_path, chunk):
    for k in range(chunk, N_SEQ, 8):
        _run_seed(tmp_path, BASE + k)


@pytest.mark.parametrize("chunk", range(4))
def test_random_x01_sequences_keep_the_invariant(tmp_path, chunk):
    """x01 301 straight out: busts and checkouts inside the same review verbs."""
    for k in range(chunk, N_X01, 4):
        _run_seed(tmp_path, BASE + k, "x01")


# Seeds the 1000-sequence run found, kept whatever N_SEQ is:
#   4482  a 4th dart after a 1-dart ✓ Confirm (review add counted the card only); the pull dropped
#         it and a revert of that visit voided an older valid row of the board's stats
#   4616  /correct after game over + revert: the resume had forgotten the inline flush's payload,
#         so the correction never reached central
#   5013  (same root as 4482, with a bounce)
#   21483 ➕ after a pull, then ↩ Revert twice: the typed-in dart rode the restored card as a
#         4th, the pull dropped it, and the second revert voided a valid row of the visit before
#   4348  💥 after the pull of a finished game's last visit: a dart no game counted, kept by the
#         board's stats and central alike (found by the game-count invariant)
#   20028 ➕ appended after the held dart that ended the game; committed past its end
#   20113 a typed /throw committed ahead of two darts on the card: a 4-dart visit
#   20597 ➕ INSERTED before the dart that ended the game, leaving a dart past it
@pytest.mark.parametrize("seed", [4482, 4616, 5013, 21483, 4348, 20028, 20113, 20597])
def test_seeds_the_long_run_found(tmp_path, seed):
    _run_seed(tmp_path, seed)


def _refused_removed(cl, sub):
    """Removed records of darts the game refused, on central's queue and in the board's stats."""
    queued = [m for m in _removed(sub) if m.get("reason") == "refused"]
    local = [r for r in cl.app.state.ctx.stats.removed_darts() if r.get("reason") == "refused"]
    return queued, local


def test_a_dart_the_finished_seat_refuses_is_not_committed(tmp_path):
    """Pass-the-board: once a seat has thrown its last dart the match is still open, so a
    further commit reaches the game. The seat's game refuses it; that dart must not land in
    the board's counted stats or go to central as a counted dart. Its frames stay as a
    removed record with reason refused."""
    cl, sub = _cl(tmp_path, batch=False, rounds=1, players=["ann", "bob"])
    for _ in range(3):
        assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 40.0}}).status_code == 200
    st = cl.app.state.ctx.st
    assert st.game.games[0].is_over and not st.game.is_over
    n_game = game_darts(st)
    n_stats = len(game_rows(cl))
    r = cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 41.0}})
    assert r.status_code == 409
    assert game_darts(st) == n_game
    assert len(game_rows(cl)) == n_stats
    queued, local = _refused_removed(cl, sub)
    assert len(queued) == 1 and queued[0]["has_frames"]
    assert len(local) == 1
    assert not any(t.get("dart_index") and t.get("record") is None
                   and (t.get("confirmed_mm") or {}).get("y") == 41.0 for t in sub.throws)
    cl.post("/visit/new")
    # The three counted darts flush on the pull; the refused one must not join them.
    assert len(central(sub)[0]) == n_stats
    _assert_ok(cl, sub, "finished seat refused dart", game_count=True)


def test_commit_leaves_a_dart_the_finished_seat_refuses_unrecorded(tmp_path):
    """The commit path itself: a dart offered after the seat's game is over raises, writes no
    counted stats row, and leaves the visit where the counted darts left it. The dart itself
    is kept as a removed record."""
    from trainer.pipeline.dart import Dart
    from trainer.pipeline.errors import GAME_REFUSED, PipelineConflict

    cl, sub = _cl(tmp_path, batch=False, rounds=1, players=["ann", "bob"])
    for _ in range(3):
        assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 40.0}}).status_code == 200
    st = cl.app.state.ctx.st
    assert st.game.games[0].is_over and not st.game.is_over
    n_stats = len(game_rows(cl))
    n_central = len(central(sub)[0])
    tiv = st.throw_in_visit
    dart = Dart(confirmed={"x": 0.0, "y": 41.0}, proposed={"x": 0.0, "y": 41.0}, source="manual")
    try:
        cl.app.state.pipe.commit(_frames(), dart)
    except PipelineConflict as exc:
        assert exc.status == 409 and exc.detail == GAME_REFUSED
    else:
        raise AssertionError("commit recorded a dart the seat refused")
    assert len(game_rows(cl)) == n_stats
    assert st.throw_in_visit == tiv
    assert len(central(sub)[0]) == n_central
    queued, local = _refused_removed(cl, sub)
    assert len(queued) == 1 and queued[0]["has_frames"]
    assert len(local) == 1
    assert not any(t.get("dart_index") and t.get("record") is None
                   and (t.get("confirmed_mm") or {}).get("y") == 41.0 for t in sub.throws)


# Pass-the-board (count_up for two, batch review on or off): a dart committed for a seat
# whose round the game already counts as done is refused by the game, and is not written
# to the board's stats or sent to central.
@pytest.mark.parametrize("seed", [4383, 4407])
def test_pass_the_board_a_dart_the_game_refused_for_a_seat_is_not_recorded(tmp_path, seed):
    _run_seed(tmp_path, seed, game_count=True)
