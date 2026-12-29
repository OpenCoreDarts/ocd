"""A camera ring made of numbers: any count, angles and picture size, for tests that need more
(or fewer) cameras than the recorded boards have.

Each camera is an ideal pinhole looking at the bull, hung upside down from the ring like the real ones (the
far edge of the board is at the bottom of its picture). `project` takes a point in space (board mm, z = away
from the wall), so a dart's barrel and flight land where a real camera would see them, and the board-plane
homography written to calibration.json is the exact one."""
from __future__ import annotations

import json
import math
from pathlib import Path

import cv2
import numpy as np

HW = (720, 1280)


class Camera:
    def __init__(self, azimuth_deg: float, hw=HW, radius_mm: float = 330.0, height_mm: float = 260.0,
                 shift_mm=(0.0, 0.0)):
        """`shift_mm`: how far the calibration is off on the board (a camera that was bumped)."""
        self.azimuth, self.hw = float(azimuth_deg), tuple(hw)
        a = math.radians(azimuth_deg)
        eye = np.array([radius_mm * math.cos(a), radius_mm * math.sin(a), height_mm])
        fwd = -eye / np.linalg.norm(eye)
        right = np.cross([0.0, 0.0, 1.0], fwd)
        right /= np.linalg.norm(right)
        R = np.stack([right, np.cross(fwd, right), fwd])
        f = 0.50 * hw[1]
        K = np.array([[f, 0, hw[1] / 2.0], [0, f, hw[0] / 2.0], [0, 0, 1.0]])
        self.P = K @ np.c_[R, -R @ eye]
        S = np.eye(3)
        S[:2, 2] = shift_mm
        self.H = S @ np.linalg.inv(self.P[:, [0, 1, 3]])
        self.H /= self.H[2, 2]

    def project(self, x: float, y: float, z: float = 0.0) -> np.ndarray:
        v = self.P @ np.array([x, y, z, 1.0])
        return v[:2] / v[2]


def ring(*azimuths, ids=None, hw=HW, shift=None) -> dict[int, Camera]:
    """{camera id: Camera}. `shift`: {camera id: (dx, dy) mm} for bumped cameras."""
    ids = range(len(azimuths)) if ids is None else ids
    return {c: Camera(a, hw=hw, shift_mm=(shift or {}).get(c, (0.0, 0.0))) for c, a in zip(ids, azimuths)}


def write_calibration(root, cams: dict[int, Camera], confirmed: bool = True) -> str:
    """One calibration.json per camera, the way /calibrate leaves them."""
    for c, cam in cams.items():
        d = Path(root) / ("cam%d" % c)
        d.mkdir(parents=True, exist_ok=True)
        ori = {"k": 0, "resolved": True, **({"source": "confirmed"} if confirmed else {})}
        (d / "calibration.json").write_text(json.dumps(
            {"homography": cam.H.tolist(), "orientation": ori, "reproj_error_mm": 0.0,
             "wires": {"n_detected": 20, "n_interpolated": 0}}))
    return str(root)


def _board(cam: Camera) -> np.ndarray:
    """An empty board: dark and light beds, wires, a dark room around it."""
    from calibration.board_model import (DOUBLE_INNER_MM, DOUBLE_OUTER_MM, INNER_BULL_MM, OUTER_BULL_MM,
                                         TRIPLE_INNER_MM, TRIPLE_OUTER_MM)
    h, w = cam.hw
    img = np.full((h, w, 3), 12, np.uint8)
    rings = [(DOUBLE_OUTER_MM + 55, (18, 18, 18), (18, 18, 18)), (DOUBLE_OUTER_MM, (60, 140, 20), (50, 60, 215)),
             (DOUBLE_INNER_MM, (200, 205, 205), (24, 22, 24)), (TRIPLE_OUTER_MM, (60, 140, 20), (50, 60, 215)),
             (TRIPLE_INNER_MM, (200, 205, 205), (24, 22, 24))]
    for r, a, b in rings:
        for s in range(20):
            t = np.radians(np.linspace(81 - 18 * s, 99 - 18 * s, 10))
            poly = [(0.0, 0.0), *((r * math.cos(x), r * math.sin(x)) for x in t)]
            pts = np.array([cam.project(x, y) for x, y in poly])
            cv2.fillPoly(img, [np.round(pts * 16).astype(np.int32)], b if s % 2 == 0 else a, cv2.LINE_AA, 4)
    around = np.radians(np.arange(0, 360, 4))

    def px(pts):
        return np.round(np.array([cam.project(x, y) for x, y in pts]) * 16).astype(np.int32)
    for r, col in ((OUTER_BULL_MM, (60, 140, 20)), (INNER_BULL_MM, (50, 60, 215))):
        cv2.fillPoly(img, [px([(r * math.cos(x), r * math.sin(x)) for x in around])], col, cv2.LINE_AA, 4)
    wire = (190, 190, 190)
    for r in (DOUBLE_OUTER_MM, DOUBLE_INNER_MM, TRIPLE_OUTER_MM, TRIPLE_INNER_MM, OUTER_BULL_MM, INNER_BULL_MM):
        cv2.polylines(img, [px([(r * math.cos(x), r * math.sin(x)) for x in around])], True, wire, 1, cv2.LINE_AA, 4)
    for s in range(20):
        t = math.radians(81 - 18 * s)
        a, b = px([(r * math.cos(t), r * math.sin(t)) for r in (OUTER_BULL_MM, DOUBLE_OUTER_MM + 6)])
        cv2.line(img, a.tolist(), b.tolist(), wire, 1, cv2.LINE_AA, 4)
    return img


def _draw_dart(img, cam: Camera, tip) -> None:
    x, y = tip
    scale = cam.hw[1] / 1280.0
    lean = np.array([0.0, 12.0, 0.0]) / 150.0            # darts hang a little

    def at(z):
        return cam.project(x + lean[0] * z, y + lean[1] * z, z)
    for z0, z1, thick, col in ((0, 26, 3, (165, 160, 165)), (26, 76, 11, (70, 68, 72)), (76, 122, 6, (60, 110, 235))):
        cv2.line(img, *(tuple(int(v) for v in np.round(at(z) * 16)) for z in (z0, z1)), col,
                 max(1, int(round(thick * scale))), cv2.LINE_AA, 4)
    for z in np.arange(28.0, 75.0, 2.4):                 # the ribs of the barrel
        q = at(z)
        r = 5.0 * scale * (at(z + 1.0) - q)[::-1] * (1, -1) / max(1e-6, float(np.linalg.norm(at(z + 1.0) - q)))
        cv2.line(img, np.round((q - r) * 16).astype(int).tolist(), np.round((q + r) * 16).astype(int).tolist(),
                 (125, 122, 126), 1, cv2.LINE_AA, 4)
    a, b = at(118.0), at(155.0)
    n = np.array([-(b - a)[1], (b - a)[0]])
    n = n / max(1e-6, float(np.linalg.norm(n))) * 26.0 * scale
    cv2.fillPoly(img, [np.round(np.array([a, b + n, b - n]) * 16).astype(np.int32)], (70, 90, 240), cv2.LINE_AA, 4)


def _camera_noise(rng, img, grain) -> np.ndarray:
    """Sisal grain (the same in every picture of one camera) and sensor noise (new in every picture)."""
    out = img.astype(np.float32) * grain + rng.normal(0.0, 3.0, img.shape).astype(np.float32)
    return np.clip(cv2.GaussianBlur(out, (3, 3), 0.6), 0, 255).astype(np.uint8)


def pictures(cams: dict[int, Camera], tips=(), hidden=()) -> dict[int, np.ndarray]:
    """{camera id: BGR picture} of the board with a dart at each of `tips` (board mm). A camera in
    `hidden` does not see the last dart (another dart stands in front of it)."""
    out = {}
    for c, cam in cams.items():
        fixed = np.random.default_rng(100 + c)
        grain = 0.8 + cv2.GaussianBlur(fixed.normal(0.0, 0.25, cam.hw).astype(np.float32), (3, 3), 0.8)[..., None]
        img = _board(cam)
        for i, tip in enumerate(tips):
            if c in hidden and i == len(tips) - 1:
                continue
            _draw_dart(img, cam, tip)
        out[c] = _camera_noise(np.random.default_rng(1000 * (len(tips) + 1) + c), img, grain)
    return out
