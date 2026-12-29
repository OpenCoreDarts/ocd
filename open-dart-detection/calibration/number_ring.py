"""Which field is the 20? Read from the printed numbers, the whole ring at once.

The solver knows where the board is, not how it is turned: every field looks like its neighbours. The numbers around
it say so. A single number is hard to read from the side, but their order never changes, so all twenty are compared
with the board at each possible turn, and the turn that fits best wins. Numbers a camera sees badly are made up for by
the others.

The ring is unrolled into a flat strip (one field after the other, outer edge on top) and compared with drawn number
shapes: thin and thick strokes, small and large, and the lower numbers both ways up, since most rings print them
upside down seen from the bull. The colours halve the choice, the 20 is a black bed.

A quick look at half the size is enough for almost every camera. Only when it leaves a doubt comes the close one, which
takes a small computer some seconds.
"""
from __future__ import annotations

from functools import lru_cache
from typing import NamedTuple, Optional

import cv2
import numpy as np

from calibration.board_model import SECTOR_ORDER

RING_MM = (174.0, 240.0)        # from just outside the double wire to beyond the outermost numbers
HEIGHTS_MM = (14.0, 17.0, 20.0, 24.0)
MIN_IN_VIEW = 0.85              # of a field's part of the strip, else the field counts for nothing
MIN_FIELDS = 8
SURE = 0.45                     # how far the best turn has to be ahead of the next one: spoiled pictures read wrong stay below 0.36
_LOWER = frozenset((10, 15, 2, 17, 3, 19, 7, 16))       # printed upside down on most rings


class Look(NamedTuple):
    px_per_mm: float
    cell: int           # one field's width in the strip, at the numbers
    pad: int            # a number may lean this far into the next field
    strokes_mm: tuple


CLOSE = Look(1.6, 100, 14, (0.9, 1.7, 3.0))
QUICK = Look(0.8, 50, 7, (1.2, 3.0))        # half of CLOSE, thin and middle strokes are the same there


class Read(NamedTuple):
    k: int              # the turn that puts the 20 on top, as frames.apply_rotation takes it
    margin: float       # how far ahead of the next best turn
    sure: bool


# ---- the number shapes ------------------------------------------------------------------------------
# Drawn from strokes, not with cv2.putText: its letters look different from one OpenCV version to the next.

def _arc(cx, cy, rx, ry, a0, a1):
    a = np.radians(np.linspace(a0, a1, 24))
    return np.c_[cx + rx * np.cos(a), cy + ry * np.sin(a)]


_SIX = [np.r_[_arc(0.52, 0.66, 0.52, 0.66, -92, -178), [[0.0, 0.68]]], _arc(0.30, 0.68, 0.30, 0.32, 0, 360)]
_DIGITS = {                     # x to the right, y down, one digit is 1 high
    "0": [_arc(0.30, 0.50, 0.30, 0.50, 0, 360)],
    "1": [np.array([[0.02, 0.24], [0.26, 0.0], [0.26, 1.0]])],
    "2": [np.r_[_arc(0.30, 0.30, 0.29, 0.30, -180, 35), [[0.0, 1.0], [0.60, 1.0]]]],
    "3": [_arc(0.28, 0.26, 0.26, 0.26, -160, 90), _arc(0.28, 0.75, 0.30, 0.25, -90, 160)],
    "4": [np.array([[0.46, 1.0], [0.46, 0.0], [0.0, 0.70], [0.64, 0.70]])],
    "5": [np.r_[[[0.55, 0.0], [0.10, 0.0], [0.05, 0.46]], _arc(0.27, 0.68, 0.31, 0.32, -130, 150)]],
    "6": _SIX,
    "7": [np.array([[0.0, 0.0], [0.60, 0.0], [0.20, 1.0]])],
    "8": [_arc(0.30, 0.25, 0.25, 0.25, 0, 360), _arc(0.30, 0.74, 0.30, 0.26, 0, 360)],
    "9": [np.array([0.60, 1.0]) - s for s in _SIX],
}
_WIDTH = {"1": 0.28}


def _shape(number: int, height_mm: float, stroke_mm: float, px_per_mm: float) -> np.ndarray:
    h, thick = height_mm * px_per_mm, max(1, round(stroke_mm * px_per_mm))
    edge, digits = thick / 2 + 1.875 * px_per_mm, str(number)
    width = sum(_WIDTH.get(d, 0.6) for d in digits) + 0.22 * (len(digits) - 1)
    img = np.zeros((round(h + 2 * edge), round(width * h + 2 * edge)), np.uint8)
    x = 0.0
    for d in digits:
        for line in _DIGITS[d]:
            pts = np.round(((line + (x, 0.0)) * h + edge) * 16).astype(np.int32)
            cv2.polylines(img, [pts], False, 255, thick, cv2.LINE_AA, 4)
        x += _WIDTH.get(d, 0.6) + 0.22
    return cv2.GaussianBlur(img, (0, 0), 0.75 * px_per_mm).astype(np.float32)


@lru_cache(maxsize=2)
def _shapes(look: Look) -> list:
    """Per size and stroke: for each place in the number order (the number upright, the number upside down)."""
    out = []
    for height in HEIGHTS_MM:
        for stroke in look.strokes_mm:
            row = []
            for n in SECTOR_ORDER:
                up = _shape(n, height, stroke, look.px_per_mm)
                row.append((up, cv2.rotate(up, cv2.ROTATE_180) if n in _LOWER else None))
            out.append(row)
    return out


# ---- the picture ------------------------------------------------------------------------------------

def _to_px(H_inv, x, y):
    p = np.stack([x, y, np.ones_like(x)], -1) @ H_inv.T
    return (p[..., 0] / p[..., 2]).astype(np.float32), (p[..., 1] / p[..., 2]).astype(np.float32)


def _strip(grey, H_inv):
    """The number ring laid out flat at CLOSE's size, and which of its pixels the camera really sees."""
    cell, pad = CLOSE.cell, CLOSE.pad
    a = np.deg2rad(90.0 - (np.arange(-pad, 20 * cell + pad) + 0.5 - cell / 2) * 18.0 / cell)
    r = np.linspace(RING_MM[1], RING_MM[0], round((RING_MM[1] - RING_MM[0]) * CLOSE.px_per_mm))
    A, R = np.meshgrid(a, r)
    u, v = _to_px(H_inv, R * np.cos(A), R * np.sin(A))
    seen = (u > 1) & (v > 1) & (u < grey.shape[1] - 2) & (v < grey.shape[0] - 2)
    s = cv2.remap(grey, u, v, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
    return cv2.GaussianBlur(s, (0, 0), 1.0), seen


def _for_look(strip, seen, look):
    """The strip at the look's size, in one light for the whole ring: what counts is how much a stroke stands out from
    its surroundings."""
    if look is QUICK:
        strip, seen = cv2.resize(strip, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA), seen[::2, ::2]
    d = strip - cv2.GaussianBlur(strip, (0, 0), 10 * look.px_per_mm)
    return np.clip(d / (np.sqrt(cv2.GaussianBlur(d * d, (0, 0), 15 * look.px_per_mm)) + 4), -1, 3), seen


def _first_is_black(grey, H_inv) -> bool:
    """Is field 0 of the strip a black one? Every second field is."""
    a = np.deg2rad(90.0 - 18.0 * np.arange(20))[:, None]
    r = np.array([60.0, 75.0, 125.0, 140.0, 150.0])[None, :]
    u, v = _to_px(H_inv, r * np.cos(a), r * np.sin(a))
    light = cv2.remap(grey, u, v, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(float).mean(1)
    return bool(light[0::2].mean() < light[1::2].mean())


def _fits(strip, seen, first_black, look) -> tuple[np.ndarray, int]:
    """[size and stroke, field, place in the number order, way up] -> how well that number fits there; and how many
    fields the camera sees. Only numbers of the field's own colour are tried."""
    shapes = _shapes(look)
    out = np.full((len(shapes), 20, 20, 2), np.nan, np.float32)
    n = 0
    for i in range(20):
        cut = np.s_[:, i * look.cell:(i + 1) * look.cell + 2 * look.pad]
        if seen[cut].mean() < MIN_IN_VIEW:
            continue
        n += 1
        cell = strip[cut]
        for v, row in enumerate(shapes):
            for place in range((i + (0 if first_black else 1)) % 2, 20, 2):
                up, down = row[place]
                out[v, i, place, 0] = cv2.matchTemplate(cell, up, cv2.TM_CCOEFF_NORMED).max()
                out[v, i, place, 1] = (out[v, i, place, 0] if down is None else
                                       cv2.matchTemplate(cell, down, cv2.TM_CCOEFF_NORMED).max())
    return out, n


def _look(strip, seen, first_black, look) -> Optional[Read]:
    fits, n = _fits(*_for_look(strip, seen, look), first_black, look)
    if n < MIN_FIELDS:
        return None
    # in each field: how much better a number fits than the others would
    fields = [i for i in range(20) if np.isfinite(fits[0, i]).any()]
    f = fits[:, fields]
    f = (f - np.nanmean(f, 2, keepdims=True)) / (np.nanstd(f, 2, keepdims=True) + 1e-3)
    turns = range(0 if first_black else 1, 20, 2)
    score = np.array([[f[:, range(len(fields)), [(i + t) % 20 for i in fields], way].mean(1) for way in (0, 1)]
                      for t in turns])                                      # [turn, way up, size and stroke]
    best = np.unravel_index(int(score.argmax()), score.shape)
    ranked = np.sort(score[:, best[1], best[2]])[::-1]
    margin = float(ranked[0] - ranked[1])
    return Read((20 - turns[int(best[0])]) % 20, round(margin, 3), margin >= SURE)


def read_turn(bgr, H) -> Optional[Read]:
    """The turn of the board in an empty-board picture. H: picture -> board mm, right in everything but the turn.
    None when too little of the ring is in the picture."""
    grey = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    try:
        H_inv = np.linalg.inv(np.asarray(H, float).reshape(3, 3))
    except (np.linalg.LinAlgError, ValueError):
        return None
    if grey.std() < 2.0:
        return None
    ring = (*_strip(grey, H_inv), _first_is_black(grey, H_inv))
    read = _look(*ring, QUICK)
    return read if read is None or read.sure else _look(*ring, CLOSE)
