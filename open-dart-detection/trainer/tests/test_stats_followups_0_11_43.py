"""Stats follow-ups 0.11.43.

an /undo of a throw central already has sends a void (`undone`) and never deletes the frames
its upload job still needs; a revert after a pull whose commit ended the game mid-batch still
pairs the card (the per-round flush record is cumulative).
darts thrown away with Clear are recorded (`cleared`).
a dart that missed the board is its own origin (`missed_board_by_player`).
"""
import json
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_bounce import _frames
from trainer.tests.test_record_ids import _by_id, _revert
from trainer.tests.test_removed_dart_record import _Sub, _Walk, _removed


def _cl(tmp_path, *, batch=False, mode="count_up", config=None):
    sub = _Sub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", throw_source=_Walk(),
                     batch_review=batch, submitter=sub)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": mode, "config": config or {"rounds": 5}})
    return cl, sub


def _tid(st, n, rnd=None):
    return "%s-r%04d-t%02d" % (st.session_dir.name, st.round_idx if rnd is None else rnd, n)


# ── undo of a flushed throw ──────────────────────────────────────────────────────────────

def test_an_undo_after_game_over_voids_the_throw_central_has(tmp_path):
    cl, sub = _cl(tmp_path, config={"rounds": 1})
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    assert st.finished
    t03 = Path(st.round_dir) / "throw-03"
    assert cl.post("/undo").status_code == 200
    (m,) = _removed(sub)
    assert m["reason"] == "undone" and m["was_flushed"] is True
    assert m["voided_capture_id"] == _tid(st, 3)
    assert m["dart_origin"] == "detected" and m["trigger"] == "model"
    assert m["shown_mm"] == {"x": 0.0, "y": 53.0}
    assert m["has_frames"] is False                       # the frames are the throw's own
    assert m["prev_capture_id"] is None and m["held_idx"] is None and m["committed_before"] is None
    assert "game_mode" not in m
    # the throw's folder belongs to its upload job: kept, flagged, never deleted
    assert t03.exists()
    assert json.loads((t03 / "label.json").read_text())["undone"] is True
    assert str(t03) not in st.last_flushed                 # a later revert pairs without it
    td = Path(sub.dirs[-1])
    assert td.name.startswith("removed-") and (td / "label.json").exists()
    assert not [p for p in td.iterdir() if p.name.startswith("cam")]


def test_an_undo_of_a_throw_that_never_left_the_rig_sends_nothing(tmp_path):
    cl, sub = _cl(tmp_path)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/detect")
    assert cl.post("/undo").status_code == 200
    assert _removed(sub) == []
    assert not (Path(st.round_dir) / "throw-02").exists()   # unchanged: nothing needs it


def test_an_undo_after_a_revert_voids_the_flushed_dart_and_keeps_its_folder(tmp_path):
    cl, sub = _cl(tmp_path)
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    _revert(cl)
    assert cl.post("/undo").status_code == 200
    (m,) = _removed(sub)
    assert m["reason"] == "undone" and m["voided_capture_id"] == _tid(st, 3)
    assert (Path(st.round_dir) / "throw-03").exists()
    cl.post("/detect")                                      # the rethrow takes a fresh id
    cl.post("/visit/new")
    ids = _by_id(sub)
    assert ids["t03"] == {53.0} and ids["t04"] == {54.0}, ids


def test_two_undos_after_game_over_void_two_throws(tmp_path):
    cl, sub = _cl(tmp_path, config={"rounds": 1})
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    cl.post("/undo")
    cl.post("/undo")
    assert [m["voided_capture_id"] for m in _removed(sub)] == [_tid(st, 3), _tid(st, 2)]


# ── a pull whose commit ended the game mid-batch, then ↩ Revert pull ─────────────────────

def _x01_checkout_mid_batch(tmp_path):
    """x01 170 straight out: a first visit leaves 40, then two 20s check out at dart 2 and a third
    dart lies on the card after it. The pull commits A and B (the checkout flushes them inside
    commit); C is past the game's end, so the game refuses it and it is not recorded. No review
    verb puts a dart there (➕ is refused, a no-score dart goes in before the checkout); the card
    is built directly, as the flush and the revert must still cope with a card that holds one."""
    from trainer.tests.test_batch_review import S10, S20, T20, FixedModel
    sub = _Sub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FixedModel(T20, T20, S10, S20, S20), batch_review=True, submitter=sub)
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "x01", "config": {"start": 170, "double_out": False}}
                   ).status_code == 200
    for _ in range(3):
        cl.post("/detect")
    assert cl.post("/visit/commit").json()["state"]["score"] == 40
    assert cl.post("/visit/new").status_code == 200
    sub.throws.clear()
    sub.dirs.clear()
    cl.post("/detect")
    cl.post("/detect")
    # ➕ past the checkout is refused (review_ops.place_or_refuse); the row is put there by hand.
    assert cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 60.0}}).status_code == 409
    cl.app.state.ctx.st.held.append({
        "frames": None, "proposed": None, "confirmed": {"x": 0.0, "y": 60.0}, "source": "manual-add",
        "late_add": True, "confidence": 1.0, "flight": None, "capture_source": "manual"})
    assert len(cl.app.state.ctx.st.held) == 3
    return cl, sub


def test_a_revert_after_a_mid_batch_game_over_pairs_the_whole_card(tmp_path):
    cl, sub = _x01_checkout_mid_batch(tmp_path)
    st = cl.app.state.ctx.st
    _revert(cl)
    rnd = st.round_idx
    # The dart past the checkout was refused, so the restored card is the two the game counted.
    assert [h.get("record_index") for h in st.held] == [1, 2]
    refused = [m for m in _removed(sub) if m.get("reason") == "refused"]
    assert len(refused) == 1
    assert not any(t.get("dart_index") and t.get("record") is None
                   and (t.get("confirmed_mm") or {}).get("y") == 60.0 for t in sub.throws)
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    phantoms = [m for m in _removed(sub) if m.get("reason") == "phantom"]
    (m,) = phantoms
    assert m["voided_capture_id"] == _tid(st, 1, rnd)       # its OWN throw, named


def test_a_flush_keeps_the_rounds_earlier_flush_in_flush_order(tmp_path):
    cl, sub = _x01_checkout_mid_batch(tmp_path)
    st = cl.app.state.ctx.st
    cl.app.state.pipe.do_takeout(_frames(), "test", {})
    names = [Path(td).name for td in st.last_flushed]
    # The checkout flushed the two counted darts; the refused dart past it is a removed record.
    assert names == ["throw-01", "throw-02"]
    assert not (Path(st.round_dir) / "throw-03").exists()
    refused = [m for m in _removed(sub) if m.get("reason") == "refused"]
    assert len(refused) == 1
    assert not any(t.get("dart_index") and t.get("record") is None
                   and (t.get("confirmed_mm") or {}).get("y") == 60.0 for t in sub.throws)


# ── Clear ──────────────────────────────────────────────────────────────────────────────────

def test_clear_records_every_held_dart_it_throws_away(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    rnd, sess = st.round_idx, st.session_dir.name
    cl.post("/detect")
    cl.post("/detect")
    assert cl.post("/review/clear").status_code == 200
    ms = _removed(sub)
    assert [m["reason"] for m in ms] == ["cleared", "cleared"]
    assert [m["held_idx"] for m in ms] == [0, 1]
    assert all(m["round"] == rnd and m["capture_id"].startswith("%s-r%04d-rm" % (sess, rnd)) for m in ms)
    assert ms[0]["prev_capture_id"] == "%s-r%04d-ref" % (sess, rnd)
    assert [m["proposed_mm"]["y"] for m in ms] == [51.0, 52.0]
    assert all(m["has_frames"] and m["dart_origin"] == "detected" for m in ms)
    assert st.round_idx == rnd + 1 and st.held == []
    assert cl.app.state.ctx.stats.throws(st.run_id) == []   # never a dart


def test_clearing_a_dart_a_revert_brought_back_voids_its_throw(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/detect")
    _revert(cl)
    rnd = st.round_idx
    assert cl.post("/review/clear").status_code == 200
    assert [m["voided_capture_id"] for m in _removed(sub)] == [_tid(st, 1, rnd), _tid(st, 2, rnd)]


def test_clear_with_nothing_held_records_nothing(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    assert cl.post("/review/clear").status_code == 200
    assert _removed(sub) == []


# ── the gate: `undone` / `cleared` only reach a central that buckets them ─────────────────────

class _ReasonClient:
    """A central with /v1/removed-darts; `reasons` = what its /v1/caps lists under removed_reasons."""

    def __init__(self, reasons):
        self.reasons = reasons
        self.removed, self.throws = [], []

    def takes_removed(self):
        return True

    def takes_removed_reason(self, reason):
        if reason in ("phantom", "remove", "bounce", None, ""):
            return True
        return None if self.reasons is None else reason in self.reasons

    def submit_removed(self, meta, throw_dir):
        self.removed.append(meta)
        return {"ok": True}

    def submit_throw(self, meta, throw_dir):
        self.throws.append(meta)
        return {"ok": True}


def _rm(tmp_path, s, n, reason):
    td = tmp_path / "r1" / ("removed-%d" % n)
    td.mkdir(parents=True)
    (td / "label.json").write_text("{}")
    s.submit_throw({"record": "removed_dart", "capture_id": "s-r0001-rm%d" % n, "reason": reason}, str(td))


def test_an_undone_record_waits_for_a_central_that_buckets_it(tmp_path):
    """A central from 0.11.40 has the endpoint but reads every system-made removed dart as a
    phantom: an `undone` or `cleared` record would inflate the phantoms. Kept queued, not sent."""
    import time

    from trainer.central_client import Submitter
    from trainer.outbox import Outbox
    c = _ReasonClient(reasons=[])
    s = Submitter(c, Outbox(str(tmp_path / "ob")), auto_flush=False)
    _rm(tmp_path, s, 1, "undone")
    _rm(tmp_path, s, 2, "cleared")
    _rm(tmp_path, s, 3, "phantom")
    _rm(tmp_path, s, 4, "superseded")
    _rm(tmp_path, s, 5, "refused")
    s.flush()
    assert [m["reason"] for m in c.removed] == ["phantom"]
    assert s.pending() == 4 and s.oldest_age_s() is None
    c.reasons = ["undone", "cleared", "superseded", "refused"]        # central deployed
    s.flush(now=time.time() + 4000)
    assert sorted(m["reason"] for m in c.removed) == ["cleared", "phantom", "refused", "superseded", "undone"]
    assert s.pending() == 0


def test_a_central_that_cannot_be_asked_does_not_get_the_new_reasons(tmp_path):
    from trainer.central_client import Submitter
    from trainer.outbox import Outbox
    c = _ReasonClient(reasons=None)                        # /v1/caps did not answer
    s = Submitter(c, Outbox(str(tmp_path / "ob")), auto_flush=False)
    _rm(tmp_path, s, 1, "undone")
    s.flush()
    assert c.removed == [] and s.pending() == 1


def test_the_real_client_reads_removed_reasons_from_caps(monkeypatch):
    from trainer import central_client as cc

    class _R:
        status_code = 200

        def __init__(self, body):
            self.body = body

        def raise_for_status(self):
            pass

        def json(self):
            return self.body

    body = {"records": ["removed_dart"]}                   # an 0.11.40 central
    calls = []

    def _get(url, **kw):
        calls.append(url)
        return _R(dict(body))
    import httpx
    monkeypatch.setattr(httpx, "get", _get)
    c = cc.CentralClient("http://central", "tok")
    assert c.takes_removed_reason("phantom") is True
    assert c.takes_removed_reason("undone") is False       # an 0.11.40 central
    assert c.takes_removed_reason("undone") is False       # remembered, not re-asked at once
    n = len(calls)
    body["removed_reasons"] = ["phantom", "remove", "bounce", "undone", "cleared", "superseded", "refused"]
    c._rr_caps_at = 0.0                                    # the re-ask time has come
    assert c.takes_removed_reason("cleared") is True and len(calls) == n + 1


# ── a dart that missed the board ─────────────────────────────────────────

def test_origin_of_a_missed_board_dart():
    from trainer.pipeline.origin import ORIGINS, origin_facts
    f = origin_facts("missed-board", False, False)
    assert f == {"dart_origin": "missed_board_by_player", "bounced_by_player": False,
                 "auto_bounce_overturned": False}
    assert "missed_board_by_player" in ORIGINS
    # 💥 on an empty slot is unchanged (it counts as a detection miss)
    assert origin_facts("manual-add", True, False)["dart_origin"] == "bounce_by_player"


def test_missed_the_board_counts_a_dart_as_a_plain_miss(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    r = cl.post("/review/missed", json={})
    assert r.status_code == 200, r.text
    h = st.held[-1]
    assert h["source"] == "missed-board" and h["confirmed"] is None and h["proposed"] is None
    assert not h.get("bounce") and h["no_position"] and h["late_add"] and h["frames"] is None
    assert cl.post("/visit/commit").status_code == 200
    assert st.throw_in_visit == 2                            # it IS a dart of the visit
    cl.post("/visit/new")                                    # the pull flushes the visit
    m = [t for t in sub.throws if t.get("dart_index") == 2][0]
    assert m["score"] == "MISS" and m["source"] == "missed-board"
    assert m["dart_origin"] == "missed_board_by_player"
    assert m["context"]["dart_origin"] == "missed_board_by_player"
    assert "bounce" not in m and "bounce" not in m["tags"]   # M, never BO
    assert m["late_add"] is True and "late-add" in m["tags"]
    rows = cl.app.state.ctx.stats.throws(st.run_id)
    assert [r["score"] for r in rows] == ["S20", "MISS"] and rows[1]["bounce"] == 0


def test_missed_the_board_goes_into_the_slot_it_was_thrown_in(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/detect")
    assert cl.post("/review/missed", json={"idx": 0}).status_code == 200
    assert [h["source"] for h in st.held] == ["missed-board", "model", "model"]


def test_missed_the_board_is_kept_out_of_position_training(tmp_path):
    from model.data import _skip_label
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    cl.post("/review/missed", json={})
    rd = Path(st.round_dir)
    cl.post("/visit/commit")
    lab = json.loads((rd / "throw-01" / "label.json").read_text())
    assert _skip_label(lab) == "late_add"


def test_missed_the_board_refuses_a_full_visit_and_a_board_without_batch_review(tmp_path):
    cl, _ = _cl(tmp_path, batch=True)
    for _ in range(3):
        cl.post("/detect")
    assert cl.post("/review/missed", json={}).status_code == 409
    cl2, _ = _cl(tmp_path / "b", batch=False)
    assert cl2.post("/review/missed", json={}).status_code == 409


def test_the_view_says_where_missed_the_board_is_offered(tmp_path):
    """The panel's 💥 offers "Missed the board" only where /review/missed works:
    the board says so in every view, so an older board (no key) gets the one-tap bounce."""
    cl, _ = _cl(tmp_path, batch=True)
    assert cl.get("/status").json()["review_missed"] is True
    cl.post("/detect")
    assert cl.post("/review/bounce", json={"idx": 0}).json()["review_missed"] is True
    cl2, _ = _cl(tmp_path / "b", batch=False)                 # no batch review: the route refuses
    assert cl2.get("/status").json()["review_missed"] is False


def test_the_view_does_not_offer_missed_the_board_in_the_bull_off(tmp_path):
    sub = _Sub()
    cl = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                               throw_source=_Walk(), batch_review=True, submitter=sub))
    r = cl.post("/game/new", json={"mode": "match501", "player": "ann", "config": {
        "players": ["ann", "bob"], "legs": 2, "starter_mode": "bulloff_official"}})
    assert r.json()["state"]["game"] == "bulloff"
    assert cl.get("/status").json()["review_missed"] is False
    assert cl.post("/review/missed", json={}).status_code == 409   # the flag says what the route does


@pytest.mark.parametrize("path,body", [
    ("/review/add", {"contact_mm": {"x": 0.0, "y": 70.0}}), ("/review/bounce", {}), ("/review/missed", {})])
def test_a_visit_confirmed_in_full_asks_for_the_pull_not_a_phantom(tmp_path, path, body):
    """After ✓ Confirm of all three darts the card is empty — there is
    nothing to phantom. The refusal says what the board wants next: the pull."""
    cl, _ = _cl(tmp_path, batch=True)
    for _ in range(3):
        cl.post("/detect")
    assert cl.post("/visit/commit").status_code == 200
    r = cl.post(path, json=body)
    assert r.status_code == 409
    assert r.json()["detail"] == "visit is full — pull the darts off the board, then throw"


def test_a_full_card_still_says_phantom_first(tmp_path):
    cl, _ = _cl(tmp_path, batch=True)
    for _ in range(3):
        cl.post("/detect")
    assert "phantom" in cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 70.0}}).json()["detail"]


# ── a visit lost in a restart during an online match ─────────────────────────────────────

def _hub_row(score, visit, dart, *, leg=1):
    ring = "miss" if score == "MISS" else ("double" if score.startswith("D") else "single")
    sector = None if score == "MISS" else int(score.lstrip("SDT"))
    return {"score": score, "sector": sector, "ring": ring, "x_mm": None, "y_mm": None,
            "round_idx": visit, "dart_in_visit": dart, "captured_ts": 1795000000.0 + visit * 10 + dart,
            "voided": 0, "bounce": 0, "source": "hub", "corrected": 0,
            "context": {"thrower": "ann", "leg": leg, "remote": True, "darts_left": 4 - dart}}


def _online(tmp_path, local_scores=()):
    cl, sub = _cl(tmp_path)
    pipe, stats = cl.app.state.pipe, cl.app.state.ctx.stats
    run = "online-m1"
    pipe.open_external_run(run, "match501", {}, "ann")
    for i, sc in enumerate(local_scores):
        stats.add_throw(run, 1, i % 3 + 1, 1795000000.0 + i, sc, None, "single", 0.0, 0.0, None,
                        "model", False, False, {"thrower": "ann"})
    return cl, sub, pipe, stats, run


def test_the_hub_visit_a_restart_lost_is_restored_into_local_stats(tmp_path):
    """MISS/D7/MISS on the hub, nothing in stats.db — the trainer restarted 1 s
    after dart 3, before the pull committed the held darts."""
    stream = [_hub_row("S20", 1, 1), _hub_row("S20", 1, 2), _hub_row("S20", 1, 3),
              _hub_row("MISS", 2, 1), _hub_row("D7", 2, 2), _hub_row("MISS", 2, 3)]
    cl, sub, pipe, stats, run = _online(tmp_path, ["S20", "S20", "S20"])
    n_jobs = len(sub.throws)
    assert pipe.restore_hub_darts(run, stream) == 3
    rows = stats.throws(run)
    assert [r["score"] for r in rows] == ["S20", "S20", "S20", "MISS", "D7", "MISS"]
    new = rows[3:]
    assert {r["source"] for r in new} == {"restored"}
    assert all(r["backfilled"] == 1 and r["corrected"] == 0 for r in new)
    assert all(r["proposed_x_mm"] is None for r in new)          # never a model row
    assert all(r["context"]["dart_origin"] == "restored" and r["context"]["restored"] is True
               and "remote" not in r["context"] and r["context"]["leg"] == 1 for r in new)
    assert [r["dart_in_visit"] for r in new] == [1, 2, 3]
    assert len(sub.throws) == n_jobs, "never uploaded: no frames exist"


def test_restoring_twice_writes_nothing_the_second_time(tmp_path):
    stream = [_hub_row("MISS", 1, 1), _hub_row("D7", 1, 2)]
    cl, sub, pipe, stats, run = _online(tmp_path)
    assert pipe.restore_hub_darts(run, stream) == 2
    assert pipe.restore_hub_darts(run, stream) == 0
    assert len(stats.throws(run)) == 2


def test_a_visit_the_board_already_committed_is_not_counted_twice(tmp_path):
    stream = [_hub_row("S20", 1, 1), _hub_row("T20", 1, 2)]
    cl, sub, pipe, stats, run = _online(tmp_path, ["S20", "T20"])
    assert pipe.restore_hub_darts(run, stream) == 0
    assert len(stats.throws(run)) == 2


def test_a_record_that_disagrees_with_the_hub_restores_nothing(tmp_path):
    """Local S20 where the hub has T20: which dart is missing cannot be told — fail closed."""
    stream = [_hub_row("T20", 1, 1), _hub_row("S20", 1, 2), _hub_row("S5", 1, 3)]
    cl, sub, pipe, stats, run = _online(tmp_path, ["S20"])
    assert pipe.restore_hub_darts(run, stream) == 0
    assert len(stats.throws(run)) == 1


def test_darts_missing_from_more_than_the_last_visit_restore_nothing(tmp_path):
    """Dart 3 of visit 1 is missing AND the whole of visit 2: lost earlier, not by this restart."""
    stream = [_hub_row("S20", 1, 1), _hub_row("S20", 1, 2), _hub_row("S1", 1, 3),
              _hub_row("S5", 2, 1)]
    cl, sub, pipe, stats, run = _online(tmp_path, ["S20", "S20"])
    assert pipe.restore_hub_darts(run, stream) == 0


def test_nothing_is_restored_while_darts_are_held(tmp_path):
    stream = [_hub_row("S20", 1, 1)]
    cl, sub, pipe, stats, run = _online(tmp_path)
    cl.app.state.ctx.st.held.append({"source": "model"})
    assert pipe.restore_hub_darts(run, stream) == 0


# ── the one route that mislabelled real data ──────
# t01–t03 committed → a takeout by the pull guard ("pull (content toward anchor)") → /visit/new →
# /visit/resume with n_voided=0 → the NEXT visit's three darts were committed as tiv 1–3 with no
# new capture, so central relabelled those three captures with other darts' labels.

def _one_label_per_id(sub):
    ids = {}
    for t in sub.throws:
        if t.get("dart_index"):
            ids.setdefault(t["capture_id"], set()).add(t["confirmed_mm"]["y"])
    return ids


def _play_on(cl, batch):
    for _ in range(2):
        for _ in range(3):
            cl.post("/detect")
        if batch:
            cl.post("/visit/commit")
        cl.post("/visit/new")


def _assert_old_ids_kept(sub, st, rnd):
    ids = _one_label_per_id(sub)
    assert all(len(v) == 1 for v in ids.values()), ids     # no capture id ever got a second label
    assert [ids[_tid(st, n, rnd)] for n in (1, 2, 3)] == [{51.0}, {52.0}, {53.0}], ids


def test_the_rig_b_sequence_can_no_longer_resume(tmp_path):
    """The exact route: on current code /visit/new ends the resume window (routes/game.py visit_new
    keeps only a Confirm staged before THAT pull), so /visit/resume refuses and nothing is restored
    under the old round. The darts after it keep ids of their own."""
    cl, sub = _cl(tmp_path)
    st = cl.app.state.ctx.st
    for _ in range(3):
        assert cl.post("/detect").status_code == 200       # t01..t03 committed (not batch)
    rnd = st.round_idx
    cl.app.state.pipe.do_takeout(_frames(), "pull (content toward anchor)", {})
    assert st.takeout_snapshot is not None and st.takeout_snapshot["n_flushed"] == 0
    assert cl.post("/visit/new").status_code == 200
    r = cl.post("/visit/resume")
    assert r.status_code == 409 and "nothing to resume" in r.text
    _play_on(cl, batch=False)
    _assert_old_ids_kept(sub, st, rnd)


def test_the_rig_b_sequence_after_a_confirm_can_no_longer_resume(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    cl.post("/visit/commit")                               # ✓ Confirm: t01..t03 committed
    rnd = st.round_idx
    cl.app.state.pipe.do_takeout(_frames(), "pull (content toward anchor)", {})
    assert cl.post("/visit/new").status_code == 200
    assert cl.post("/visit/resume").status_code == 409
    _play_on(cl, batch=True)
    _assert_old_ids_kept(sub, st, rnd)


@pytest.mark.parametrize("batch", [False, True])
def test_a_guard_pull_reverted_with_nothing_voided_never_reuses_its_ids(tmp_path, batch):
    """The nearest route that IS open: the guard's takeout, then ↩ Revert pull at once with
    n_voided=0 (every dart was committed before the pull). The restored round's ids are spent:
    the darts thrown next — in the restored round or after the next pull — never take t01..t03."""
    cl, sub = _cl(tmp_path, batch=batch)
    st = cl.app.state.ctx.st
    for _ in range(3):
        cl.post("/detect")
    if batch:
        cl.post("/visit/commit")
    rnd = st.round_idx
    cl.app.state.pipe.do_takeout(_frames(), "pull (content toward anchor)", {})
    r = cl.post("/visit/resume")
    assert r.status_code == 200, r.text
    assert st.round_idx == rnd and st.record_used >= {1, 2, 3}
    for _ in range(3):
        cl.post("/detect")                                 # refused or parked: the visit is full
    if batch:
        cl.post("/visit/commit")
    cl.post("/visit/new")
    _play_on(cl, batch)
    _assert_old_ids_kept(sub, st, rnd)


# ── (b): every flushed original a revert brought back is voided when it goes ──

def _unpaired_revert(cl):
    pipe = cl.app.state.pipe
    pipe.do_takeout(_frames(), "test", {})
    cl.app.state.ctx.st.last_flushed = {k: dict(v) for k, v in cl.app.state.ctx.st.last_flushed.items()}
    # an unpaired revert: the card darts carry no stamp (restore_record_ids found no match)
    import trainer.routes.game as g
    real = g._restore_record_ids
    g._restore_record_ids = lambda st, snap: False
    try:
        assert cl.post("/visit/resume").status_code == 200
    finally:
        g._restore_record_ids = real


def test_clear_after_an_unpaired_revert_voids_every_original(tmp_path):
    """Discarded after a revert, voided on the rig, live on central."""
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/detect")
    rnd = st.round_idx
    _unpaired_revert(cl)
    assert [h.get("flushed_capture_id") for h in st.held] == [None, None]
    assert cl.post("/review/clear").status_code == 200
    ms = _removed(sub)
    assert sorted(m["voided_capture_id"] for m in ms if m.get("voided_capture_id")) == [
        _tid(st, 1, rnd), _tid(st, 2, rnd)]
    # each held dart its own `cleared` record (unstamped: it names no throw); the originals on
    # central are duplicates of those darts — `superseded`, never a second `cleared`
    from collections import Counter
    assert Counter((m["reason"], bool(m.get("voided_capture_id"))) for m in ms) == {
        ("cleared", False): 2, ("superseded", True): 2}
    assert st.revert_open == {}


def test_a_new_game_after_a_revert_voids_the_cards_throws(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/detect")
    rnd = st.round_idx
    _revert(cl)
    assert cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 5}}).status_code == 200
    voided = sorted(m["voided_capture_id"] for m in _removed(sub))
    assert voided == ["%s-r%04d-t%02d" % (st.session_dir.name, rnd, n) for n in (1, 2)]


def test_an_unpaired_revert_recommitted_under_fresh_ids_voids_the_duplicates_at_the_pull(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    cl.post("/detect")
    cl.post("/detect")
    rnd = st.round_idx
    _unpaired_revert(cl)
    cl.post("/visit/commit")
    cl.post("/visit/new")
    ms = _removed(sub)
    assert {m["reason"] for m in ms} == {"superseded"}
    assert sorted(m["voided_capture_id"] for m in ms) == [_tid(st, 1, rnd), _tid(st, 2, rnd)]


def test_a_paired_revert_recommitted_voids_nothing(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    cl.post("/detect")
    cl.post("/detect")
    _revert(cl)
    cl.post("/visit/commit")
    cl.post("/visit/new")
    assert _removed(sub) == []
    ids = _by_id(sub)
    assert set(ids) == {"t01", "t02"} and all(len(v) == 1 for v in ids.values()), ids


def test_a_phantom_after_a_revert_is_not_voided_twice(tmp_path):
    cl, sub = _cl(tmp_path, batch=True)
    cl.post("/detect")
    cl.post("/detect")
    _revert(cl)
    cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    cl.post("/review/clear")
    voided = [m["voided_capture_id"] for m in _removed(sub)]
    assert len(voided) == 2 and len(set(voided)) == 2


def test_missed_the_board_is_refused_in_the_bull_off(tmp_path):
    """A bull-off dart that misses is thrown again (bounce_rethrows, BullOff and OnlineBull): it is
    never a counted MISS that takes the slot."""
    cl, _ = _cl(tmp_path, batch=True)
    st = cl.app.state.ctx.st
    st.game.bounce_rethrows = True
    r = cl.post("/review/missed", json={})
    assert r.status_code == 409 and "bull" in r.json()["detail"]
    assert st.held == []
