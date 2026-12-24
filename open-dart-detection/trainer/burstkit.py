"""Offline checks on kept bursts (trainer.burst_ledger). No model here — numpy and OpenCV only, so
the same file runs on a rig and on a desktop; comparing the two is itself a test (decoders).

    python3 -m trainer.burstkit verify <bursts-dir>          # does each burst reproduce its picture?
    python3 -m trainer.burstkit fingerprint <bursts-dir>     # per-frame decoded-pixel hashes (diff two machines)
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np

from trainer.capture import median_burst


def load_frames(d: Path, cam, tag: str = "u") -> list:
    """Decoded frames of one camera, oldest first — decoded exactly as the rig does."""
    paths = sorted(d.glob("cam%s-%s*.jpg" % (cam, tag)), key=lambda p: int(p.stem.split(tag)[-1]))
    return [cv2.imdecode(np.frombuffer(p.read_bytes(), np.uint8), cv2.IMREAD_COLOR) for p in paths]


def verify_dir(d) -> dict:
    """{camera: 'ok' | 'mismatch' | 'decoded' | 'missing'} for one burst folder."""
    d = Path(d)
    meta = json.loads((d / "burst.json").read_text())
    out = {}
    for cam, m in meta.items():
        if m.get("mode") != "jpeg":
            out[cam] = "decoded"
            continue
        frames = load_frames(d, cam)
        if len(frames) != m.get("used") or any(f is None for f in frames):
            out[cam] = "missing"
            continue
        sha = hashlib.sha256(median_burst(frames).tobytes()).hexdigest()
        out[cam] = "ok" if sha == m.get("median_sha256") else "mismatch"
    return out


def burst_dirs(root) -> list:
    return sorted(p.parent for p in Path(root).rglob("burst.json"))


def _main(argv) -> int:
    if len(argv) < 3 or argv[1] not in ("verify", "fingerprint"):
        print(__doc__)
        return 2
    dirs = burst_dirs(argv[2])
    if argv[1] == "verify":
        tally: dict = {}
        for d in dirs:
            for cam, res in verify_dir(d).items():
                tally[res] = tally.get(res, 0) + 1
                if res in ("mismatch", "missing"):
                    print("%s cam%s: %s" % (d, cam, res))
        print("bursts: %d folders — %s" % (len(dirs), tally))
        return 1 if tally.get("mismatch") or tally.get("missing") else 0
    for d in dirs:
        for p in sorted(d.glob("cam*-*.jpg")):
            img = cv2.imdecode(np.frombuffer(p.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
            if img is None:                      # it crashed on .tobytes() here before
                raise SystemExit("burstkit fingerprint: %s does not decode" % p)
            print("%s %s" % (hashlib.sha256(img.tobytes()).hexdigest()[:16], p.relative_to(argv[2])))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
