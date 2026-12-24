"""The caller's voices: which exist, which are installed on this board.

A voice is a folder of clips under /usr/share/ocd-core/voices/<key>, installed by a voice
package. Two layouts:

- v1 (LJSpeech, Thorsten): WAV clips named after pack_ljspeech.txt, `players.json` at the root.
- v2: a `pack.json` (format 2: display name, AI label, audio extension, its own stem list), MP3
  (or OGG / WAV) clips, and player names in a `players/` subfolder so a name spoken "Bull" can never
  stand in for the base clip `bull`.

A voice key is a folder name, never a path: `^[a-z0-9][a-z0-9_-]{0,47}$`. Discovery and pack.json
are cached by the folder's / file's mtime — the caller asks on every dart.
"""
import json
import os
import re

# The v1 voices, in the order of the choice. Their names stay exactly as they were.
VOICES = {
    "ljspeech": "LJSpeech",
    "thorsten": "Thorsten",
}
DEFAULT = "ljspeech"
_ROOT = "/usr/share/ocd-core/voices"
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
# Audio a pack may ship, in the order a v1 pack is probed. pack.json's `ext` goes first.
EXTS = ("mp3", "ogg", "wav")
MEDIA = {"mp3": "audio/mpeg", "ogg": "audio/ogg", "wav": "audio/wav"}


def valid_key(key) -> bool:
    return isinstance(key, str) and bool(KEY_RE.fullmatch(key))


def _root() -> str:
    return os.environ.get("DT_VOICES_DIR", _ROOT)


def voice_dir(voice: str | None = None) -> str:
    """Where a voice's clips are. DT_VOICE_DIR (one folder, the pre-0.11.20 override) still
    names the default voice's folder; DT_VOICES_DIR names the folder that holds them all."""
    key = voice if valid_key(voice) else DEFAULT
    one = os.environ.get("DT_VOICE_DIR")
    if one and key == DEFAULT:
        return one
    return os.path.join(_root(), str(key))


_meta_cache: dict[str, tuple[int, dict]] = {}


def pack_meta(voice: str | None) -> dict:
    """The voice's pack.json, checked, or {} (a v1 pack, or an unreadable file)."""
    path = os.path.join(voice_dir(voice), "pack.json")
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return {}
    hit = _meta_cache.get(path)
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        print("[caller] unreadable %s" % path, flush=True)
        raw = {}
    meta: dict = {}
    if isinstance(raw, dict):
        for k in ("display_name", "ai_label", "language", "version", "pack_name"):
            if isinstance(raw.get(k), str) and raw[k].strip():
                meta[k] = raw[k].strip()[:120]
        meta["format"] = raw.get("format") if isinstance(raw.get("format"), int) else 1
        meta["ai_generated"] = raw.get("ai_generated") is True
        if raw.get("ext") in EXTS:
            meta["ext"] = raw["ext"]
        stems = raw.get("stems")
        if isinstance(stems, list):
            meta["stems"] = frozenset(s for s in stems if isinstance(s, str) and STEM_RE.fullmatch(s))
    _meta_cache[path] = (stamp, meta)
    return meta


# A clip stem: what a pack may name (numbers, d20, c_40, gameshot_l2_n, 180+1). Never a path.
STEM_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_+-]{0,63}$")


def ext_order(voice: str | None) -> tuple[str, ...]:
    """The extensions to look for, the pack's own first."""
    first = pack_meta(voice).get("ext")
    return ((first,) if first else ()) + tuple(e for e in EXTS if e != first)


def clip_file(voice: str | None, stem: str, players: bool = False) -> str | None:
    """The file of one clip (or one player-name clip in `players/`), or None. `stem` must be a
    plain stem: the caller checks it, and this checks it again before joining a path."""
    if not isinstance(stem, str) or not STEM_RE.fullmatch(stem):
        return None
    base = os.path.join(voice_dir(voice), "players") if players else voice_dir(voice)
    for ext in ext_order(voice):
        path = os.path.join(base, "%s.%s" % (stem, ext))
        if os.path.isfile(path):
            return path
    return None


_found: tuple[tuple[str, int], tuple[str, ...]] | None = None


def _discovered() -> tuple[str, ...]:
    """Pack folders under the voices root with a well-formed key, re-read when the root changes."""
    global _found
    root = _root()
    try:
        stamp = os.stat(root).st_mtime_ns
    except OSError:
        return ()
    if _found is not None and _found[0] == (root, stamp):
        return _found[1]
    try:
        names = sorted(n for n in os.listdir(root) if valid_key(n) and os.path.isdir(os.path.join(root, n)))
    except OSError:
        names = []
    _found = ((root, stamp), tuple(names))
    return _found[1]


def known() -> list[str]:
    """Every voice this board could speak with: the v1 ones, then every other pack folder."""
    return list(VOICES) + [k for k in _discovered() if k not in VOICES]


def is_installed(voice: str) -> bool:
    """Its folder holds clip 0 (any extension), or a v2 pack.json with stems."""
    if not valid_key(voice) or (voice not in VOICES and voice not in _discovered()):
        return False
    if clip_file(voice, "0") is not None:
        return True
    return bool(pack_meta(voice).get("stems"))


def installed() -> list[str]:
    return [key for key in known() if is_installed(key)]


def label(voice: str) -> str:
    """The name a player reads. A synthetic voice always says so (EU AI Act): "… (AI)"."""
    meta = pack_meta(voice)
    name = meta.get("display_name") or VOICES.get(voice) or voice
    if meta.get("ai_generated") and not name.endswith("(AI)"):
        name += " (AI)"
    return name


def ai_label(voice: str) -> str | None:
    """The pack's own line about how the voice was made, for the picker's small print."""
    meta = pack_meta(voice)
    if meta.get("ai_label"):
        return meta["ai_label"]
    return "AI voice (synthetic)" if meta.get("ai_generated") else None


def effective(chosen: str | None) -> str | None:
    """The voice that speaks: the chosen one when it is installed, else the first installed
    one (a voice deb was removed after it was chosen), else None — nobody speaks."""
    if isinstance(chosen, str) and is_installed(chosen):
        return chosen
    have = installed()
    return have[0] if have else None
