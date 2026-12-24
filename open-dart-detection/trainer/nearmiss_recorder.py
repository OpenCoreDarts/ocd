"""Debug capture for near-misses (DT_NEARMISS_DUMP=1; "set up debug").

a development board's first dart after a takeout is often a near_miss: the motion trigger peaks at
0.38-0.6 of its threshold and the dart is never looked for. The monitor's own frame buffer keeps
only `burst` frames — the flight is gone by the time the near-miss is decided — so this keeps its
own ring of the last few seconds of every camera's frames (raw MJPEG bytes when the cameras run in
passthrough: no decode, no resize) plus each camera's motion value per tick, and writes them on a
near_miss and on a share of detected darts (to compare against). Writing happens on a background
thread: the camera loop only appends to deques.

Off unless DT_NEARMISS_DUMP=1. Output: <data>/debug/nearmiss/<YYYYmmdd-HHMMSS-mmm>-<kind>/
camN-<ms-before-event>.jpg + event.json. An event is ~270 pictures (2.5 s x 30 fps x 3 cameras), so
the capture stops — and says so once in the log — at `max_bytes` written (2 GB) or when the card has
less than `min_free_bytes` (5 GB) free, whichever comes first.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import deque

FPS = 30


class NearMissRecorder:
    def __init__(self, out_dir: str, seconds: float = 2.5, max_events: int = 300, emit_every: int = 8,
                 max_bytes: int = 2 * 1024 ** 3, min_free_bytes: int = 5 * 1024 ** 3):
        self.dir = out_dir
        self.seconds = seconds
        self.max_events = max_events
        self.max_bytes = max_bytes
        self.min_free_bytes = min_free_bytes
        self._stopped = False
        self._encode_warned = False
        self.emit_every = max(1, emit_every)
        self._frames: dict = {}
        self._motion: deque = deque(maxlen=int(seconds * FPS * 4))
        self._lock = threading.Lock()
        self._emits = 0
        self._busy = 0
        os.makedirs(self.dir, exist_ok=True)
        self._written = sum(os.path.getsize(os.path.join(r, f)) for r, _d, fs in os.walk(self.dir) for f in fs)

    def _full(self) -> str | None:
        """Why the capture must stop, or None."""
        import shutil
        if self._written >= self.max_bytes:
            return "%d MB written (the cap)" % (self._written // (1024 * 1024))
        try:
            if shutil.disk_usage(self.dir).free < self.min_free_bytes:
                return "less than %d GB free on the card" % (self.min_free_bytes // 1024 ** 3)
        except OSError:
            return "the card could not be read"
        return None

    # ── called from the camera / motion loops: appends only ─────────────────────────────────
    def add_frame(self, cam, ts: float, frame) -> None:
        with self._lock:
            q = self._frames.get(cam)
            if q is None:
                q = self._frames[cam] = deque(maxlen=int(self.seconds * FPS * 1.5) + 2)
            q.append((ts, frame))

    def add_motion(self, cam, ts: float, changed: int) -> None:
        with self._lock:
            self._motion.append((round(ts, 3), cam, int(changed)))

    def want_emit(self) -> bool:
        """One detected dart in `emit_every` is recorded too, as the comparison."""
        self._emits += 1
        return self._emits % self.emit_every == 1 if self.emit_every > 1 else True

    def idle(self) -> bool:
        return self._busy == 0

    # ── the dump ────────────────────────────────────────────────────────────────────────────
    def dump(self, kind: str, meta: dict, now: float | None = None) -> str | None:
        """Snapshot the window and write it in the background. Returns the folder name, or None
        when the cap is reached."""
        now = time.time() if now is None else now
        try:
            existing = [d for d in os.listdir(self.dir) if os.path.isdir(os.path.join(self.dir, d))]
        except OSError:
            existing = []
        why = "%d events (the cap)" % len(existing) if len(existing) >= self.max_events else self._full()
        if why:
            if not self._stopped:
                self._stopped = True
                print("[nearmiss] capture stopped: %s — turn DT_NEARMISS_DUMP off, or clear %s"
                      % (why, self.dir), flush=True)
            return None
        lo = now - self.seconds
        with self._lock:
            frames = {c: [(t, f) for t, f in q if lo <= t <= now + 0.5] for c, q in self._frames.items()}
            motion = [m for m in self._motion if lo <= m[0] <= now + 0.5]
        name = "%s-%03d-%s" % (time.strftime("%Y%m%d-%H%M%S", time.localtime(now)), int((now % 1) * 1000), kind)
        self._busy += 1
        threading.Thread(target=self._write, args=(name, kind, meta, now, frames, motion), daemon=True).start()
        return name

    def _write(self, name, kind, meta, now, frames, motion) -> None:
        try:
            d = os.path.join(self.dir, name)
            os.makedirs(d, exist_ok=True)
            written: dict = {}
            for c, items in frames.items():
                for t, f in items:
                    path = os.path.join(d, "cam%s-%+05d.jpg" % (c, int(round((t - now) * 1000))))
                    data = _jpeg(f)
                    if not data:
                        if not self._encode_warned:
                            self._encode_warned = True
                            print("[nearmiss] a cam%s frame could not be saved (%s %s)"
                                  % (c, type(f).__name__, getattr(f, "shape", "")), flush=True)
                        continue
                    with open(path, "wb") as fh:
                        fh.write(data)
                    self._written += len(data)
                    written[str(c)] = written.get(str(c), 0) + 1
            with open(os.path.join(d, "event.json"), "w") as fh:
                json.dump({"kind": kind, "ts": now, "meta": meta, "motion": motion,
                           "frames": {str(c): len(v) for c, v in frames.items()},
                           "pictures": written}, fh)
        except Exception as e:  # noqa: BLE001 — a debug dump must never touch the game
            print("[nearmiss] dump %s failed: %s" % (name, e), flush=True)
        finally:
            self._busy -= 1


def _jpeg(frame) -> bytes | None:
    """The frame as JPEG bytes. Raw MJPEG passthrough (the rigs' default) hands over a FLAT uint8
    array that already IS the JPEG — written as it came; a decoded picture is encoded."""
    if isinstance(frame, (bytes, bytearray)):
        return bytes(frame)
    # OpenCV hands the passthrough over as shape (1, N), not (N): test the bytes,
    # not the shape — a JPEG starts with FF D8.
    if getattr(frame, "dtype", None) is not None and str(frame.dtype) == "uint8" and frame.size > 2:
        flat = frame.reshape(-1)
        if flat[0] == 0xFF and flat[1] == 0xD8:
            return flat.tobytes()
    return _encode(frame)


def _encode(frame) -> bytes | None:
    try:
        import cv2
        ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        return buf.tobytes() if ok else None
    except Exception:  # noqa: BLE001
        return None
