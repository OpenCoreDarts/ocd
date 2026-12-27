"""The players' own callouts: one short recording per player, kept on this board only.

The caller plays a recording in place of the player's name in party games. The page that records
trims it and brings it to the voice's level; here it is only checked and kept. Every clip is stored
as plain sound data (16-bit mono WAV, no other chunk), named after its content: a new recording has
a new name, so a page that still holds the old one asks for the new one.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
import wave
from pathlib import Path

from trainer.identity import normalize_player

PREFIX = "callouts/"
MIN_S, MAX_S = 0.15, 3.2             # the page records 3 s; a little room for its own rounding
RATES = range(8000, 48001)
_CLIP_RE = re.compile(r"[0-9a-f]{16}")


def plain_wav(raw: bytes) -> bytes:
    """The recording as a bare WAV, or ValueError with what is wrong in words for the page."""
    try:
        with wave.open(io.BytesIO(raw), "rb") as w:
            channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            if channels != 1 or width != 2 or rate not in RATES:
                raise ValueError("this is not a recording the board can play")
            frames = w.readframes(int(MAX_S * rate) + 1)
    except (wave.Error, EOFError) as e:
        raise ValueError("this is not a recording the board can play") from e
    seconds = len(frames) / 2 / rate
    if seconds > MAX_S:
        raise ValueError("a callout is at most 3 seconds long")
    if seconds < MIN_S:
        raise ValueError("that was too short to hear")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return out.getvalue()


class Callouts:
    def __init__(self, out_dir):
        self._dir = Path(out_dir) / "callouts"
        self._index = self._dir / "index.json"
        self._lock = threading.Lock()
        self._rows = self._read()

    def _read(self) -> dict[str, dict[str, str]]:
        try:
            raw = json.loads(self._index.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        rows = {}
        for key, row in (raw.items() if isinstance(raw, dict) else ()):
            name, clip = (row.get("name"), row.get("clip")) if isinstance(row, dict) else (None, None)
            if isinstance(name, str) and isinstance(clip, str) and self.path(clip) is not None:
                rows[key] = {"name": name, "clip": clip}
        return rows

    def _write(self) -> None:
        self._replace(self._index, json.dumps(self._rows, ensure_ascii=False, indent=1).encode())
        kept = {row["clip"] for row in self._rows.values()}
        for f in self._dir.glob("*.wav"):
            if f.stem not in kept:
                f.unlink(missing_ok=True)

    def _replace(self, path: Path, data: bytes) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    def save(self, player: str, raw: bytes) -> str:
        """Keep this recording for the player, in place of an older one. Returns the clip's name."""
        data = plain_wav(raw)
        clip = hashlib.sha256(data).hexdigest()[:16]
        with self._lock:
            self._replace(self._dir / (clip + ".wav"), data)
            self._rows[normalize_player(player)] = {"name": player.strip(), "clip": clip}
            self._write()
        return clip

    def remove(self, player: str) -> bool:
        with self._lock:
            if self._rows.pop(normalize_player(player), None) is None:
                return False
            self._write()
            return True

    def rename(self, old: str, new: str) -> None:
        """The player changed their name on this board; the recording goes along."""
        with self._lock:
            row = self._rows.pop(normalize_player(old), None)
            if row is not None:
                self._rows[normalize_player(new)] = {**row, "name": new.strip()}
                self._write()

    def stem(self, player: str | None) -> str | None:
        """What the caller puts into a call for this player: `callouts/<clip>`, or None."""
        row = self._rows.get(normalize_player(player)) if isinstance(player, str) else None
        return PREFIX + row["clip"] if row else None

    def listed(self) -> list[dict[str, str]]:
        return [dict(row) for _, row in sorted(self._rows.items())]

    def path(self, clip: str) -> Path | None:
        """The clip's file. A clip's name is 16 hex digits and nothing else, so it cannot lead out."""
        if not _CLIP_RE.fullmatch(clip):
            return None
        f = self._dir / (clip + ".wav")
        return f if f.is_file() else None
