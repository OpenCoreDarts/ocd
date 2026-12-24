"""Frame retention on a board with NO central (offline stats).

Every throw, round reference and removed-dart folder is written to the stage tree (the ramdisk,
`<stage>/session-*/round-NNNN/...`). The only things that ever delete one are the uploader after a
send and an /undo of an unsent dart. With no central configured (`NullCentral`) nothing uploads, so
the tree grew until a frame could not be written and /game/new answered 507 — for good, until a
reboot.

A board whose sign-up failed at start (an address is set, the default, but there was no internet)
runs `NullCentral` too and IS pruned: nothing queues its pictures and the ramdisk is emptied at a
reboot, so sparing them saves no training data and brings the 507 back for the usual offline board.

The rule: with no central configured the stage tree is kept under a byte
budget, oldest first. It never touches

  - a board that HAS a central (reachable or not, locked or not): its frames are training data
    waiting for the upload. A submitter that does not say `configured = False` counts as a central
    (fail closed, the data-quality rule);
  - anything that is not a `session-*` folder directly under the stage dir: stats.db, the outbox,
    the spill, the calibration and the decision log sit beside the sessions when the stage dir is
    the data dir (DT_STAGE_DIR='' or no writable ramdisk);
  - the game in play.

Order: whole sessions other than the one in play, oldest first. The trainer keeps ONE session for
the life of the process, so on a board that stays up that alone frees nothing; then the rounds of
the session in play that belong to EARLIER games (before `st.stage_game_start`, stamped by
Pipeline.start_game), oldest first. The last round before the game in play stays as well: the
previous game's final darts and removed-dart records may still be saving into it. No count on the board reads these folders: stats.db has every
dart.

`DT_OFFLINE_STAGE_MAX_MB` (default 512) is the budget; it is never more than half of the stage
filesystem, so it also works on a small ramdisk. Each prune is one `offline_stage_pruned` line in
the decision log.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from trainer.params import env_num

DEFAULT_MAX_MB = 512.0
MAX_SHARE_OF_FILESYSTEM = 0.5
_NOTHING = {"sessions": 0, "rounds": 0, "freed_bytes": 0}


def budget_bytes(stage: str) -> int:
    """The byte budget of the stage tree: DT_OFFLINE_STAGE_MAX_MB, capped at half the filesystem."""
    mb = env_num("DT_OFFLINE_STAGE_MAX_MB", DEFAULT_MAX_MB)
    if mb is None or mb <= 0:
        mb = DEFAULT_MAX_MB
    budget = int(mb * 1_000_000)
    try:
        budget = min(budget, int(shutil.disk_usage(stage).total * MAX_SHARE_OF_FILESYSTEM))
    except OSError:
        pass
    return budget


def _size(path: Path) -> int:
    n = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                n += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return n


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _round_idx(path: Path) -> int | None:
    try:
        return int(path.name.split("-")[1])
    except (IndexError, ValueError):
        return None


def _earlier_rounds(live: Path, st) -> list[Path]:
    """The live session's rounds from before the game in play, oldest first; [] when unknown.
    The round right before it is kept too: a save thread of the previous game's last visit (async
    frame writes, a removed-dart record) may still be writing into it."""
    start = getattr(st, "stage_game_start", None)
    if not start or start[0] != live.name:
        return []                                   # no stamp, or one from another session: nothing
    first = int(start[1])
    out = []
    for p in live.glob("round-*"):
        i = _round_idx(p)
        if i is not None and i < first - 1 and p.is_dir() and not p.is_symlink():
            out.append((i, p))
    return [p for _i, p in sorted(out)]


def prune_offline_stage(ctx, *, budget_bytes: int | None = None, urgent: bool = False) -> dict:
    """Bring the stage tree under its budget on a board without a central. `urgent` (a frame write
    just failed) goes down to half of it. Returns what went; never raises."""
    try:
        if getattr(ctx.submitter, "configured", True):
            return dict(_NOTHING)
        st = ctx.st
        live = Path(st.session_dir).resolve() if getattr(st, "session_dir", None) else None
        stage = Path(ctx.stage)
        if live is None or not stage.is_dir():
            return dict(_NOTHING)
        # the module's budget_bytes(), which the keyword of the same name shadows in here
        budget = globals()["budget_bytes"](str(stage)) if budget_bytes is None else int(budget_bytes)
        if urgent:
            budget //= 2
        sessions = [p for p in stage.glob("session-*") if p.is_dir() and not p.is_symlink()]
        sizes = {p: _size(p) for p in sessions}
        total = sum(sizes.values())
        if total <= budget:
            return dict(_NOTHING)
        before = total
        n_sess = n_rounds = 0
        for p in sorted((p for p in sessions if p.resolve() != live), key=_mtime):
            if total <= budget:
                break
            shutil.rmtree(p, ignore_errors=True)
            total -= sizes[p]
            n_sess += 1
        if total > budget:
            for p in _earlier_rounds(live, st):
                if total <= budget:
                    break
                size = _size(p)
                shutil.rmtree(p, ignore_errors=True)
                total -= size
                n_rounds += 1
        out = {"sessions": n_sess, "rounds": n_rounds, "freed_bytes": before - total}
        if n_sess or n_rounds:
            ctx.elog("offline_stage_pruned", budget_bytes=budget, urgent=bool(urgent),
                     left_bytes=total, **out)
        return out
    except Exception as e:  # noqa: BLE001 — housekeeping must never cost a game start or a dart
        try:
            ctx.elog("error", where="offline_stage_prune", err="%s: %s" % (type(e).__name__, e))
        except Exception:  # noqa: BLE001
            pass
        return dict(_NOTHING)


def relieve(ctx, min_free: float | None = None) -> int:
    """A frame could not be written: free stage space, whichever way this board can. With a central
    the queued frames move to durable storage (Submitter.relieve_ramdisk); without one the stage
    tree is pruned. Returns what the submitter moved."""
    moved = (ctx.submitter.relieve_ramdisk(min_free=min_free) if min_free is not None
             else ctx.submitter.relieve_ramdisk())
    prune_offline_stage(ctx, urgent=True)
    return moved
