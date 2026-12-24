"""Resume visit: undo an EXECUTED takeout.

`_do_takeout` snapshots the whole visit/game world as its FIRST action — before `_commit_held()`
forces any held (batch-review) darts into real committed rows — so `/visit/resume` can restore
the pre-takeout world AND void whatever `_commit_held()` just flushed (undo convention: never
delete a capture row, only mark it voided). One-shot: the snapshot dies on use and on the very
next committed dart.
"""
import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_poll_gate import (
    _Sub, _Model, _Monitor, _board,
    _frames_far_from_anchor, _frames_matching, _inject_settled_event,
    _start_game_and_commit_three_darts,
)


@pytest.fixture
def client(tmp_path):
    # batch_review=True: test_held_darts_commit_exactly_once needs a real held (uncommitted)
    # batch to force-commit; /throw still commits directly regardless of the flag, so the
    # "N committed darts" helpers below don't depend on it either way.
    mon = _Monitor()
    app = create_app(str(tmp_path), capture_fn=lambda: _board(0), ts_fn=lambda: "1",
                     submitter=_Sub(), throw_source=_Model(), monitor=mon,
                     batch_review=True)
    tc = TestClient(app)
    tc.mon = mon                 # reach-through for _inject_settled_event
    return tc


@pytest.fixture
def app_state(client):
    """The live SessionState (`st`) — reach-through via app.state.test_hooks."""
    return client.app.state.test_hooks["st"]


@pytest.fixture
def stats_rows(tmp_path):
    """Reads the test app's stats.db throws table via a SECOND WAL connection (same pattern as
    test_stats_collection.py's `_app()` helper)."""
    store = StatsStore(str(tmp_path))

    def _rows():
        rows = []
        for g in store.games():
            rows.extend(store.throws(g["run_id"]))
        return rows
    return _rows


def _frames_matching_anchor(client):
    """Frames that read as a confirmed-empty pull vs THIS client's live anchor."""
    return _frames_matching(client.app.state.test_hooks["st"].empty_anchor)


def _start_game_and_commit_two_darts(client):
    """Mid-visit, 2 committed, 0 held. /throw commits directly regardless of batch_review."""
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    for _ in range(2):
        r = client.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}})
        assert r.status_code == 200


def _start_game_and_hold_two_darts(client):
    """Batch review: 2 detected darts sit in `held`, nothing committed yet."""
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    for _ in range(2):
        r = client.post("/detect")
        assert r.status_code == 200 and r.json()["committed"] is False


def _commit_one_dart(client):
    """A genuine new commit (detect -> hold -> visit/commit), so it exercises _commit's own
    takeout_snapshot clear rather than just mutating the review buffer."""
    r = client.post("/detect")
    assert r.status_code == 200
    r = client.post("/visit/commit")
    assert r.status_code == 200


def test_resume_restores_every_snapshotted_piece(client, app_state):
    _start_game_and_commit_two_darts(client)                   # mid-visit, 2 committed
    world = dict(game_score=app_state.game.state(), history_len=len(app_state.history),
                 ref=app_state.ref_frames, anchor=app_state.empty_anchor,
                 held=list(app_state.held), round_dir=app_state.round_dir,
                 round_idx=app_state.round_idx, tiv=app_state.throw_in_visit,
                 visit_buf_len=len(app_state.visit_buf),
                 throws_in_session=app_state.throws_in_session)
    _inject_settled_event(client, frames=_frames_matching(app_state.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True   # executed takeout
    r = client.post("/visit/resume")
    assert r.status_code == 200
    assert app_state.game.state() == world["game_score"]
    assert len(app_state.history) == world["history_len"]      # undo works again
    assert app_state.ref_frames is world["ref"]
    assert app_state.empty_anchor is world["anchor"]           # pre-takeout emptiness judge
    assert app_state.held == world["held"]                     # review window survives
    assert app_state.round_dir == world["round_dir"]
    assert app_state.round_idx == world["round_idx"]
    assert app_state.throw_in_visit == world["tiv"]
    assert len(app_state.visit_buf) == world["visit_buf_len"]
    assert app_state.throws_in_session == world["throws_in_session"]   # no inflated session count


def test_resume_is_one_shot_and_idempotent(client):
    _start_game_and_commit_two_darts(client)
    _inject_settled_event(client, frames=_frames_matching_anchor(client))
    client.get("/poll")
    assert client.post("/visit/resume").status_code == 200
    assert client.post("/visit/resume").status_code == 409     # second call: nothing to resume


def test_no_snapshot_after_suppressed_takeout(client):
    _start_game_and_commit_three_darts(client)
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    client.get("/poll")                                        # disputed, not executed
    assert client.post("/visit/resume").status_code == 409


def test_snapshot_cleared_by_next_commit(client, app_state):
    _start_game_and_commit_two_darts(client)
    _inject_settled_event(client, frames=_frames_matching(app_state.empty_anchor))
    client.get("/poll")
    _commit_one_dart(client)                                   # new visit's dart 1
    assert app_state.takeout_snapshot is None
    assert client.post("/visit/resume").status_code == 409


def test_held_darts_commit_exactly_once(client, stats_rows):
    """Snapshot is taken BEFORE _commit_held: takeout committed the held batch; resume restores
    held and VOIDS the takeout-committed rows (undo convention) — replay must not double-count."""
    _start_game_and_hold_two_darts(client)                     # batch review: 2 held, 0 committed
    _inject_settled_event(client, frames=_frames_matching_anchor(client))
    client.get("/poll")                                        # executed: held force-committed
    client.post("/visit/resume")
    committed = [r for r in stats_rows() if not r["voided"]]
    assert len(committed) == 0                                 # takeout-commits voided; held restored


def test_game_new_clears_stale_takeout_snapshot(client, app_state):
    """A resumable snapshot from an abandoned game must not survive into a fresh one
    (/game/new left takeout_snapshot set, so /visit/resume on the NEW
    game would restore the OLD game's abandoned state into it)."""
    _start_game_and_commit_two_darts(client)
    _inject_settled_event(client, frames=_frames_matching(app_state.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True   # executed takeout -> snapshot set
    assert app_state.takeout_snapshot is not None
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    assert app_state.takeout_snapshot is None
    assert client.post("/visit/resume").status_code == 409


def test_resume_bumps_rev(client, app_state):
    """A second browser that saw the takeout's rev bump (via _begin_visit's _touch()) must also
    see resume's — otherwise it never learns the world changed back (visit_resume
    restored state but never called _touch(), unlike every sibling state-changer: game_new,
    _begin_visit, _hold, _commit_held)."""
    _start_game_and_commit_two_darts(client)
    _inject_settled_event(client, frames=_frames_matching(app_state.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True   # executed takeout -> rev already bumped
    rev_after_takeout = client.get("/status").json()["rev"]
    r = client.post("/visit/resume")
    assert r.status_code == 200
    assert r.json()["rev"] > rev_after_takeout                 # a second client must see this resume too


def test_hold_after_takeout_clears_stale_snapshot(client, app_state):
    """After an executed takeout the board is empty again — the NEXT settle is dart 1 of a fresh
    visit, and batch review (this fixture's default) means it goes through _hold, not _commit
    (_hold, unlike _commit, never cleared takeout_snapshot — so the stale
    snapshot and its 'resume' button outlived the newly-held dart, and a late resume silently
    discarded it via `st.held = snap['held']`)."""
    _start_game_and_commit_two_darts(client)
    _inject_settled_event(client, frames=_frames_matching(app_state.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True   # executed takeout -> snapshot set
    assert app_state.takeout_snapshot is not None
    _inject_settled_event(client, frames=_board(1))            # dart 1 of the NEW visit
    r = client.get("/poll").json()
    assert r.get("event") is True
    assert len(app_state.held) == 1                            # went through _hold, not _commit
    assert app_state.takeout_snapshot is None                  # a new dart supersedes any pending resume
    assert client.post("/visit/resume").status_code == 409


def test_visit_new_clears_takeout_snapshot(client, app_state):
    """A manual Pull after an executed takeout means the takeout was right — the resume window
    must die with it. This scenario has NO held darts at Pull time,
    so _commit_held() never runs and never clears it via _commit's own rule — visit_new must
    clear it itself."""
    _start_game_and_commit_two_darts(client)
    _inject_settled_event(client, frames=_frames_matching(app_state.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True   # executed takeout -> snapshot set
    assert app_state.takeout_snapshot is not None
    client.post("/visit/new")
    assert app_state.takeout_snapshot is None
    assert client.post("/visit/resume").status_code == 409
