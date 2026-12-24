"""A board with no central never frees its stored frames.

Every throw, round reference and removed-dart folder goes to the stage tree (the ramdisk). The only
things that ever delete one are the uploader after a send and an /undo of an unsent dart. With no
central configured nothing uploads, so the tree grows until a frame cannot be written and /game/new
answers 507. Pinned:
  - no central: the stage tree is kept under a byte budget, oldest session first
  - the game in play keeps every one of its folders
  - only `session-*` folders of the stage tree go: stats.db and everything else stay
  - a board WITH a central never prunes (its frames are training data waiting for the upload)
  - each prune is in the decision log
"""
import os
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from trainer import stage_retention
from trainer.central_client import NullCentral
from trainer.throw_store import StageWriteError


class _Ctx:
    """The three things the pruner reads: the stage dir, the submitter, the session state."""

    def __init__(self, stage, submitter, session_dir, game_start=None):
        from types import SimpleNamespace
        self.stage = str(stage)
        self.submitter = submitter
        self.st = SimpleNamespace(session_dir=session_dir, stage_game_start=game_start)
        self.events = []

    def elog(self, ev, **kw):
        self.events.append((ev, kw))


class _Central:
    configured = True


def _session(stage: Path, name: str, rounds: int, kb_per_round: int = 100, mtime: float | None = None) -> Path:
    s = stage / name
    for r in range(1, rounds + 1):
        d = s / ("round-%04d" % r) / "throw-01"
        d.mkdir(parents=True)
        (d / "cam0.png").write_bytes(b"x" * (kb_per_round * 1000))
    (s / "session.json").write_text("{}")
    if mtime is not None:
        os.utime(s, (mtime, mtime))
    return s


def test_no_central_oldest_sessions_go_first_until_under_the_budget(tmp_path):
    stage = tmp_path / "stage"
    old = _session(stage, "session-1", 3, mtime=1000)
    mid = _session(stage, "session-2", 3, mtime=2000)
    new = _session(stage, "session-3", 3, mtime=3000)
    live = _session(stage, "session-4", 3)
    (stage / "stats.db").write_bytes(b"db")
    (stage / "events-session-4.jsonl").write_text("{}\n")
    ctx = _Ctx(stage, NullCentral(), live)

    out = stage_retention.prune_offline_stage(ctx, budget_bytes=700_000)

    assert not old.exists() and not mid.exists(), "oldest first"
    assert new.exists(), "it stops as soon as the tree fits"
    assert live.exists() and len(list(live.glob("round-*"))) == 3
    assert (stage / "stats.db").read_bytes() == b"db"
    assert (stage / "events-session-4.jsonl").exists()
    assert out["sessions"] == 2 and out["freed_bytes"] >= 600_000
    assert [e for e, _ in ctx.events] == ["offline_stage_pruned"]
    assert ctx.events[0][1]["sessions"] == 2


def test_under_the_budget_nothing_goes_and_nothing_is_logged(tmp_path):
    stage = tmp_path / "stage"
    old = _session(stage, "session-1", 2, mtime=1000)
    live = _session(stage, "session-2", 2)
    ctx = _Ctx(stage, NullCentral(), live)
    out = stage_retention.prune_offline_stage(ctx, budget_bytes=10_000_000)
    assert old.exists() and out["sessions"] == 0 and ctx.events == []


def test_a_board_with_a_central_never_prunes(tmp_path):
    stage = tmp_path / "stage"
    old = _session(stage, "session-1", 3, mtime=1000)
    live = _session(stage, "session-2", 3)
    for sub in (_Central(), object()):          # no `configured` at all reads as a central: fail closed
        ctx = _Ctx(stage, sub, live, game_start=("session-2", 3))
        out = stage_retention.prune_offline_stage(ctx, budget_bytes=1)
        assert old.exists() and len(list(live.glob("round-*"))) == 3
        assert out == {"sessions": 0, "rounds": 0, "freed_bytes": 0} and ctx.events == []


def test_the_session_in_play_is_never_removed_even_when_it_alone_is_over_the_budget(tmp_path):
    stage = tmp_path / "stage"
    live = _session(stage, "session-1", 4)
    ctx = _Ctx(stage, NullCentral(), live)       # no game start known: nothing of it may go
    out = stage_retention.prune_offline_stage(ctx, budget_bytes=1)
    assert len(list(live.glob("round-*"))) == 4 and out["rounds"] == 0


def test_rounds_of_earlier_games_go_but_the_game_in_play_keeps_all_of_its_own(tmp_path):
    """The trainer keeps ONE session for the whole process, so a board that stays up has nothing
    but the session in play. Its rounds from games that are over are the oldest frames then."""
    stage = tmp_path / "stage"
    live = _session(stage, "session-1", 6)
    ctx = _Ctx(stage, NullCentral(), live, game_start=("session-1", 5))
    out = stage_retention.prune_offline_stage(ctx, budget_bytes=310_000)
    left = sorted(p.name for p in live.glob("round-*"))
    assert left == ["round-0004", "round-0005", "round-0006"], "oldest rounds first, only as many as needed"
    assert out["rounds"] == 3
    out = stage_retention.prune_offline_stage(ctx, budget_bytes=1)
    assert sorted(p.name for p in live.glob("round-*")) == ["round-0004", "round-0005", "round-0006"], \
        "the game in play (rounds 5 and 6) is never touched, nor the round before it (still saving)"
    assert (live / "session.json").exists()


def test_a_game_start_stamp_from_another_session_frees_nothing_of_this_one(tmp_path):
    stage = tmp_path / "stage"
    live = _session(stage, "session-2", 4)
    ctx = _Ctx(stage, NullCentral(), live, game_start=("session-1", 4))
    stage_retention.prune_offline_stage(ctx, budget_bytes=1)
    assert len(list(live.glob("round-*"))) == 4


def test_only_session_folders_of_the_stage_tree_are_ever_candidates(tmp_path):
    """The stage dir can BE the data dir (DT_STAGE_DIR='' or no writable ramdisk): stats.db, the
    outbox, the spill and the calibration then sit right beside the sessions."""
    stage = tmp_path / "data"
    _session(stage, "session-1", 2, mtime=1000)
    live = _session(stage, "session-2", 1)
    keep = []
    for rel in ("stats.db", "outbox/1.json", "spill/session-1-r0001-t01/cam0.png",
                "calibration/cam0/calibration.json", "session-notes.txt"):
        p = stage / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"k" * 300_000)
        keep.append(p)
    stage_retention.prune_offline_stage(_Ctx(stage, NullCentral(), live), budget_bytes=1)
    assert all(p.exists() for p in keep)
    assert not (stage / "session-1").exists()


def test_the_budget_is_a_tunable_and_never_more_than_half_the_filesystem(monkeypatch, tmp_path):
    from collections import namedtuple
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(stage_retention.shutil, "disk_usage", lambda p: Usage(1_000_000_000, 0, 1_000_000_000))
    monkeypatch.delenv("DT_OFFLINE_STAGE_MAX_MB", raising=False)
    assert stage_retention.budget_bytes(str(tmp_path)) == 500_000_000      # 512 MB default, capped
    monkeypatch.setenv("DT_OFFLINE_STAGE_MAX_MB", "100")
    assert stage_retention.budget_bytes(str(tmp_path)) == 100_000_000
    monkeypatch.setattr(stage_retention.shutil, "disk_usage", lambda p: Usage(64_000_000_000, 0, 1))
    monkeypatch.delenv("DT_OFFLINE_STAGE_MAX_MB", raising=False)
    assert stage_retention.budget_bytes(str(tmp_path)) == 512_000_000


def test_a_failed_frame_write_prunes_harder_than_the_budget(tmp_path):
    stage = tmp_path / "stage"
    old = _session(stage, "session-1", 3, mtime=1000)
    live = _session(stage, "session-2", 1)
    ctx = _Ctx(stage, NullCentral(), live)
    stage_retention.prune_offline_stage(ctx, budget_bytes=500_000)
    assert old.exists(), "400 kB fits a 500 kB budget"
    stage_retention.prune_offline_stage(ctx, budget_bytes=500_000, urgent=True)
    assert not old.exists(), "a write just failed: go down to half the budget"


# ── the real board ───────────────────────────────────────────────────────────────────────────────

def _frames():
    f = np.full((72, 128, 3), 7, np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


def _tree_bytes(stage: Path) -> int:
    return sum(p.stat().st_size for s in stage.glob("session-*") for p in s.rglob("*") if p.is_file())


def test_many_games_on_a_board_without_a_central_stay_under_the_budget_and_never_507(mk_app, tmp_path, monkeypatch):
    """Every game start writes a reference and every dart three frames; nothing uploads them."""
    budget = 40_000
    monkeypatch.setattr(stage_retention, "budget_bytes", lambda stage: budget)
    stage = tmp_path / "stage"
    _session(stage, "session-0", 2, kb_per_round=30, mtime=1000)     # left by an earlier start of the service
    (tmp_path / "keep.txt").write_text("not the stage tree")
    app = mk_app(_frames, stage_dir=str(stage))
    assert app.state.ctx.submitter.configured is False
    cl = TestClient(app)
    st = app.state.ctx.st
    peak = 0
    for _ in range(25):
        r = cl.post("/game/new", json={"mode": "count_up", "player": "p", "config": {"rounds": 2}})
        assert r.status_code == 200, r.text
        for _ in range(3):
            assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}}).status_code == 200
        # the game in play keeps its reference and every dart's frames
        assert (Path(st.round_dir) / "reference").is_dir()
        assert len(list(Path(st.round_dir).glob("throw-*"))) == 3
        peak = max(peak, _tree_bytes(stage))
    one_game = _tree_bytes(stage) / max(1, len(list(st.session_dir.glob("round-*"))))
    assert not (stage / "session-0").exists(), "the earlier session went first"
    assert peak <= budget + 2 * one_game, "the tree stays near the budget instead of growing with every game"
    assert len(list(st.session_dir.glob("round-*"))) < 25
    assert (tmp_path / "keep.txt").exists() and (tmp_path / "stats.db").exists()
    events = (tmp_path / "stage").glob("events-*.jsonl")
    assert any("offline_stage_pruned" in p.read_text() for p in events), "each prune is in the decision log"


def test_a_full_frame_store_on_a_board_without_a_central_is_pruned_and_the_game_starts(mk_app, tmp_path, monkeypatch):
    """The 507 path: relieve_ramdisk is a no-op without a central, so /game/new used to refuse."""
    stage = tmp_path / "stage"
    old = _session(stage, "session-0", 3, mtime=1000)
    app = mk_app(_frames, stage_dir=str(stage))
    from trainer.pipeline.core import Pipeline
    real = Pipeline.start_game

    def full_until_pruned(self, *a, **k):
        if old.exists():
            raise StageWriteError("could not save a camera frame to %s (0 MB free of 1900 MB) — the "
                                  "rig's frame storage is probably full" % stage)
        return real(self, *a, **k)
    monkeypatch.setattr(Pipeline, "start_game", full_until_pruned)
    monkeypatch.setattr(stage_retention, "budget_bytes", lambda stage: 100_000)
    r = TestClient(app).post("/game/new", json={"mode": "count_up", "player": "p"})
    assert r.status_code == 200, r.text
    assert not old.exists()


def test_a_board_with_a_central_keeps_every_frame_through_many_games(mk_app, tmp_path, monkeypatch):
    class _Queueing:
        configured = True
        rejected = ""
        locked = ""

        def relieve_ramdisk(self, min_free=None):
            return 0

        def __getattr__(self, name):
            return lambda *a, **k: None

    monkeypatch.setattr(stage_retention, "budget_bytes", lambda stage: 1)
    stage = tmp_path / "stage"
    old = _session(stage, "session-0", 2, mtime=1000)
    app = mk_app(_frames, stage_dir=str(stage), submitter=_Queueing(), telemetry_start=False)
    cl = TestClient(app)
    st = app.state.ctx.st
    for _ in range(6):
        assert cl.post("/game/new", json={"mode": "count_up", "player": "p"}).status_code == 200
        assert cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}}).status_code == 200
    assert old.exists()
    assert len(list(st.session_dir.glob("round-*"))) == 6



def test_a_board_whose_sign_up_failed_is_pruned_like_any_offline_board():
    """A fresh install has a central address by default; started without internet it cannot sign
    up and runs NullCentral. Nothing queues its pictures and a reboot empties the ramdisk, so
    sparing them saves nothing and brings the 507 back (tried and reverted)."""
    import inspect

    from trainer import __main__ as main
    assert not hasattr(NullCentral, "wants_central")
    assert "wants_central" not in inspect.getsource(main) + inspect.getsource(stage_retention)
