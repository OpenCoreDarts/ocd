"""`/visit/resume` must leave a takeout baseline that still describes the BOARD.

The incident, from the rig's decision log: a visit was committed by an auto-takeout (a real pull),
the player tapped "↩ Revert pull" to fix one dart's position, corrected it and re-confirmed the
visit. From that moment the gate could no longer read the board — it logged
`takeout_suppressed DISPUTED inc=3328 empty_change=2217 content_before=2298 content_after=3231`,
i.e. content INCREASED across an event on a board that had already been pulled, and the dispute
then hung for two minutes and ate the darts thrown into it.

Why: an executed takeout does TWO things — it commits the visit's darts AND it re-points the
visit baseline to the (now empty) board (`_do_takeout` -> `_begin_visit`, routes/detect.py).
`/visit/resume` undoes both. The `/visit/commit` that re-affirms the visit then re-does only the
darts half, so the session is left claiming a FULL visit (`throw_in_visit=3`) whose
`content_before` is measured off the previous visit's dart-laden frames — while the physical board
is empty. `gate.classify` in that state can only ever return TAKEOUT or DISPUTED, never THROW:
the next dart is swallowed as a phantom "pull (content toward anchor)", and a settle whose content
does not fall by the pull ratio lands on exactly the incident's DISPUTED line.

Reuses the real-gate fixtures from test_poll_gate.py (real /poll, real `gate.classify()`, scripted
single-slot monitor) with `batch_review=True` — the field rig's default, and what makes the
takeout force-commit a held batch the way the incident's log shows ("3 commits").
"""
import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer.gate import DISPUTED, TAKEOUT, THROW
from trainer.server import create_app
from trainer import params
from trainer.params import _EMPTY_THRESH
from trainer.tests.test_poll_gate import (
    _Sub, _Model, _Monitor, _board, _frames_far_from_anchor, _frames_matching,
    _inject_settled_event, _start_game_and_commit_three_darts,
)

# test_poll_gate's `_board(n)` fills the spots left-to-right, so `_board(3)` twice is the SAME three
# holes. A visit's darts land where they land: these scenarios need the NEXT visit standing in
# DIFFERENT spots from the one before it, or `inc` (vs the stale baseline) is 0 and the gate never
# even runs. Same light-board/dark-dart recipe, spots chosen instead of counted.
_SPOTS = [(200, 300), (500, 300), (800, 300), (1100, 300)]


def _board_spots(*idx):
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    for c in (0, 1, 2):
        for i in idx:
            x, y = _SPOTS[i]
            cv2.rectangle(f[c], (x, y), (x + 40, y + 120), (20, 20, 20), -1)
    return f


class _PhysicalBoard:
    """What the board ACTUALLY looks like right now — `capture_fn` reads this.

    The settled frames a test injects say what the MONITOR saw; this says what a fresh capture
    finds. They are different questions, and the whole bug is the two disagreeing: after a real
    pull the board is empty while the restored session state still describes it as full."""

    def __init__(self):
        self.frames = _board(0)

    def __call__(self):
        return {c: f.copy() for c, f in self.frames.items()}


@pytest.fixture(autouse=True)
def _instant_pulls(monkeypatch):
    """These scenes pull a few milliseconds after the dart's hold, on the real clock. The too-early
    pull guard (decide._takeout_too_soon) would read every one of them as an
    obstruction leaving; it has its own tests (test_occlusion.py), so it is off here."""
    monkeypatch.setattr(params, "_TAKEOUT_MIN_AFTER_HOLD_S", 0.0)


@pytest.fixture
def board():
    return _PhysicalBoard()


@pytest.fixture
def client(tmp_path, board):
    mon = _Monitor()
    app = create_app(str(tmp_path), capture_fn=board, ts_fn=lambda: "1",
                     submitter=_Sub(), throw_source=_Model(), monitor=mon,
                     batch_review=True)
    tc = TestClient(app)
    tc.mon = mon                 # reach-through for _inject_settled_event
    return tc


@pytest.fixture
def app_state(client):
    return client.app.state.test_hooks["st"]


def _elog_rows(tmp_path):
    paths = list(tmp_path.glob("events-*.jsonl"))
    if not paths:
        return []
    return [json.loads(l) for l in paths[0].read_text().splitlines() if l.strip()]


@pytest.fixture
def elog_events(tmp_path):
    """Live view over the decision log — re-read on each iteration, so events logged AFTER this
    fixture resolves are still visible (test_poll_gate.py / test_anchor_acl.py idiom)."""

    class _Live:
        def __iter__(self):
            return iter(_elog_rows(tmp_path))
    return _Live()


@pytest.fixture
def gate_events(tmp_path):
    """Same view, filtered to the events that carry the gate's numbers."""

    class _Live:
        def __iter__(self):
            return iter(e for e in _elog_rows(tmp_path) if "verdict" in e)

        def last(self):
            rows = list(self)
            assert rows, "no gate verdict has been logged yet"
            return rows[-1]
    return _Live()


def _throw_next_visit(client):
    """Throw the next visit's three darts (spots 1-3), one settle each, and report each response."""
    out = []
    for standing in ((1,), (1, 2), (1, 2, 3)):
        _inject_settled_event(client, _board_spots(*standing))
        out.append(client.get("/poll").json())
    return out


def _field_sequence(client, app_state, board):
    """The field sequence, verbatim: the player pulls (auto-takeout force-commits the
    held batch), taps Revert pull, fixes one dart, re-confirms the visit.

    Returns the anchor object the resume left in place — the thing the commit has to replace."""
    _start_game_and_commit_three_darts(client)        # batch review: 3 darts HELD, nothing committed
    board.frames = _board(0)                          # ...and now they are physically pulled
    _inject_settled_event(client, _frames_matching(app_state.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True, "setup: the pull must execute a takeout"
    assert client.post("/visit/resume").status_code == 200
    r = client.post("/review/correct",
                    json={"idx": 0, "contact_mm": {"x": 0.0, "y": 105.0}})     # T20
    assert r.status_code == 200
    # The takeout's verdict flash has long gone — the player took seconds to revert,
    # correct, and confirm. Leaving the stamp live would make confirm-refresh refuse
    # the empty photograph. Tests run in milliseconds; the field does not.
    app_state.verdict_flash_at = 0.0
    anchor_before_commit = app_state.empty_anchor     # the PRE-takeout anchor resume restored
    assert anchor_before_commit is not None, "fixture bug: /game/new must have written an anchor"
    assert client.post("/visit/commit").status_code == 200
    return anchor_before_commit


def test_commit_after_resume_finishes_the_takeout_it_re_affirmed(client, app_state, board,
                                                                 elog_events):
    """The fix itself: confirming a resumed visit on a board that is provably empty re-does the
    board half the resume rolled back — new round, baseline re-pointed at the empty board, and the
    confirmed-empty anchor refresh the takeout would have written."""
    anchor_before_commit = _field_sequence(client, app_state, board)

    assert app_state.round_idx == 2, "the resumed visit must end where the takeout would have"
    assert app_state.throw_in_visit == 0 and app_state.visit_frames == []
    # The anchor the RESUME left in place (the pre-takeout one) must have been replaced — not
    # merely "is not None", which every run satisfies from /game/new onward.
    assert app_state.empty_anchor is not anchor_before_commit
    # ...and it must be THIS commit that replaced it: an anchor_write after the visit_commit,
    # attributed to the confirmed-empty refresh (test_anchor_acl.py's who= idiom).
    rows = list(elog_events)
    after_commit = rows[max(i for i, e in enumerate(rows) if e["type"] == "visit_commit") + 1:]
    assert [(e["type"], e.get("who")) for e in after_commit if e["type"] == "anchor_write"] \
        == [("anchor_write", "confirmed_refresh")]


def test_commit_after_resume_skips_anchor_write_while_the_strip_is_lit(
        client, app_state, board, elog_events):
    """/visit/commit's confirmed_refresh must pass captured_at so the flash guard
    can refuse a photograph taken under the verdict LEDs. Without it the guard is inert."""
    import time
    _start_game_and_commit_three_darts(client)
    board.frames = _board(0)
    _inject_settled_event(client, _frames_matching(app_state.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True
    assert client.post("/visit/resume").status_code == 200
    assert client.post("/review/correct",
                       json={"idx": 0, "contact_mm": {"x": 0.0, "y": 105.0}}).status_code == 200
    before = app_state.empty_anchor
    app_state.verdict_flash_at = time.time()
    assert client.post("/visit/commit").status_code == 200
    assert app_state.empty_anchor is before
    assert any(e.get("type") == "anchor_write_skipped" and e.get("who") == "confirmed_refresh"
               for e in elog_events)


def test_next_dart_after_resume_commit_is_not_swallowed_as_a_pull(client, app_state, board,
                                                                  gate_events):
    """The reproduction. With the visit left standing on an empty board, the FIRST dart of the
    next visit reads as content moving toward the anchor (2664 -> 888) and is executed as a
    takeout: no commit, no hold, the dart is simply gone."""
    _field_sequence(client, app_state, board)

    _inject_settled_event(client, _board_spots(1))    # dart 1 of the NEXT visit lands
    r = client.get("/poll").json()

    assert r.get("takeout") is None, \
        "a landing dart was executed as a takeout — the visit baseline still describes the old visit"
    assert gate_events.last()["verdict"] == THROW
    assert len(app_state.held) == 1, "the dart must reach review, not vanish"


def test_settled_board_after_resume_commit_is_not_disputed(client, app_state, board, gate_events):
    """The incident's own verdict line. Three darts standing on a board that has already been
    pulled must read as content ADDED (content_after > content_before) and be classified — never
    as a visit-full DISPUTED against a `content_before` inherited from the previous visit
    (the field's contradictory `content_before=2298 content_after=3231`)."""
    _field_sequence(client, app_state, board)

    _inject_settled_event(client, _board_spots(1, 2, 3))   # the next visit's darts, standing
    client.get("/poll")

    ev = gate_events.last()
    assert ev["verdict"] != DISPUTED, "a visit that was already pulled still counts as full"
    assert ev["content_before"] < ev["content_after"], \
        "content must RISE when darts are added; a baseline that says otherwise is not the board"


def test_far_from_anchor_settle_after_resume_commit_is_not_disputed(client, app_state, board,
                                                                    gate_events):
    """The incident's literal signature, on test_poll_gate's own ghost fixture: frames that are
    neither cleared nor a ratio-pull vs the anchor. Against a visit left standing they trip gate
    rule 4 (visit_full + inc) and log `takeout_suppressed` with content RISING across the event —
    the field's `content_before=2298 content_after=3231`. Once the resumed visit has been properly
    ended, `visit_full` is False and the same frames are simply classified."""
    _field_sequence(client, app_state, board)

    _inject_settled_event(client, _frames_far_from_anchor())
    r = client.get("/poll").json()

    assert r.get("disputed") is not True and app_state.disputed is False
    ev = gate_events.last()
    assert ev["verdict"] != DISPUTED
    assert not [e for e in gate_events if e["type"] == "takeout_suppressed"]


def test_resume_clears_a_takeout_still_deferred_behind_a_dirty_edit(client, app_state, board):
    """A resume supersedes a takeout stashed by save_first. Without this the NEXT /poll takes the
    pending_takeout branch BEFORE poll_event() and force-commits the visit the resume just
    restored, against frames captured before the revert — silently undoing it.

    Reachable as: takeout executes (snapshot set) -> auto-bounce
    appends a held dart WITHOUT clearing that snapshot -> darts_down is 1 again, so an empty
    settle is a takeout verdict -> it arrives dirty=1 and is stashed.

    A TWO-dart visit: the bounce is the restored card's 3rd dart. After a full visit the resume is
    refused instead (the bounce would be a 4th the pull drops)."""
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    for b in (_board(1), _board(2)):
        client.mon._ev = b
        assert client.get("/poll").json().get("event") is True
    board.frames = _board(0)
    _inject_settled_event(client, _frames_matching(app_state.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True          # snapshot set, held emptied

    client.mon.last_peak = 300                                        # impact >= _BOUNCE_PEAK_AUTO, no board change
    # v11 lockout: a bounce 0s after the takeout is suppressed as pull-tail — model a REAL
    # post-takeout bounce (>2.5s; field p5 of real first darts is 3.5s).
    import time as _t
    app_state.last_takeout_ts = _t.time() - 3.0
    _inject_settled_event(client, _frames_matching(app_state.empty_anchor))
    assert client.get("/poll").json().get("auto_bounce") is True      # a held dart, snapshot intact
    assert app_state.takeout_snapshot is not None

    _inject_settled_event(client, _frames_matching(app_state.empty_anchor))
    assert client.get("/poll?dirty=1").json().get("save_first") is True
    assert app_state.pending_takeout is not None                      # armed

    assert client.post("/visit/resume").status_code == 200
    assert app_state.pending_takeout is None and app_state.save_first_defers == 0
    held_after_resume, round_after_resume = list(app_state.held), app_state.round_idx

    r = client.get("/poll").json()                                    # no new settle event
    assert r.get("takeout") is None, "a stale deferred takeout re-executed over the resume"
    assert app_state.held == held_after_resume
    assert app_state.round_idx == round_after_resume


def test_genuine_pull_after_resume_commit_is_a_clean_takeout(client, app_state, board,
                                                             gate_events):
    """The bar: play the next visit normally after a resume, then pull — a clean TAKEOUT with
    coherent numbers (cleared against the anchor, content falling toward it)."""
    _field_sequence(client, app_state, board)
    for r in _throw_next_visit(client):
        assert r.get("takeout") is None and r.get("event") is True, \
            "the next visit's darts must score, not re-trigger the takeout path"

    board.frames = _board(0)                          # the player pulls, for real
    _inject_settled_event(client, _frames_matching(app_state.empty_anchor))
    r = client.get("/poll").json()

    assert r.get("takeout") is True
    ev = gate_events.last()
    assert ev["verdict"] == TAKEOUT and ev["reason"] == "takeout"
    assert ev["content_after"] < ev["content_before"]
    assert ev["empty_change"] < _EMPTY_THRESH


def test_resume_of_a_false_takeout_leaves_the_dart_laden_visit_alone(client, app_state, board):
    """The other half (the case resume was built for): the takeout was WRONG and the
    darts are still standing. The re-commit must NOT end the visit — the board says so — and the
    pre-takeout anchor stays the emptiness judge."""
    _start_game_and_commit_three_darts(client)
    board.frames = _board(1)                          # partial pull: one dart still in the board
    old_anchor = app_state.empty_anchor
    _inject_settled_event(client, _board(1))          # ratio-pull takeout (emptiness never proven)
    # Not confirmed-empty -> the pull-confirmation wait holds it one beat
    # (test_takeout_confirm.py); the re-read agrees a dart stands, so resolve at the ceiling.
    assert client.get("/poll").json().get("confirming") is True
    app_state.takeout_confirm["t"] -= 60.0
    assert client.get("/poll").json().get("takeout") is True
    assert client.post("/visit/resume").status_code == 200
    round_before = app_state.round_idx

    assert client.post("/visit/commit").status_code == 200

    assert app_state.round_idx == round_before, "the visit must not end while darts stand"
    assert app_state.throw_in_visit == 3
    assert app_state.empty_anchor is old_anchor       # never refreshed off a dart-laden board


def test_save_first_defer_survives_a_resumed_visit(client, app_state, board):
    """Takeout-commit gate 1 is untouched by any of this: a takeout that arrives while a crosshair
    edit is still dirty is still deferred a beat, then executes on the next clean poll."""
    _field_sequence(client, app_state, board)
    _throw_next_visit(client)

    board.frames = _board(0)
    _inject_settled_event(client, _frames_matching(app_state.empty_anchor))
    r1 = client.get("/poll?dirty=1").json()
    assert r1.get("takeout") is None and r1.get("save_first") is True
    assert app_state.pending_takeout is not None

    r2 = client.get("/poll").json()
    assert r2.get("takeout") is True
    assert app_state.pending_takeout is None
