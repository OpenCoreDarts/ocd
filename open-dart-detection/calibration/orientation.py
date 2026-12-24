"""Stage 4: resolve which spoke is 20 by OCR'ing the printed number ring.
Pipeline: warp image to a top-down board view via the up-to-rotation homography, crop each of
the 20 number cells, rotate each to upright (dartboard numbers are radial), tesseract them,
then find the cyclic rotation k that best matches the canonical SECTOR_ORDER. Degrades
gracefully: if too few confident reads, returns k=0 with low confidence and 'resolved=False'."""
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

from calibration.board_model import SECTOR_ORDER
from calibration.frames import apply_rotation  # de-duped impl (and _rot3) lives in frames.py; re-export keeps all callers unchanged

NUMBER_RING_MM = 190.0  # printed numbers sit just outside the double ring


def _ocr_digit(patch_bgr: np.ndarray) -> str:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "n.png"
        cv2.imwrite(str(p), patch_bgr)
        try:
            out = subprocess.run(
                ["tesseract", str(p), "stdout", "--psm", "8",
                 "-c", "tessedit_char_whitelist=0123456789"],
                capture_output=True, text=True, timeout=10,
            ).stdout.strip()
        except Exception:
            return ""
    return "".join(ch for ch in out if ch.isdigit())


def read_number_ring(img_rgb: np.ndarray, H_px_to_mm: np.ndarray) -> dict:
    """Return {slot_index: int_read} for slots where OCR produced a valid 1..20 number.
    slot_index i corresponds to the sector centred at board angle 90 - i*18 deg."""
    H_mm_to_px = np.linalg.inv(H_px_to_mm)
    reads = {}
    for i in range(20):
        ang = np.deg2rad(90.0 - i * 18.0)  # sector-center board angle
        cx, cy = NUMBER_RING_MM * np.cos(ang), NUMBER_RING_MM * np.sin(ang)
        size_mm, n = 36.0, 64
        us, vs = np.meshgrid(np.linspace(-size_mm, size_mm, n), np.linspace(size_mm, -size_mm, n))
        rot = -(90.0 - i * 18.0) + 90.0
        rr = np.deg2rad(rot)
        ru = us * np.cos(rr) - vs * np.sin(rr) + cx
        rv = us * np.sin(rr) + vs * np.cos(rr) + cy
        board_pts = np.c_[ru.ravel(), rv.ravel(), np.ones(ru.size)]
        img_pts = (H_mm_to_px @ board_pts.T).T
        img_pts = img_pts[:, :2] / img_pts[:, 2:3]
        mapx = img_pts[:, 0].reshape(n, n).astype(np.float32)
        mapy = img_pts[:, 1].reshape(n, n).astype(np.float32)
        patch = cv2.remap(cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR), mapx, mapy, cv2.INTER_LINEAR)
        patch = cv2.resize(patch, (128, 128))
        txt = _ocr_digit(patch)
        if txt:
            v = int(txt)
            if 1 <= v <= 20:
                reads[i] = v
    return reads


def best_rotation_for_reads(reads: dict):
    """Find cyclic k so that slot i reads SECTOR_ORDER[(i+k) % 20]. Returns (k, confidence)."""
    if not reads:
        return 0, 0.0
    best_k, best_hits = 0, -1
    for k in range(20):
        hits = sum(1 for slot, val in reads.items() if SECTOR_ORDER[(slot + k) % 20] == val)
        if hits > best_hits:
            best_k, best_hits = k, hits
    return best_k, best_hits / max(1, len(reads))


def sector_label_points(H_px_to_mm: np.ndarray, radius_mm: float = 150.0) -> dict:
    """Image-space (x, y) of each of the 20 sector CENTERS (slot i centred at board angle
    90 - i*18 deg), via the inverse homography. Used to annotate the frame for a VLM read."""
    Hinv = np.linalg.inv(H_px_to_mm)
    pts = {}
    for i in range(20):
        a = np.deg2rad(90.0 - i * 18.0)
        ip = Hinv @ np.array([radius_mm * np.cos(a), radius_mm * np.sin(a), 1.0])
        pts[i] = (float(ip[0] / ip[2]), float(ip[1] / ip[2]))
    return pts


def annotate_sectors(img_rgb: np.ndarray, H_px_to_mm: np.ndarray) -> np.ndarray:
    """Draw the 20 sector-slot indices (0..19) on the frame at the sector centres, so a vision model
    can be asked "report the dartboard number printed in each labelled slot" — the labels tie its
    reads back to slot indices regardless of the camera's oblique angle."""
    import cv2
    vis = img_rgb.copy()
    for i, (x, y) in sector_label_points(H_px_to_mm).items():
        cv2.putText(vis, str(i), (int(x) - 9, int(y) + 7), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                    (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(vis, str(i), (int(x) - 9, int(y) + 7), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                    (255, 255, 0), 2, cv2.LINE_AA)
    return vis


def _number_patch(img_bgr: np.ndarray, H_mm_to_px: np.ndarray, i: int, r_lo: float = 172.0,
                  r_hi: float = 226.0, half_w_mm: float = 17.0, out_w: int = 104,
                  out_h: int = 150) -> np.ndarray:
    """Frontal, UPRIGHT strip of the number-ring region for slot i (sector angle 90 - i*18), spanning
    radially r_lo..r_hi (outer at top so the digit is upright) and narrow tangentially. The radial span
    captures the printed number despite radius/calibration uncertainty; warping to a fixed strip makes
    it frontal + upscaled regardless of the camera's oblique angle."""
    ar = np.deg2rad(90.0 - i * 18.0)
    ur = np.array([np.cos(ar), np.sin(ar)])               # radial outward = number 'up'
    ut = np.array([-np.sin(ar), np.cos(ar)])              # tangential = number 'right'
    n_h, n_w = 150, 108
    us = np.linspace(-half_w_mm, half_w_mm, n_w)
    rs = np.linspace(r_hi, r_lo, n_h)                     # top row = outer radius -> upright
    uu, rr = np.meshgrid(us, rs)
    x = rr * ur[0] + uu * ut[0]
    y = rr * ur[1] + uu * ut[1]
    board = np.c_[x.ravel(), y.ravel(), np.ones(x.size)]
    ip = (H_mm_to_px @ board.T).T
    ip = ip[:, :2] / ip[:, 2:3]
    mapx = ip[:, 0].reshape(n_h, n_w).astype(np.float32)
    mapy = ip[:, 1].reshape(n_h, n_w).astype(np.float32)
    patch = cv2.remap(img_bgr, mapx, mapy, cv2.INTER_LINEAR)
    return cv2.resize(patch, (out_w, out_h))


def number_crops_montage(img_bgr: np.ndarray, H_px_to_mm: np.ndarray, cols: int = 5, pad: int = 8,
                         label_h: int = 24, out_w: int = 104, out_h: int = 150) -> np.ndarray:
    """Assemble the 20 per-sector number strips (frontal + upright, upscaled) into ONE labelled montage
    for a VLM to read. This defeats the two failure modes of reading the whole board: (1) no dartboard
    context -> the model can't recite the canonical layout from prior; (2) each faint oblique number is
    warped frontal + upscaled -> legible. Cell i carries slot index i; the VLM returns {slot: number}."""
    H_mm_to_px = np.linalg.inv(np.asarray(H_px_to_mm, float).reshape(3, 3))
    rows = (20 + cols - 1) // cols
    cell_w, cell_h = out_w + 2 * pad, out_h + label_h + pad
    mont = np.full((rows * cell_h, cols * cell_w, 3), 30, np.uint8)
    for i in range(20):
        patch = _number_patch(img_bgr, H_mm_to_px, i, out_w=out_w, out_h=out_h)
        r, c = divmod(i, cols)
        y0, x0 = r * cell_h, c * cell_w
        cv2.putText(mont, str(i), (x0 + pad, y0 + label_h - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                    (0, 255, 255), 2, cv2.LINE_AA)
        mont[y0 + label_h:y0 + label_h + out_h, x0 + pad:x0 + pad + out_w] = patch
    return mont


def propose_k(reads: dict):
    """reads = {slot_index: dartboard_number}; returns (k, confidence). The orientation k aligns the
    board so canonical-top is the 20.

    THE seam every number-ring reader goes through — tesseract OCR (resolve_orientation below), a
    VLM read (trainer/routes/calibrate.py) and manual entry. Kept as its own name rather than an
    alias so callers name the step ("propose an orientation from reads"), not the solver that
    implements it today (best_rotation_for_reads)."""
    return best_rotation_for_reads(reads)


def resolve_orientation(img_rgb: np.ndarray, H_px_to_mm: np.ndarray, min_reads: int = 3):
    """Return (H_final, k, confidence, resolved_bool)."""
    reads = read_number_ring(img_rgb, H_px_to_mm)
    k, conf = propose_k(reads)
    resolved = len(reads) >= min_reads and conf >= 0.6
    H_final = apply_rotation(H_px_to_mm, k) if resolved else H_px_to_mm
    return H_final, k, conf, resolved
