"""Which model this board runs: follow the promoted stable head, or pin one version by name.

Lives next to players.json / highscores.json on --out-dir, for the same reason they do: it is a
choice the player made on this board and it has to survive a restart and a deb upgrade. The deb
never writes to the data dir.

Not to be confused with DT_MODEL_PIN. That env flag is a HARD LOCK set in the rig's config file —
it freezes whatever weights are installed and outranks anything here, so a field A/B cannot be
ended by whoever happens to walk up to the board. This file is the soft, in-app preference.
"""
from __future__ import annotations

import json
import os

from trainer.model_version import version_ok

STABLE = "stable"
MANUAL = "manual"


class ModelPref:
    def __init__(self, out_dir: str):
        self.path = os.path.join(out_dir, "model_pref.json")
        self.mode = STABLE
        self.version = ""
        try:
            row = json.loads(open(self.path).read())
            # An unknown mode from a newer build (or a hand-edited file) must not brick model
            # updates on a downgrade — fall back to following stable, which is always safe.
            # A version later goes into a URL and a filename. One that is not a
            # registry id is ignored, the same as an unknown mode.
            ver = row.get("version")
            if row.get("mode") == MANUAL and version_ok(ver):
                self.mode, self.version = MANUAL, ver
        except (OSError, ValueError, AttributeError):
            pass

    def set(self, mode: str, version: str = "") -> None:
        """Manual with no version is meaningless — there is nothing to pin to — so it degrades to
        following stable rather than leaving the rig chasing an empty string forever."""
        version = str(version or "")
        if mode == MANUAL and version_ok(version):
            self.mode, self.version = MANUAL, version
        else:
            self.mode, self.version = STABLE, ""
        try:
            open(self.path, "w").write(json.dumps({"mode": self.mode, "version": self.version}))
        except OSError:
            pass                            # a read-only data dir must not take the game down

    def as_dict(self) -> dict:
        return {"mode": self.mode, "version": self.version}
