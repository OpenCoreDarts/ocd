"""Loaders for the certified dataset + debug-overlay helper."""
import json
import os
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CERTIFIED = ROOT / "data" / "certified"
# The frozen legacy training anchor (frames.LEGACY_EXPECTED_ID).
# READ-ONLY: it defines the warp for every pre-provenance training row. Nothing
# writes here by default; see _refuse_anchor_write.
LEGACY_ANCHOR_DIR = ROOT / "data" / "calibration"
# Default scratch for solver output run from the repo (gitignored). Rigs pass their
# own out_root/overlay_root; this default exists so repo tooling and tests can never
# land on the pinned anchor by omission.
CALIB_OUT = ROOT / "data" / "calibration_out"


def _refuse_anchor_write(target: str | Path, what: str) -> None:
    """Hard-fail on any write aimed at the pinned legacy anchor.

    Changing the CALIB_OUT default fixes accidents; this refuses intent —
    `calibrate_camera(0, out_root=LEGACY_ANCHOR_DIR)` used to clobber the pin
    (the −54°/−144° orientation incidents). Regenerating the anchor is a
    deliberate act: solve into scratch, copy, bump frames.LEGACY_EXPECTED_ID,
    and set DT_REWRITE_LEGACY_ANCHOR=1 for the copy step.
    """
    # Strict "1", not trainer.params.env_flag: this guards the pinned anchor against an
    # ACCIDENTAL write, so only the exact documented opt-in opens it ("yes"/"true" do not).
    if os.environ.get("DT_REWRITE_LEGACY_ANCHOR") == "1":
        return
    anchor = Path(LEGACY_ANCHOR_DIR).resolve()
    t = Path(target).resolve()
    if t == anchor or anchor in t.parents:
        raise RuntimeError(
            "refusing to write %s into the pinned legacy anchor %s — it is a frozen "
            "dataset constant, not an output dir. Solve into a scratch dir; promoting "
            "a new anchor is an explicit copy + LEGACY_EXPECTED_ID bump "
            "(set DT_REWRITE_LEGACY_ANCHOR=1 for that copy)." % (what, anchor))

def _certified_sessions() -> list[str]:
    """Directory names of the certified empty-board sets, in average order.

    The names live in data/certified/sessions.txt, beside the photos. That tree is not
    part of the public source. A missing manifest is the same as missing photos.
    """
    manifest = CERTIFIED / "sessions.txt"
    if not manifest.is_file():
        return []
    return [ln.strip() for ln in manifest.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]


SESSIONS = _certified_sessions()


def _load_rgb(path: Path) -> np.ndarray:
    """A dev-time certified WebP as RGB. PIL is imported here, not at module load: wires/rings/
    junctions import this module on the rig's calibration path and must not need it."""
    from PIL import Image
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.uint8)


def averaged_empty_board(cam: int) -> np.ndarray:
    """Mean of the 3 near-identical empty-board references for one camera (uint8 RGB)."""
    imgs = [
        _load_rgb(CERTIFIED / s / "empty-board" / f"cam{cam}.webp").astype(np.float32)
        for s in SESSIONS
    ]
    return np.clip(np.mean(imgs, axis=0), 0, 255).astype(np.uint8)


def load_anchors() -> list[dict]:
    """All certified single+multi dart labels with per-camera centroids and the empty ref path."""
    out = []
    for s in SESSIONS:
        for d in sorted((CERTIFIED / s).glob("[0-9]*_*")):
            label = json.loads((d / "label.json").read_text())
            centroids = [pc.get("centroid") for pc in label["gate"]["per_camera"]]
            out.append({
                "session": s,
                "id": label["id"],
                "score": label["score"],
                "multi": label.get("multi", False),
                "centroids": centroids,  # [[x,y] or None] per cam0..2
                "dir": str(d),
            })
    return out


def save_overlay(cam: int, name: str, img_bgr_or_rgb: np.ndarray, is_bgr: bool = False,
                 root: str | Path | None = None) -> Path | None:
    """Write a stage debug overlay under `root`. Defaults to CALIB_OUT
    (data/calibration_out/, gitignored scratch) for the offline tooling run from the repo —
    never the pinned data/calibration/ anchor.

    `root` matters on an installed rig: CALIB_OUT is derived from __file__, so under the deb it
    resolves inside the package tree (/opt/ocd-core/data/calibration_out), which is not the
    rig's data dir and need not be writable. Writing there used to raise on the first line of the
    solve and fail every camera's calibration. An overlay is a debug artifact — it never gets to
    do that again: if it cannot be written, say so and carry on.
    """
    _refuse_anchor_write(Path(root or CALIB_OUT), "overlay %r" % name)
    out_dir = Path(root or CALIB_OUT) / f"cam{cam}" / "overlays"
    p = out_dir / f"{name}.png"
    arr = img_bgr_or_rgb if is_bgr else cv2.cvtColor(img_bgr_or_rgb, cv2.COLOR_RGB2BGR)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(p), arr)
    except OSError as e:
        print(f"[calibration] cam{cam}: debug overlay {name!r} not written ({e})", flush=True)
        return None
    return p
