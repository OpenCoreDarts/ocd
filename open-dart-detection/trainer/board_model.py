"""Which model file this board scores with, and when it may be loaded.

A model is built on the board's calibration, so a board without one starts by tapping. The first calibration
brings the model in at once (`context.first_calibration`), without a restart.
"""
from __future__ import annotations

import hashlib
import json
import os

from calibration.frames import DEFAULT_CAMS
from trainer.model_sync import load_model
from trainer.throw_source import CalibratedCameras, ModelThrowSource


def bundled_model_version(weights_path: str) -> str:
    """The registry version of the model shipped in the deb, from the MODEL.json that
    packaging writes beside it. "unknown" unless the file says the model IS the central stable head
    with that sha256: a build that fell back to the repo pin has no registry version, and a throw
    must never be stamped with a version it was not scored by — unknown is kept apart by training,
    a wrong stamp is trained on silently."""
    try:
        with open(os.path.join(os.path.dirname(weights_path), "MODEL.json")) as f:
            meta = json.load(f)
        with open(weights_path, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
    except (OSError, ValueError):
        return "unknown"
    if meta.get("source") != "central stable head" or meta.get("sha256") != digest:
        return "unknown"
    return str(meta.get("version") or "unknown")


class BoardModel:
    def __init__(self, cal_dir: str, packaged: str, downloaded: str, calibrated: bool, cams=DEFAULT_CAMS):
        self.cal_dir = cal_dir
        self.cams = tuple(cams)
        self.packaged = packaged            # the model in the package ("" = this board only takes taps)
        self.downloaded = downloaded        # where a newer one from the registry is kept
        # False until a calibration was accepted: only then are there files for every camera.
        self.calibrated = calibrated

    @property
    def follows_registry(self) -> bool:
        """The registry's models take the pictures of cameras 0, 1 and 2, no more and no fewer. A board with
        other cameras never runs one, so it must not fetch one either: its darts would carry that name."""
        return self.cams == DEFAULT_CAMS

    def source(self, path: str) -> ModelThrowSource:
        """The model at `path` on this board's calibration."""
        if not self.calibrated:
            raise RuntimeError("this board has no calibration yet")
        return ModelThrowSource(path, cal_dir=self.cal_dir)

    def _path(self) -> str:
        return self.downloaded if self.downloaded and os.path.exists(self.downloaded) else self.packaged

    def installed(self) -> tuple[ModelThrowSource | CalibratedCameras, str] | None:
        """The installed model and its version. None: there is no model file on this board."""
        if self.packaged and not self.follows_registry:
            return CalibratedCameras(self.cal_dir, self.cams), "unknown"
        path = self._path()
        if not path or not os.path.exists(path):
            return None
        # A download may replace the file while it is read. Only a version that was there before and after is the
        # version of what was loaded; a wrong stamp is worse than none.
        version = "unknown"
        for _ in range(2):
            before = _version_beside(path)
            source, used = load_model(self.source, path, self.packaged)
            if used == self.packaged:
                # it came with the package, which says which registry version it is
                return source, bundled_model_version(used)
            if _version_beside(path) == before:
                version = before
                break
        return source, version


def _version_beside(path: str) -> str:
    try:
        with open(path + ".version") as f:
            return f.read().strip() or "unknown"
    except OSError:
        return "unknown"
