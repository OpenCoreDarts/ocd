"""Board-side caller settings (<out_dir>/caller.json)."""
import json
import os
from pathlib import Path

from trainer.caller.voices import DEFAULT as _DEFAULT_VOICE
from trainer.caller.voices import VOICES, valid_key

_MODES = frozenset({"off", "tablet", "pi", "both"})

_DEFAULTS = {
    "mode": "off",
    "volume": 0.8,
    "each_dart": False,
    "online": False,
    "pi_user": "",
    "voice": _DEFAULT_VOICE,
}


def _check(key: str, value) -> None:
    if key not in _DEFAULTS:
        raise ValueError("unknown caller setting %r" % key)
    if key == "mode":
        if value not in _MODES:
            raise ValueError("mode must be one of off, tablet, pi, both")
        return
    if key == "volume":
        # bool is a subclass of int; True must not pass as volume 1.
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
            raise ValueError("volume must be a number from 0 to 1")
        return
    if key == "voice":
        # a v1 voice, or any pack folder name (v2 packs are found on the board, not listed here)
        if value not in VOICES and not valid_key(value):
            raise ValueError("voice must be one of " + ", ".join(VOICES) + ", or a voice pack's name")
        return
    if key in ("each_dart", "online"):
        if not isinstance(value, bool):
            raise ValueError("%s must be a bool" % key)
        return
    if not isinstance(value, str):
        raise ValueError("pi_user must be a str")


def _keep(key: str, value):
    try:
        _check(key, value)
    except ValueError:
        return _DEFAULTS[key]
    return float(value) if key == "volume" else value


class CallerSettings:
    def __init__(self, out_dir: str):
        self.path = Path(out_dir) / "caller.json"
        self._data = self._load()

    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text())
        except FileNotFoundError:
            return dict(_DEFAULTS)
        except (OSError, ValueError):
            return dict(_DEFAULTS)
        if not isinstance(raw, dict):
            return dict(_DEFAULTS)
        return {key: _keep(key, raw[key]) if key in raw else default
                for key, default in _DEFAULTS.items()}

    def get(self) -> dict:
        return dict(self._data)

    def update(self, patch: dict) -> dict:
        for key, value in patch.items():
            _check(key, value)
        new = dict(self._data)
        for key, value in patch.items():
            new[key] = float(value) if key == "volume" else value
        self._save(new)
        self._data = new
        return self.get()

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # atomic: a power cut mid-write must leave the old file, not a truncated one
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.replace(tmp, self.path)

    def sinks(self, online: bool) -> list[str]:
        # Off wins over an online match, even when "call online matches" is set.
        if self._data["mode"] == "off":
            return []
        if online:
            return ["pi"] if self._data["online"] else []
        return {"tablet": ["tablet"], "pi": ["pi"], "both": ["tablet", "pi"]}[self._data["mode"]]
