"""A voice note on the board's own microphone.

A tablet on the board's plain http:// page cannot use its own microphone (browsers allow it only on
https or localhost), so a board with a microphone of its own can record the note instead.

Privacy: start() is what opens the microphone. On a board with an admin PIN, only an admin can
call it. On an open board, any JSON client on the board's network can. While it is open the
board screen shows Recording. The finished clip is given once, to the session that started it.
Finding out whether there is a microphone never opens one: probe() reads /proc/asound/pcm and
checks the device node's permissions. One recording at a time, at most 60 s (arecord's own -d,
plus a watchdog that kills it), and the clip is deleted when it is sent, discarded, or replaced.

The recorder runs as an argv list (no shell). It reads the sound card directly (plughw:C,D),
because the trainer's service user has no PipeWire session; a card the desktop sound server holds
fails with "busy", which start() reports.

Stdlib only.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

MAX_S = 60
RATE = 16000                    # 16 kHz mono 16-bit: 60 s is 1.92 MB, under central's 2 MiB cap
_CAPTURE = re.compile(r"^(\d+)-(\d+):.*\bcapture \d+", re.M)


def capture_devices(pcm_list: str = "/proc/asound/pcm", dev_dir: str = "/dev/snd") -> list[str]:
    """The ALSA capture devices this process may open, as plughw:C,D. Reads two listings; opens
    no device."""
    try:
        text = Path(pcm_list).read_text()
    except OSError:
        return []
    out = []
    for card, dev in _CAPTURE.findall(text):
        node = Path(dev_dir) / ("pcmC%dD%dc" % (int(card), int(dev)))
        if node.exists() and os.access(node, os.R_OK | os.W_OK):
            out.append("plughw:%d,%d" % (int(card), int(dev)))
    return out


MAX_CLIP_BYTES = 2 * 1024 * 1024     # central's cap; a browser's 60 s clip is far smaller


def audio_kind(data: bytes) -> str | None:
    """webm, ogg, wav or m4a from the clip's own bytes (as central checks), else None."""
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if data[:4] == b"OggS":
        return "ogg"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[4:8] == b"ftyp":
        return "m4a"
    return None


class MicBusy(Exception):
    """Already recording, no microphone, or the recorder would not start."""


class BoardMic:
    def __init__(self, work_dir: str | os.PathLike, *,
                 devices: Callable[[], list[str]] | None = None,
                 which: Callable[[str], str | None] | None = None,
                 popen: Callable[..., subprocess.Popen] | None = None,
                 max_s: float = MAX_S):
        self.path = Path(work_dir) / "feedback" / "voice-note.wav"
        # Looked up at call time, so a test can stand in for the sound card and the recorder.
        self._devices = devices or (lambda: capture_devices())
        self._which = which or (lambda name: shutil.which(name))
        self._popen = popen or (lambda *a, **k: subprocess.Popen(*a, **k))
        self.max_s = max_s
        self._proc: subprocess.Popen | None = None
        self._started = 0.0
        self._watchdog: threading.Timer | None = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        return bool(self._which("arecord")) and bool(self._devices())

    def status(self) -> dict:
        with self._lock:
            rec = self._proc is not None and self._proc.poll() is None
            return {"available": self.available(), "recording": rec,
                    "elapsed": round(time.monotonic() - self._started, 1) if rec else 0.0,
                    "clip": (not rec) and self.path.exists() and self.path.stat().st_size > 44,
                    "max_s": self.max_s}

    def start(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise MicBusy("already recording")
            exe, devs = self._which("arecord"), self._devices()
            if not exe or not devs:
                raise MicBusy("this board has no microphone it can use")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.unlink(missing_ok=True)                  # a new recording replaces the last
            argv = [exe, "-q", "-D", devs[0], "-f", "S16_LE", "-r", str(RATE), "-c", "1", "-t", "wav",
                    "-d", str(int(self.max_s)), str(self.path)]
            try:
                self._proc = self._popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.PIPE)
            except OSError as e:
                raise MicBusy("the recorder would not start: %s" % e) from e
            self._started = time.monotonic()
            self._watchdog = threading.Timer(self.max_s + 2, self._kill)
            self._watchdog.daemon = True
            self._watchdog.start()
            proc = self._proc
        time.sleep(0.2)                                        # a busy card fails at once
        if proc.poll() not in (None, 0):
            raw = proc.stderr.read() if proc.stderr else b""
            err = (raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)).strip()
            self.discard()
            raise MicBusy("the board's microphone is busy or failed: %s" % (err[:200] or "no reason given"))

    def _kill(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                self._proc.kill()

    def stop(self) -> dict:
        """End the recording (arecord finishes the WAV header on SIGINT)."""
        with self._lock:
            proc, self._proc = self._proc, None
            if self._watchdog is not None:
                self._watchdog.cancel()
                self._watchdog = None
        if proc is not None and proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
        size = self.path.stat().st_size if self.path.exists() else 0
        return {"bytes": size, "seconds": round(max(0, size - 44) / (RATE * 2), 1)}

    def clip(self) -> bytes | None:
        if self.status()["recording"] or not self.path.exists():
            return None
        data = self.path.read_bytes()
        return data if len(data) > 44 else None

    def take(self) -> bytes | None:
        """The finished clip for a report; it is deleted here, so it is sent once."""
        data = self.clip()
        if data is not None:                                   # never unlink a file still being written
            self.path.unlink(missing_ok=True)
        return data

    def discard(self) -> None:
        self.stop()
        self.path.unlink(missing_ok=True)
