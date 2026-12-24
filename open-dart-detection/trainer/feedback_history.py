"""This board's recent feedback reports, so they can be finished on a PC.

Typing on a tablet mid-match is painful. A player sends a quick snap (the screen and the game
state, no words) and later opens the board's page on a PC on the same Wi-Fi to type what went
wrong. That PC holds no credential for central, so the board keeps the last reports here and
sends the note to central with its own rig token.

Each report gets a short reference made on the board (`ref`), because central's id only exists
once the outbox has delivered the report, which may be much later. The entry tracks:

  note       the words as they stand now (typed at the board, or added later)
  sent_note  the words central has, once it has any (None until the report is delivered)
  central_id central's id, once delivered
  status     queued | sent | refused | no_central

A note typed while the report is still queued simply rides along: the outbox reads `note` when it
sends. After delivery, a `feedback_note` job sends the difference.

Stdlib only: the slim two-board image imports the routes that use this.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path

KEEP = 20                       # reports kept; the oldest goes, with its picture
# The UI raster is at most 1600 px on a side; the cameras pack stays under 4 MB.
SHOT_MAX = 4 * 1024 * 1024
SHOT_KEEP = KEEP                # screenshot files kept; oldest pictures go, report text stays
NOTE_MAX = 8000
_REF_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"     # no 0/o, 1/l/i: read off a tablet, typed on a PC


def new_ref() -> str:
    return "".join(secrets.choice(_REF_ALPHABET) for _ in range(6))


class FeedbackHistory:
    def __init__(self, out_dir: str | os.PathLike):
        self.dir = Path(out_dir) / "feedback"
        self.path = self.dir / "history.json"
        self._lock = threading.Lock()

    # --- storage ---------------------------------------------------------------------------------
    def _load(self) -> list[dict]:
        try:
            rows = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        return [r for r in rows if isinstance(r, dict) and isinstance(r.get("ref"), str)] \
            if isinstance(rows, list) else []

    def _save(self, rows: list[dict]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".history-")
        with os.fdopen(fd, "w") as f:
            json.dump(rows, f)
        os.replace(tmp, self.path)              # a crash mid-write never leaves half a history

    def shot_path(self, ref: str) -> Path:
        return self.dir / ("%s.png" % ref)

    def _prune_shots(self, rows: list[dict]) -> None:
        """Keep the newest screenshot files only; the reports' text stays."""
        live = {r["ref"] for r in rows}
        try:
            files = [p for p in self.dir.glob("*.png") if p.is_file()]
        except OSError:
            return
        for path in files:
            if path.stem not in live:
                path.unlink(missing_ok=True)
        files = [p for p in files if p.exists()]
        files.sort(key=lambda p: p.stat().st_mtime)
        for path in files[:-SHOT_KEEP]:
            path.unlink(missing_ok=True)
        for r in rows:
            if r.get("has_shot") and not self.shot_path(r["ref"]).exists():
                r["has_shot"] = False

    # --- the board's side ------------------------------------------------------------------------
    def add(self, *, note: str, player: str, screenshot_b64: str | None, has_audio: bool,
            status: str, ts: float | None = None) -> dict:
        """A new report. Its picture is kept beside the history so the PC view can show it."""
        with self._lock:
            rows = self._load()
            taken = {r["ref"] for r in rows}
            ref = new_ref()
            while ref in taken:
                ref = new_ref()
            has_shot = False
            if screenshot_b64:
                try:
                    data = base64.b64decode(screenshot_b64, validate=True)
                except ValueError:
                    data = b""
                if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) <= SHOT_MAX:
                    self.dir.mkdir(parents=True, exist_ok=True)
                    self.shot_path(ref).write_bytes(data)
                    has_shot = True
            entry = {"ref": ref, "ts": time.time() if ts is None else ts, "player": player[:100],
                     "note": note[:NOTE_MAX], "sent_note": None, "central_id": None,
                     "status": status, "has_shot": has_shot, "has_audio": bool(has_audio),
                     "detail": ""}
            rows.append(entry)
            for old in rows[:-KEEP]:
                self.shot_path(old["ref"]).unlink(missing_ok=True)
            rows = rows[-KEEP:]
            self._prune_shots(rows)
            self._save(rows)
            return dict(entry)

    def get(self, ref: str) -> dict | None:
        with self._lock:
            for r in self._load():
                if r["ref"] == ref:
                    return dict(r)
        return None

    def recent(self) -> list[dict]:
        """Newest first."""
        with self._lock:
            return [dict(r) for r in reversed(self._load())]

    def _update(self, ref: str, **fields) -> dict | None:
        with self._lock:
            rows = self._load()
            for r in rows:
                if r["ref"] == ref:
                    r.update(fields)
                    self._save(rows)
                    return dict(r)
        return None

    def set_note(self, ref: str, note: str) -> dict | None:
        return self._update(ref, note=note[:NOTE_MAX])

    # --- the outbox's side -----------------------------------------------------------------------
    def mark_delivered(self, ref: str, central_id: int | None, sent_note: str) -> dict | None:
        return self._update(ref, central_id=central_id, sent_note=sent_note, status="sent", detail="")

    def mark_note_sent(self, ref: str, note: str) -> dict | None:
        return self._update(ref, sent_note=note, status="sent", detail="")

    def mark_audio_lost(self, ref: str, detail: str) -> dict | None:
        """Delivered, but without its voice note: say so rather than show a note central lacks."""
        return self._update(ref, has_audio=False, audio_lost=True, detail=detail[:200])

    def mark_refused(self, ref: str, detail: str) -> dict | None:
        return self._update(ref, status="refused", detail=detail[:200])


def public(entry: dict) -> dict:
    """What the PC view gets: no central id (it means nothing there), and whether the words on
    central are the words on the board."""
    pending = entry.get("sent_note") != entry.get("note")
    return {"ref": entry["ref"], "ts": entry["ts"], "player": entry.get("player", ""),
            "note": entry.get("note", ""), "status": entry.get("status", "queued"),
            "note_pending": bool(pending), "detail": entry.get("detail", ""),
            "shot": ("/feedback/%s/shot.png" % entry["ref"]) if entry.get("has_shot") else None,
            "has_audio": bool(entry.get("has_audio")), "audio_lost": bool(entry.get("audio_lost"))}
