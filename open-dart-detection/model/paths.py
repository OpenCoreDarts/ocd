"""Where training and serving artifacts live under a repository root.

One owner for the names under `data/` (tipnet_cache.npz, central-export/, labeled_game/, …), so a
rename or a move is one edit and every module that resolves a path agrees on it. Every function
takes the root to resolve against (default: this checkout). Callers that retarget the root pass
their own current value, so the derived paths follow that root.

Stdlib only (no torch/cv2/numpy): scripts and the board-side code can import it for free.

This module only names paths. It does not create directories, and it does not follow or rewrite
any links a checkout may have put in front of those names.
"""
from __future__ import annotations

import os

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_dir(root: str | os.PathLike | None = None) -> str:
    return os.path.join(os.fspath(root) if root is not None else REPO_ROOT, "data")


def _data(root, *parts: str) -> str:
    return os.path.join(data_dir(root), *parts)


def labeled_dir(root=None) -> str:
    """Human-tapped certified labeling sessions (the base set)."""
    return _data(root, "labeled")


def labeled_game_dir(root=None) -> str:
    """Game-captured throws reconstructed from the central export."""
    return _data(root, "labeled_game")


def game_calibrations_dir(root=None) -> str:
    """Per-calibration-id snapshots shipped alongside labeled_game."""
    return _data(root, "labeled_game", "calibrations")


def holdout_path(root=None) -> str:
    """The frozen v1 holdout record. Written once, never rewritten."""
    return _data(root, "holdout.json")


def production_cache_path(root=None) -> str:
    """The production training cache's own path, never the TIPNET_CACHE override: this is what
    `_is_production_cache` compares against, so a side cache pointed at by the env var is still a
    side cache (CONTROL allowed, UNIFORM not forced) and the production file keeps its guards."""
    return _data(root, "tipnet_cache.npz")


def cache_path(root=None) -> str:
    """The cache every reader opens. `TIPNET_CACHE=/abs/path.npz` points one process (train, export,
    report, the snapshot publisher) at a SIDE cache — the way a colinear-blob or CONTROL cache gets
    exported and published without ever touching the production file."""
    env = os.environ.get("TIPNET_CACHE", "").strip()
    if env:
        return env
    return production_cache_path(root)


def calibration_dir(root=None) -> str:
    """The pinned legacy calibration anchor. Read-only."""
    return _data(root, "calibration")


def claims_path(root=None) -> str:
    """The append-only ledger of measurement verdicts: one file per checkout, wherever a script is
    started from."""
    return _data(root, "claims.jsonl")


def central_export_dir(root=None) -> str:
    """Local mirror of the central dataset export (dataset.sqlite + blobs)."""
    return _data(root, "central-export")


def review_excluded_path(root=None) -> str:
    """Throws a review found wrong."""
    return _data(root, "review_excluded.json")


def manual_excluded_path(root=None) -> str:
    """Hand-kept exclusions (throw to why). Never regenerated. Review verdicts rewrite
    review_excluded.json and only read this file."""
    return _data(root, "manual_excluded.json")


def cal_fit_path(root=None) -> str:
    """Calibration ring-fit scores."""
    return _data(root, "cal_fit.json")


def round_fit_path(root=None) -> str:
    """Per-round ring-fit scores against each round's own reference."""
    return _data(root, "round_fit.json")


def frame_excluded_path(root=None) -> str:
    """Frame-audit exclusion list."""
    return _data(root, "frame_excluded.json")


def certified_dir(root=None) -> str:
    return _data(root, "certified")
