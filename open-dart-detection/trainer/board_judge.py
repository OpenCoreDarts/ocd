"""Board judge.

"Is the board empty?" against the NEAREST of the last K confirmed-empty references, counting changed pixels only
inside the playing area (r <= R_PLAY_MM through each camera's calibration). Offline on the newest 60 sessions per rig,
an empty board read "not empty" 39.9 % of the time against the single empty anchor, and 0.25 % this way;
darts read empty 0.06 % -> 0.18 %.

Same reduction as monitor.board_change (320x180 gray, |diff| > 25, 3x3 elliptic open), so its numbers live on the
same scale as _EMPTY_THRESH / _THROW_THRESH. DT_BOARD_JUDGE: 0 off, 1 shadow (default: no settle verdict; its empty
reading lets a dirty pull skip the confirm wait, DT_PULL_JUDGE_EMPTY), 2 decides.
"""
from __future__ import annotations

from collections import deque
from typing import TypedDict

import cv2
import numpy as np

SIZE = (320, 180)
DELTA = 25
R_PLAY_MM = 175.0
_KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
TRUSTED_FEEDS = ("game_new", "confirmed_refresh", "offset_heal", "seat", "service_resume", "review_clear")


def _reduce(frames: dict) -> dict:
    return {c: cv2.cvtColor(cv2.resize(f, SIZE), cv2.COLOR_BGR2GRAY) for c, f in frames.items()}


def play_mask(H, spec=None, frame_wh=(1280, 720)) -> np.ndarray:
    """1 where the 320x180 pixel's centre in the camera's own picture (`frame_wh`) maps inside
    r <= R_PLAY_MM on the board."""
    ys, xs = np.mgrid[0:SIZE[1], 0:SIZE[0]]
    fx, fy = frame_wh[0] / SIZE[0], frame_wh[1] / SIZE[1]
    px = np.column_stack([xs.ravel() * fx + fx / 2.0, ys.ravel() * fy + fy / 2.0])
    if spec is not None:
        from calibration.undistort import undistort_points
        px = undistort_points(px, spec)
    v = np.column_stack([px, np.ones(len(px))]) @ np.asarray(H, float).reshape(3, 3).T
    with np.errstate(divide="ignore", invalid="ignore"):
        mm = v[:, :2] / v[:, 2:3]
    r = np.hypot(mm[:, 0], mm[:, 1])
    return (np.isfinite(r) & (r <= R_PLAY_MM)).reshape(SIZE[1], SIZE[0]).astype(np.uint8)


class JudgeStats(TypedDict):
    """The judge's counters on /status (board_judge in game_view)."""
    level: int
    bank: int           # empty references held
    fed: int
    refused: int        # feeds that did not read empty themselves
    verdicts: int
    disagree: int
    pairs: dict[str, int]   # "today->judge" verdict pairs


class BoardJudge:
    def __init__(self, level: int = 1, k: int = 15, geometry_fn=None, empty_thresh: int | None = None):
        self.level = int(level or 0)
        self.bank: deque = deque(maxlen=max(1, int(k)))
        self._geometry_fn = geometry_fn
        self._masks = None
        self._mask_key = None
        self._cal = None
        if empty_thresh is None:
            from trainer import params
            empty_thresh = params._EMPTY_THRESH
        self.empty_thresh = int(empty_thresh)
        self.stats: JudgeStats = {"level": self.level, "bank": 0, "fed": 0, "refused": 0, "verdicts": 0,
                                  "disagree": 0, "pairs": {}}

    @property
    def enabled(self) -> bool:
        return self.level >= 1

    def set_cal(self, cal_key) -> None:
        if cal_key != self._cal:
            self._cal = cal_key
            self.bank.clear()
            self._masks, self._mask_key = None, None
            self.stats["bank"] = 0

    def masks(self, frames: dict):
        if self._geometry_fn is None:
            return None
        try:
            g = self._geometry_fn()
        except Exception:
            g = None
        if not g:
            return None
        Hc, Ud = g[0], g[1]
        sizes = {c: (f.shape[1], f.shape[0]) for c, f in frames.items()}
        key = tuple((id(Hc[c]), sizes.get(c)) for c in sorted(Hc))
        if self._masks is None or key != self._mask_key:
            self._masks = {c: play_mask(Hc[c], (Ud or {}).get(c), sizes.get(c, (1280, 720))) for c in Hc}
            self._mask_key = key
        return self._masks

    def _count(self, a: dict, b: dict, masks: dict) -> dict:
        out = {}
        for c in sorted(set(a) & set(b) & set(masks)):
            m = (cv2.absdiff(a[c], b[c]) > DELTA).astype(np.uint8)
            m = cv2.morphologyEx(m, cv2.MORPH_OPEN, _KERNEL) & masks[c]
            out[c] = int(m.sum())
        return out

    def _nearest(self, red: dict, masks: dict):
        best = None
        for ref in self.bank:
            cams = self._count(red, ref, masks)
            if not cams:
                continue
            score = max(cams.values())
            if best is None or score < best[0]:
                best = (score, ref, cams)
        return best

    def empty_change(self, frames: dict) -> int | None:
        """MAX over cameras of the masked change vs the nearest bank reference; None when it cannot judge."""
        if not self.enabled or not frames or not self.bank:
            return None
        masks = self.masks(frames)
        if masks is None:
            return None
        best = self._nearest(_reduce(frames), masks)
        return None if best is None else best[0]

    def cams(self, ev: dict, prev: dict):
        """(empty_cams, before_cams): ev and prev vs the reference NEAREST TO ev, masked. None when it cannot judge."""
        if not self.enabled or not ev or not prev or not self.bank:
            return None
        masks = self.masks(ev)
        if masks is None:
            return None
        best = self._nearest(_reduce(ev), masks)
        if best is None:
            return None
        return best[2], self._count(_reduce(prev), best[1], masks)

    def add_empty(self, frames: dict, who: str) -> bool:
        """Feed a confirmed-empty frame set. Anchor writes are trusted (their own gates ran); anything else must
        itself read empty to this judge."""
        if not self.enabled or not frames:
            return False
        if who not in TRUSTED_FEEDS and self.bank:
            e = self.empty_change(frames)
            if e is None or e >= self.empty_thresh:
                self.stats["refused"] += 1
                return False
        self.bank.append(_reduce(frames))
        self.stats["fed"] += 1
        self.stats["bank"] = len(self.bank)
        return True

    def note_verdicts(self, today: str, judge: str) -> bool:
        """Shadow bookkeeping: count the verdict pair; True when they differ."""
        self.stats["verdicts"] += 1
        key = "%s->%s" % (today, judge)
        self.stats["pairs"][key] = self.stats["pairs"].get(key, 0) + 1
        if today != judge:
            self.stats["disagree"] += 1
            return True
        return False
