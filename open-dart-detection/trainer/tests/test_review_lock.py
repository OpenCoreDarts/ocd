"""The batch-review verbs change the card under st.scoring_lock.

The detection path (decide_once: hold a dart, or the pull's commit_held) runs under the scoring
lock; the review verbs did not. Each test pauses a verb at a seam it already calls, runs the
detection path in another thread, and checks the card the player ends up with. Every thread is
joined with a timeout and checked: a deadlock fails the test instead of hanging it.
"""
import threading
import time

from trainer.tests.test_batch_review import _cl, _frames
from trainer.tests.test_resume_visit import app_state, client  # noqa: F401 — fixtures

S20 = {"x": 0.0, "y": 50.0}
T20 = {"x": 0.0, "y": 103.0}


def _pause_once(obj, name, after=False):
    """Replace obj.name with a wrapper whose FIRST call blocks until `go` is set (before the real
    call, or right after it with `after`)."""
    real = getattr(obj, name)
    entered, go, state = threading.Event(), threading.Event(), {"armed": True}

    def wrapper(*a, **k):
        if not state["armed"]:
            return real(*a, **k)
        state["armed"] = False
        out = real(*a, **k) if after else None
        entered.set()
        assert go.wait(5), "test never released the pause"
        return out if after else real(*a, **k)
    setattr(obj, name, wrapper)
    return entered, go


def _run(fn):
    out = {}

    def body():
        try:
            out["r"] = fn()
        except Exception as e:  # noqa: BLE001 — the test reads it
            out["e"] = e
    t = threading.Thread(target=body, daemon=True)
    t.start()
    return t, out


def _join(*threads):
    for t in threads:
        t.join(5)
        assert not t.is_alive(), "deadlock: a thread never finished"


def _detection_holds(st, pipe):
    """What decide_once does when a dart lands: pipe.hold under the scoring lock."""
    with st.scoring_lock:
        return pipe.hold(_frames(), dict(S20), "model")


def _pull(st, pipe):
    """What the automatic pull does: commit_held under the scoring lock."""
    with st.scoring_lock:
        return pipe.commit_held()


def _setup(tmp_path, n):
    cl = _cl(tmp_path, True)
    for _ in range(n):
        cl.post("/detect")
    hooks = cl.app.state.test_hooks
    st, pipe = hooks["st"], hooks["pipe"]
    assert len(st.held) == n
    return cl, st, pipe


def _score(cl):
    v = cl.get("/status").json()
    return (v.get("preview_state") or v["state"])["score"]


import pytest


@pytest.mark.parametrize("route,body", [("/review/add", {"contact_mm": S20}),
                                        ("/review/missed", {})])
def test_add_and_a_detected_dart_never_make_a_fourth_dart(tmp_path, route, body):
    """/review/add checked the card had room, then inserted. A dart the cameras held in between
    made a 4-dart card, and the pull silently dropped the last one (commit_held trims to 3)."""
    cl, st, pipe = _setup(tmp_path, 2)
    entered, go = _pause_once(pipe.ctx, "touch")          # between the cap check and the insert
    ta, ra = _run(lambda: cl.post(route, json=body))
    assert entered.wait(5)
    th, rh = _run(lambda: _detection_holds(st, pipe))
    time.sleep(0.2)
    go.set()
    _join(ta, th)
    assert "e" not in ra and "e" not in rh, (ra, rh)
    assert len(st.held) == 3, [h["source"] for h in st.held]


@pytest.mark.parametrize("route,body", [("/review/add", {"contact_mm": S20}),
                                        ("/review/missed", {}),
                                        ("/review/bounce", {})])
def test_a_second_screen_never_keeps_a_card_that_rev_already_moved_past(tmp_path, route, body):
    """/review/add bumped `rev` before it put the dart on the card. A tablet that read /status in
    that gap saw the new rev with the old card, and no later rev sent it back: it kept showing one
    dart too few until the next dart."""
    cl, st, pipe = _setup(tmp_path, 1)
    entered, go = _pause_once(pipe.ctx, "touch", after=True)     # rev bumped, card not yet
    ta, ra = _run(lambda: cl.post(route, json=body))
    assert entered.wait(5)
    ts, rs = _run(lambda: cl.get("/status").json())
    time.sleep(0.2)
    go.set()
    _join(ta, ts)
    mid = rs["r"]
    end = cl.get("/status").json()
    assert len(end["held"]) == 2
    if mid["rev"] == end["rev"]:
        assert len(mid["held"]) == len(end["held"]), "same rev, different card"


def test_remove_during_a_pull_never_scores_the_phantom(tmp_path):
    """👻 on dart 1 while the pull commits: remove popped from the list the pull had just emptied
    (IndexError, a 500) and the phantom was scored with the rest of the visit."""
    cl, st, pipe = _setup(tmp_path, 3)
    entered, go = _pause_once(pipe, "preview")            # remove's _closing_before preview
    tr, rr = _run(lambda: cl.post("/review/remove", json={"idx": 0, "reason": "phantom"}))
    assert entered.wait(5)
    tp, rp = _run(lambda: _pull(st, pipe))
    time.sleep(0.2)
    go.set()
    _join(tr, tp)
    assert "e" not in rr, rr["e"]
    assert rr["r"].status_code == 200, rr["r"].text
    assert st.throw_in_visit == 2 and _score(cl) == 40


def test_correct_during_a_pull_is_never_lost(tmp_path):
    """A tap on dart 1 while the pull commits: correct read the card the pull had just emptied
    (IndexError, a 500) and the visit was scored at the model's position."""
    cl, st, pipe = _setup(tmp_path, 3)
    entered, go = _pause_once(pipe, "preview")            # correct's _closing_before preview
    tc, rc = _run(lambda: cl.post("/review/correct", json={"idx": 0, "contact_mm": T20}))
    assert entered.wait(5)
    tp, rp = _run(lambda: _pull(st, pipe))
    time.sleep(0.2)
    go.set()
    _join(tc, tp)
    assert "e" not in rc, rc["e"]
    assert rc["r"].status_code == 200, rc["r"].text
    assert st.throw_in_visit == 3 and _score(cl) == 100



def test_a_dart_held_during_revert_pull_is_never_lost(client, app_state):
    """↩ Revert pull read the darts that landed after the pull, then restored the card from the
    snapshot. A dart the cameras held in between was in neither: it vanished from the card."""
    import trainer.routes.game as game_routes
    from trainer.tests.test_resume_visit import (
        _frames_matching, _inject_settled_event, _start_game_and_hold_two_darts)
    st, pipe = app_state, client.app.state.test_hooks["pipe"]
    _start_game_and_hold_two_darts(client)
    _inject_settled_event(client, frames=_frames_matching(st.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True      # an executed pull
    assert st.takeout_snapshot is not None and not st.held
    real = game_routes._restore_record_ids
    entered, go = _pause_once(game_routes, "_restore_record_ids")
    try:
        tr, rr = _run(lambda: client.post("/visit/resume"))
        assert entered.wait(5)
        th, rh = _run(lambda: _detection_holds(st, pipe))
        time.sleep(0.2)
        go.set()
        _join(tr, th)
    finally:
        game_routes._restore_record_ids = real
    assert "e" not in rr and "e" not in rh, (rr, rh)
    # the revert won (2 restored darts, the third held on top of them) or the dart did (the
    # pull stands, the revert is refused): never a card that lost the dart
    if rr["r"].status_code == 200:
        assert len(st.held) == 3, [h["source"] for h in st.held]
    else:
        assert len(st.held) == 1, [h["source"] for h in st.held]


def test_detect_now_and_a_detected_dart_never_make_a_fourth_dart(tmp_path):
    """"Detect now" (POST /detect) held its dart outside the scoring lock: hold() checks the card
    has room, previews it, then appends; the motion path's hold in between made a 4-dart card."""
    cl, st, pipe = _setup(tmp_path, 2)
    entered, go = _pause_once(pipe, "preview")            # hold()'s pv0, after its room check
    td, rd = _run(lambda: cl.post("/detect"))
    assert entered.wait(5)
    th, rh = _run(lambda: _detection_holds(st, pipe))
    time.sleep(0.2)
    go.set()
    _join(td, th)
    assert "e" not in rd and "e" not in rh, (rd, rh)
    assert len(st.held) == 3, [h["source"] for h in st.held]


def test_bounce_on_a_dart_during_a_pull_never_lands_on_the_next_card(tmp_path):
    """💥 on dart 1 while the pull commits: the card bounce had checked was gone, so it fell into
    the append branch and put a bounce-out on the NEXT visit's card."""
    cl, st, pipe = _setup(tmp_path, 3)
    entered, go = _pause_once(pipe, "preview")            # bounce's _closing_before preview
    tb, rb = _run(lambda: cl.post("/review/bounce", json={"idx": 0}))
    assert entered.wait(5)
    tp, rp = _run(lambda: _pull(st, pipe))
    time.sleep(0.2)
    go.set()
    _join(tb, tp)
    assert "e" not in rb, rb["e"]
    assert rb["r"].status_code == 200, rb["r"].text
    assert not st.held, [h["source"] for h in st.held]
    assert st.throw_in_visit == 3 and _score(cl) == 40


def test_revert_pull_of_a_full_card_rechecks_the_darts_that_landed_meanwhile(client, app_state):
    """The card-full check ran before the (online: waited-for) hub step. A dart held after it put
    a 4th dart on the restored 3-dart card, which the next pull drops: the check is taken again
    under the lock, and the pull stands."""
    import trainer.routes.game as game_routes
    from trainer.tests.test_resume_visit import _frames_matching, _inject_settled_event
    st, pipe = app_state, client.app.state.test_hooks["pipe"]
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    for _ in range(3):
        assert client.post("/detect").json()["committed"] is False
    _inject_settled_event(client, frames=_frames_matching(st.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True
    assert st.takeout_snapshot is not None and not st.held
    real = game_routes.live_match_port
    entered, go = _pause_once(game_routes, "live_match_port")    # after the first card-full check
    try:
        tr, rr = _run(lambda: client.post("/visit/resume"))
        assert entered.wait(5)
        th, rh = _run(lambda: _detection_holds(st, pipe))
        time.sleep(0.2)
        go.set()
        _join(tr, th)
    finally:
        game_routes.live_match_port = real
    assert "e" not in rr and "e" not in rh, (rr, rh)
    assert rr["r"].status_code == 409, rr["r"].text
    assert len(st.held) == 1 and st.throw_in_visit == 0
