"""Durable on-disk outbox so the game submits highscores + throws best-effort and
survives the central server being down (drains on reconnect)."""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path


def write_atomic(path: Path, text: str) -> None:
    """Write `text` to `path` via a sibling temp file + os.replace so concurrent
    readers of `*.json` never observe a 0-byte or half-written job."""
    p = Path(path)
    tmp = p.parent / (".%s.%d.%d.tmp" % (p.name, os.getpid(), threading.get_ident()))
    try:
        tmp.write_text(text)
        os.replace(tmp, p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


class Outbox:
    """On-disk FIFO of pending jobs (one JSON file each, named for monotonic ordering)."""

    def __init__(self, root: str):
        self.dir = Path(root) / "outbox"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._n = 0
        self._lock = threading.Lock()

    def enqueue(self, kind: str, payload: dict, first: bool = False, at: float | None = None,
                asked: str = "") -> Path:
        """Persist a `{kind, payload}` job and return its file path. `first` puts it ahead of every
        normally queued job (FIFO among themselves): an ID proof must reach central before the
        uploads it decides the key for. `at` (epoch s) files it as if queued then — a job deferred
        to a later time sorts behind everything queued before it is due. `asked` is the server
        its players had said yes to when it was queued."""
        with self._lock:
            self._n += 1
            n = self._n
        jid = "%013d-%04d" % (int((time.time() if at is None else at) * 1000), n)
        if first:
            jid = "0000000000000-" + jid           # sorts before every "<epoch ms>-" name
        path = self.dir / ("%s.json" % jid)
        write_atomic(path, json.dumps({"id": jid, "kind": kind, "payload": payload,
                                       **({"asked": asked} if asked else {})}))
        return path

    def pending(self) -> list[Path]:
        """All queued job files, oldest first."""
        return sorted(self.dir.glob("*.json"))

    def load(self, path: Path) -> dict:
        """Read and parse a job file into its `{id, kind, payload}` dict. ValueError for a file that
        holds no job: a power cut can leave one empty."""
        job = json.loads(Path(path).read_text())
        if not isinstance(job, dict) or not isinstance(job.get("payload"), dict):
            raise ValueError("not a job: %s" % Path(path).name)
        return job

    def remove(self, path: Path) -> None:
        """Delete a job file (after it's been sent); no error if already gone."""
        with self._lock:
            Path(path).unlink(missing_ok=True)

    def change(self, path: Path, how: Callable[[dict], dict]) -> dict | None:
        """Change a waiting job under its own name, so it keeps its place. `how` gets the job as it is
        on disk NOW: an upload can take minutes, and a player's no or a move of the pictures may have
        changed the job meanwhile. Returns it as it is then, or None when it is not waiting any more:
        a job that was sent or set aside is never written again."""
        with self._lock:
            try:
                job = json.loads(Path(path).read_text())
            except FileNotFoundError:
                return None
            new = how(job)
            if new != job:
                write_atomic(Path(path), json.dumps(new))
            return new

    def replace(self, path: Path, job: dict) -> None:
        """Write a waiting job again under its own name, so it keeps its place."""
        if Path(path).is_file():
            write_atomic(Path(path), json.dumps(job))

    def set_aside(self, path: Path, reason: str) -> Path:
        """Move a job that can never send into outbox/orphaned/ with its reason — kept (never delete data), no longer
        pending, no longer counted or aged."""
        dst_dir = self.dir / "orphaned"
        dst_dir.mkdir(exist_ok=True)
        p = Path(path)
        with self._lock:
            try:
                job = self.load(p)
                job["set_aside"] = {"reason": reason, "ts": time.time()}
                dst = dst_dir / p.name
                write_atomic(dst, json.dumps(job))
                p.unlink(missing_ok=True)
                return dst
            except (OSError, ValueError):
                dst = dst_dir / p.name
                p.replace(dst)
                return dst

    def held_folders(self) -> set:
        """Folders a queued or set-aside job still names. One read of the queue."""
        out = set()
        for path in [*self.pending(), *(self.dir / "orphaned").glob("*.json")]:
            try:
                job = self.load(path)
            except (OSError, ValueError):
                continue
            td = (job.get("payload") or {}).get("throw_dir")
            if not td:
                continue
            try:
                out.add(str(Path(td).resolve()))
            except OSError:
                out.add(str(td))
        return out

    def holds_folder(self, folder) -> bool:
        """True when a queued or set-aside job still names this throw folder (stage or spill)."""
        try:
            want = str(Path(folder).resolve())
        except OSError:
            want = str(folder)
        held = self.held_folders()
        return want in held or str(folder) in held

    def count(self) -> int:
        """Number of jobs still queued."""
        return len(list(self.dir.glob("*.json")))

    def oldest_age_s(self) -> float | None:
        """Seconds since the OLDEST queued job was written, or None if the queue is empty.

        Depth alone cannot tell a busy queue from a stalled one: 37 jobs mid-session is
        normal, 37 jobs whose head is 17 minutes old is the stall. Age is the
        signal that says which."""
        js = self.pending()
        if not js:
            return None
        return time.time() - min(p.stat().st_mtime for p in js)
