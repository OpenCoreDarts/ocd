"""Board plugin: sound effects on the tablet page.

The WAVs are a CC0 subset of SFX Kit (wyzowl/sfx-kit), imported into
vendor/sfx-kit/. Which moment plays which cue lives in cues.js. Playback
gain lives in levels.json. This module only serves the files and registers
the add-on.
"""
from __future__ import annotations

import json
import os
import re
from importlib import metadata
from pathlib import Path

from fastapi.responses import FileResponse, Response

_ID_OK = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_HERE = Path(__file__).resolve().parent
_KIT = _HERE / "vendor" / "sfx-kit"
_SOUNDS = (_KIT / "sounds").resolve()
_NO_CACHE = {"Cache-Control": "no-cache"}
_ON = frozenset({"1", "true", "yes", "on"})


def _version() -> str:
    """The installed package's version; the repo's VERSION file in a source checkout."""
    try:
        return metadata.version("ocd-sfx")
    except metadata.PackageNotFoundError:
        pass
    p = _HERE.parent / "VERSION"
    if p.is_file():
        text = p.read_text(encoding="utf-8").strip()
        if text:
            return text
    return "dev"


def _default_on() -> bool:
    """Off unless DT_SFX_DEFAULT is 1, true, yes, or on. Anything else, including junk, is off."""
    return os.environ.get("DT_SFX_DEFAULT", "").strip().lower() in _ON


def _load_manifest() -> dict:
    path = _KIT / "manifest.json"
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


_MANIFEST = _load_manifest()


def _under(root: Path, path: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _sound_path(sound_id: str) -> Path | None:
    """An allowlisted id whose file resolves under vendor/sfx-kit/sounds. Anything else is None."""
    if not isinstance(sound_id, str) or "\\" in sound_id or not _ID_OK.match(sound_id):
        return None
    entry = _MANIFEST.get(sound_id)
    if not isinstance(entry, dict):
        return None
    rel = entry.get("file")
    if not isinstance(rel, str) or "\\" in rel or not rel.startswith("sounds/"):
        return None
    if ".." in rel.split("/"):
        return None
    path = (_KIT / rel).resolve()
    if not _under(_SOUNDS, path) or not path.is_file():
        return None
    return path


def _send(path: Path, media: str):
    return FileResponse(str(path), media_type=media, content_disposition_type="inline", headers=_NO_CACHE)


def _gone():
    return Response(status_code=404)


def register(app, ctx, pipe) -> bool:
    version = _version()
    default_on = _default_on()

    @app.get("/plugins/sfx/widget.js")
    def widget_js():
        return _send(_HERE / "widget.js", "application/javascript")

    @app.get("/plugins/sfx/cues.js")
    def cues_js():
        return _send(_HERE / "cues.js", "application/javascript")

    @app.get("/plugins/sfx/manifest.json")
    def manifest():
        return _send(_KIT / "manifest.json", "application/json")

    @app.get("/plugins/sfx/levels.json")
    def levels():
        return _send(_HERE / "levels.json", "application/json")

    @app.get("/plugins/sfx/sounds/{sound_id:path}")
    def sound_file(sound_id: str):
        path = _sound_path(sound_id)
        if path is None:
            return _gone()
        return _send(path, "audio/wav")

    @app.get("/plugins/sfx/health")
    def health():
        return {"ok": True, "version": version, "default": default_on}

    exts = getattr(ctx, "ui_extensions", None)
    if isinstance(exts, list):
        exts.append({
            "id": "sfx",
            "label": "Sound effects",
            "script": "/plugins/sfx/widget.js",
            "default_enabled": default_on,
        })
    return True
