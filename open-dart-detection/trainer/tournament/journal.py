"""Append-only tournament journal. The DURABLE record — fsync before the caller
acknowledges anything. stats.db and the elog are NOT this; they stay best-effort."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path


class JournalBroken(OSError):
    """A journal append failed earlier in this process, so nothing more may be written until the
    trainer restarts (policy A). An OSError on purpose: every hook caller already treats a failed
    append as one (roll the dart back, 503/500), and a broken journal is the same fact."""
    def __init__(self):
        super().__init__("tournament journal is broken — fix storage; restart the trainer to retry")


class JournalCorrupt(Exception):
    def __init__(self, line_no: int, msg: str = ""):
        super().__init__("journal corrupt at line %d %s" % (line_no, msg))
        self.line_no = line_no


def load_events(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    out = []
    lines = Path(path).read_text().splitlines()
    for i, ln in enumerate(lines, 1):
        if not ln.strip():
            continue
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            if i == len(lines):
                print("[tournament] dropping truncated tail line in %s" % path, flush=True)
                break
            raise JournalCorrupt(i)
    return out


class Journal:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.events = load_events(self.path)
        self._rewrite_if_tail_dropped()

    def _rewrite_if_tail_dropped(self):
        if not self.path.exists():
            return
        raw_lines = [l for l in self.path.read_text().splitlines() if l.strip()]
        if len(raw_lines) != len(self.events):
            tmp = str(self.path) + ".tmp"
            with open(tmp, "w") as f:
                for e in self.events:
                    f.write(json.dumps(e) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)

    def append(self, event: dict) -> None:
        self.append_all([event])

    def append_all(self, events: list[dict]) -> None:
        if not events:
            return
        seq = self.events[-1]["seq"] + 1 if self.events else 0
        stamped = []
        for i, e in enumerate(events):
            row = dict(e)
            row["seq"] = seq + i
            row.setdefault("ts", time.time())
            stamped.append(row)
        with open(self.path, "a") as f:
            for row in stamped:
                f.write(json.dumps(row) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self.events.extend(stamped)
