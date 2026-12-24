"""Keep the raw burst behind every saved picture — a TEST-KIT capture, off unless DT_BURST_KEEP=1.

Question it serves: the cameras deliver JPEG; the rig decodes three frames,
takes their pixel-wise median and re-compresses that. Would keeping the camera's own frames be
better — and does the median help at all? Answering needs, for real throws, the exact frames a
stored picture was made from.

How: every median the monitor makes is `note`d here with its source frames (references only — the
settle path does no extra work). When throw_store saves a picture, `on_saved` looks that SAME array
up (identity, never a guess) and writes its frames to <dir>/<session>/<round>/<throw|reference>/:
camN-u<k>.jpg = the frames the median used (oldest first), camN-x<k>.jpg = other frames taken
after the dart landed, burst.json = per camera the mode, the counts and a sha256 of the median's
pixels. trainer.burstkit.verify_dir re-decodes, re-averages and compares that fingerprint.

A debug capture must never touch the game: nothing here raises, and it stops at a byte cap or when
the card runs low."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import weakref
from pathlib import Path


def pixels_sha(img) -> str:
    return hashlib.sha256(img.tobytes()).hexdigest()


# ── provenance: which frames made this picture ───────────────────────────────────────────────
# In memory only — no folder, no size cap — and separate from the debug capture below: the save
# path (DT_FRAME_STORE=jpeg3) asks it too, and a full or switched-off debug capture must never make
# production fall back to the picture.
_PROV_LOCK = threading.Lock()
_HELD: dict = {}                             # id(picture) -> (weakref, cam, used, extra, raw)


def active() -> bool:
    """Is anything listening? The monitor notes a picture's frames only then (a few references)."""
    from trainer import params
    return LEDGER is not None or params.FRAME_STORE == "jpeg3"


def note(img, cam, used, extra=(), raw: bool = True) -> None:
    try:
        key = id(img)
        ref = weakref.ref(img, lambda _r, key=key: _drop(key))
        with _PROV_LOCK:
            _HELD[key] = (ref, cam, list(used), list(extra), bool(raw))
    except Exception:  # noqa: BLE001 — provenance must never touch the game
        pass


def _drop(key) -> None:
    with _PROV_LOCK:
        _HELD.pop(key, None)


def lookup(img):
    """(cam, used frames, extra frames, raw?) for THIS array — identity, never a guess — or None."""
    with _PROV_LOCK:
        e = _HELD.get(id(img))
    if e is None or e[0]() is not img:
        return None
    return e[1], e[2], e[3], e[4]


def held() -> int:
    with _PROV_LOCK:
        return len(_HELD)


class BurstLedger:
    """The DEBUG capture (DT_BURST_KEEP): writes a saved picture's frames to its own folder."""

    def __init__(self, out_dir: str, max_bytes: int = 3 * 1024 ** 3, min_free_bytes: int = 5 * 1024 ** 3):
        self.dir = Path(out_dir)
        self.max_bytes, self.min_free_bytes = max_bytes, min_free_bytes
        self._lock = threading.Lock()
        self._n = {"saved": 0, "unmatched": 0, "errors": 0}
        self._stopped = False
        try:
            self._written = sum(p.stat().st_size for p in self.dir.rglob("*") if p.is_file())
        except OSError:
            self._written = 0

    def note(self, img, cam, used, extra=(), raw: bool = True) -> None:
        note(img, cam, used, extra, raw)

    def stats(self) -> dict:
        return {**self._n, "held": held(), "bytes": self._written}

    # ── throw_store: a picture was saved ─────────────────────────────────────────────────────
    def _full(self) -> bool:
        if self._written >= self.max_bytes:
            return True
        try:
            return self.dir.exists() and shutil.disk_usage(self.dir).free < self.min_free_bytes
        except OSError:
            return True

    def _out(self, dest: Path) -> Path:
        return self.dir.joinpath(*Path(dest).parts[-3:])

    def on_saved(self, dest, cam, img) -> None:
        try:
            e = lookup(img)
            if e is None:
                self._n["unmatched"] += 1
                return
            if self._full():
                if not self._stopped:
                    self._stopped = True
                    print("[bursts] capture stopped: the size cap or the card's free-space floor is "
                          "reached — turn DT_BURST_KEEP off, or clear %s" % self.dir, flush=True)
                return
            _cam, used, extra, raw = e
            out = self._out(Path(dest))
            out.mkdir(parents=True, exist_ok=True)
            meta = {"mode": "jpeg" if raw else "decoded", "used": len(used), "extra": len(extra),
                    "shape": list(img.shape), "median_sha256": pixels_sha(img)}
            if raw:
                for tag, frames in (("u", used), ("x", extra)):
                    for k, f in enumerate(frames):
                        data = f.tobytes()
                        (out / ("cam%s-%s%d.jpg" % (cam, tag, k))).write_bytes(data)
                        self._written += len(data)
            with self._lock:                  # three cameras write the same burst.json
                p = out / "burst.json"
                all_meta = json.loads(p.read_text()) if p.exists() else {}
                all_meta[str(cam)] = meta
                tmp = out / "burst.json.tmp"
                tmp.write_text(json.dumps(all_meta, indent=1))
                os.replace(tmp, p)
            self._n["saved"] += 1
        except Exception:
            self._n["errors"] += 1

    def on_label(self, throw_dir, label: dict) -> None:
        try:
            out = self._out(Path(throw_dir))
            if out.is_dir():
                (out / "label.json").write_text(json.dumps(label, indent=1))
        except Exception:
            self._n["errors"] += 1


# The one ledger of this process (None = capture off). Set by trainer.__main__ from DT_BURST_KEEP.
LEDGER: BurstLedger | None = None
