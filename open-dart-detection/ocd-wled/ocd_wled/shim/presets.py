"""presets.json: WLED presets plus the shim's reserved `config` block (zones, brightness)."""
import json
import os
import time
from typing import Any

PRESETS_FILE = "/var/lib/ocd-wled-shim/presets.json"
MAX_PRESETS = 250
MAX_NAME = 64


def preset_count(data: dict) -> int:
    return sum(1 for key in data if str(key).isdigit())


def preset_ok(value: object) -> bool:
    """True when a stored or uploaded preset can be applied as a live state."""
    if not isinstance(value, dict):
        return False
    name = value.get("n")
    if name is not None and (not isinstance(name, str) or len(name) > MAX_NAME):
        return False
    if "player_color" in value:
        colour = value["player_color"]
        if not isinstance(colour, list) or len(colour) not in (3, 4):
            return False
        if not all(isinstance(ch, int) and not isinstance(ch, bool) and 0 <= ch <= 255
                   for ch in colour):
            return False
    if "seg" in value:
        segs = value["seg"]
        if not isinstance(segs, list) or not all(isinstance(item, dict) for item in segs):
            return False
    return True


class PresetStore:
    """The file and its dict. `data` is the live dict the shim reads and mutates."""

    def __init__(self, path: str = PRESETS_FILE):
        self.path = path
        self.writable = True
        self.data = self._load()

    def _load(self) -> dict:
        """Missing -> no presets. Unreadable -> the file is moved aside to
        presets.json.corrupt-<ts> and never overwritten: this used to return {} on ANY
        error, and the next psave wrote that {} over every preset (incl. the player
        presets darts-wled's wled.conf references)."""
        path = self.path
        if not os.path.exists(path):
            return {}
        try:
            with open(path, 'r') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError(f"top level is a {type(data).__name__}, not an object")
            return data
        except Exception as e:
            aside = f"{path}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}"
            try:
                os.replace(path, aside)
                print(f"ERROR loading presets: {e} - moved the file to {aside}; starting with no presets")
            except OSError as mv_err:
                self.writable = False
                print(f"ERROR loading presets: {e} - could not move it aside ({mv_err}); "
                      f"preset saves are DISABLED so {path} is not overwritten")
            return {}

    def save(self) -> bool:
        """Write a temp file, then rename it over the old one. False if nothing was
        written (callers must not report a save that did not happen)."""
        if not self.writable:
            print(f"Not saving presets: {self.path} could not be read at startup")
            return False
        try:
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, 'w') as f:
                json.dump(self.data, f, indent=2)
            os.replace(tmp, self.path)
            return True
        except Exception as e:
            print(f"Error saving presets: {e}")
            return False

    def merge(self, presets: dict) -> tuple[list[str], bool]:
        """Bulk POST /presets.json: merge {id: preset} and persist. Only numeric preset
        ids are written - the reserved "config" block (zones, brightness) is not a
        preset, and an unauthenticated LAN POST must not replace it. Returns the keys
        it ignored and whether the file was written."""
        ignored = []
        for key, value in presets.items():
            key = str(key)
            if not (key.isdigit() and preset_ok(value)):
                ignored.append(key)
                continue
            if key not in self.data and preset_count(self.data) >= MAX_PRESETS:
                ignored.append(key)
                continue
            self.data[key] = value
        if ignored:
            print(f"Ignored non-preset keys in presets upload: {ignored}")
        return ignored, self.save()


def status_segment_config(config: dict[str, Any]) -> dict[str, Any]:
    """The status zone's entry ({index, color, effect}) from the config block.

    Renamed from `idle_segment`: it is ocd-wled's STATUS zone, while the bridge's
    "idle" means the no-game whole-strip colour - one word for two things. Older
    presets files still say idle_segment, so both keys are read and status_segment
    wins when a file has both."""
    if "status_segment" in config:
        return config["status_segment"]
    return config.get("idle_segment", {})
