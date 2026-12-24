# !/usr/bin/env python3
"""Import a curated CC0 subset of wyzowl/sfx-kit.

    python3 ocd-sfx/scripts/import_sfxkit.py --from <sfx-kit checkout>
    python3 ocd-sfx/scripts/import_sfxkit.py --check

Copies the allowlisted WAVs unchanged, the upstream LICENSE, and a one-line CREDIT.
IMPORT.json records the repo URL, commit, version, licence, ids and a sha256 per file.
manifest.json is the playback map (file, sync.at, under_voiceover_db, gain, duration).
--check fails when a vendored file was edited or an extra file appeared. No local path
is recorded. If the allowlisted WAVs would exceed 4 MB the import stops and says so;
it does not transcode. After a successful import, run scripts/level_cues.py so
levels.json matches the new files, then scripts/level_cues.py --check.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENDOR = HERE.parent / "ocd_sfx" / "vendor" / "sfx-kit"
RECORD_NAME = "IMPORT.json"
MANIFEST_NAME = "manifest.json"
SOURCE_URL = "https://github.com/wyzowl/sfx-kit"
MAX_BYTES = 4 * 1024 * 1024

# One sound per moment. Gain is linear, on top of the widget's master (the kit is
# already level-matched; a few long or smaller cues sit a step under 1).
# The three celebration ids are busy over a voice (avoid_for starts "On top of
# speech"). The kit names them for a win, so they are the big moments on purpose;
# the widget still lowers them by under_voiceover_db while the caller speaks.
SPEECH_OK = frozenset({
    "celebration-popper",
    "celebration-applause-small",
    "celebration-fireworks",
})

SOUNDS: dict[str, float] = {
    "celebration-popper": 1.0,                 # 180
    "notification-success-fanfare": 1.0,       # 140–179
    "notification-success-chime": 1.0,         # 100–139
    "tone-ding-high": 1.0,                     # inner bull
    "tone-ding-mid": 0.85,                     # outer bull, a step down
    "notification-failure-deflate": 1.0,       # bust
    "notification-success-flourish": 1.0,      # checkout
    "celebration-applause-small": 0.85,        # leg won
    "celebration-fireworks": 0.8,              # game won
    "digital-power-up": 0.9,                   # game start
    # Target-game ticks. Both sit under the quietest big-moment gain (0.8).
    # The miss is a step under the hit. The widget still ducks each by its
    # own under_voiceover_db while a tablet call is up.
    "impact-light-hard": 0.5,                  # hit the target: a crisp tick
    "impact-light-soft": 0.35,                 # missed the target: a muffled tick
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(src: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(src), *args], capture_output=True, text=True, check=True)
    return out.stdout.strip()


def _load_kit(src: Path) -> tuple[dict[str, object], dict[str, dict[str, object]]]:
    meta_path = src / "sounds.json"
    if not meta_path.is_file():
        print("not an sfx-kit checkout, missing sounds.json", file=sys.stderr)
        raise SystemExit(2)
    raw = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        print("sounds.json is not an object", file=sys.stderr)
        raise SystemExit(2)
    sounds = raw.get("sounds")
    if not isinstance(sounds, list):
        print("sounds.json has no sounds list", file=sys.stderr)
        raise SystemExit(2)
    by: dict[str, dict[str, object]] = {}
    for item in sounds:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            by[item["id"]] = item
    return raw, by


def do_import(src: Path) -> int:
    raw, by = _load_kit(src)
    missing = [i for i in SOUNDS if i not in by]
    if missing:
        print("not in this checkout: %s" % ", ".join(missing), file=sys.stderr)
        return 2
    files: list[tuple[str, Path, dict[str, object]]] = []
    total = 0
    for sid, meta in ((i, by[i]) for i in SOUNDS):
        rel = meta.get("file")
        if not isinstance(rel, str) or not rel.startswith("sounds/") or ".." in rel.split("/"):
            print("bad file for %s" % sid, file=sys.stderr)
            return 2
        src_file = src / rel
        if not src_file.is_file():
            print("missing %s" % rel, file=sys.stderr)
            return 2
        avoid = meta.get("avoid_for")
        masks = isinstance(avoid, list) and any(
            isinstance(a, str) and a.startswith("On top of speech") for a in avoid)
        if masks and sid not in SPEECH_OK:
            print("%s masks speech (avoid_for); pick another" % sid, file=sys.stderr)
            return 2
        if not isinstance(meta.get("under_voiceover_db"), (int, float)):
            print("%s has no under_voiceover_db" % sid, file=sys.stderr)
            return 2
        total += src_file.stat().st_size
        files.append((rel, src_file, meta))
    if total > MAX_BYTES:
        print("vendored sounds would be %d bytes (over 4 MB); not transcoding" % total, file=sys.stderr)
        return 2
    licence = src / "LICENSE"
    if not licence.is_file():
        print("not an sfx-kit checkout, missing LICENSE", file=sys.stderr)
        return 2
    try:
        commit = _git(src, "rev-parse", "HEAD")
        dirty = bool(_git(src, "status", "--porcelain", "--", "sounds.json", "LICENSE", "sounds"))
    except (subprocess.CalledProcessError, FileNotFoundError):
        print("cannot read the checkout's git commit", file=sys.stderr)
        return 2
    if dirty:
        print("the checkout has uncommitted sound changes; import a clean commit", file=sys.stderr)
        return 2
    version = raw.get("version") if isinstance(raw.get("version"), str) else "unknown"
    staging = VENDOR.parent / ".sfx-kit-import"
    if staging.exists():
        shutil.rmtree(staging)
    recorded: dict[str, str] = {}
    manifest: dict[str, dict[str, object]] = {}
    try:
        for rel, src_file, meta in files:
            dst = staging / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_file, dst)
            digest = sha256(dst)
            want = meta.get("sha256")
            if isinstance(want, str) and want and want != digest:
                print("sha256 mismatch for %s" % rel, file=sys.stderr)
                return 2
            recorded[rel] = digest
            sync = meta.get("sync")
            sync_at = sync.get("at") if isinstance(sync, dict) else None
            manifest[rel.split("/")[-1].replace(".wav", "")] = {
                "file": rel,
                "sync": {"at": sync_at if isinstance(sync_at, (int, float)) else 0},
                "under_voiceover_db": meta.get("under_voiceover_db"),
                "gain": SOUNDS[str(meta.get("id"))],
                "duration": meta.get("duration"),
            }
        shutil.copyfile(licence, staging / "LICENSE")
        recorded["LICENSE"] = sha256(staging / "LICENSE")
        credit = staging / "CREDIT"
        credit.write_text("SFX Kit by Wyzowl\nCC0 1.0\n", encoding="utf-8")
        recorded["CREDIT"] = sha256(credit)
        man_path = staging / MANIFEST_NAME
        man_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        recorded[MANIFEST_NAME] = sha256(man_path)
        record = {
            "commit": commit,
            "files": recorded,
            "ids": list(SOUNDS),
            "license": "CC0-1.0",
            "source": SOURCE_URL,
            "version": version,
        }
        (staging / RECORD_NAME).write_text(
            json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        if VENDOR.exists():
            shutil.rmtree(VENDOR)
        staging.rename(VENDOR)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    print("imported %d sounds, %d bytes, from sfx-kit %s (%s)" % (len(SOUNDS), total, commit[:12], version))
    return 0


def check(root: Path | None = None) -> int:
    """0 when every recorded file matches and nothing else is present. IMPORT.json is the record."""
    root = (root or VENDOR).resolve()
    record_path = root / RECORD_NAME
    if not record_path.is_file():
        print("no %s: run the import" % RECORD_NAME, file=sys.stderr)
        return 1
    raw = json.loads(record_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        print("IMPORT.json is not an object", file=sys.stderr)
        return 1
    files = raw.get("files")
    if not isinstance(files, dict):
        print("IMPORT.json has no files", file=sys.stderr)
        return 1
    bad: list[str] = []
    for rel, want in sorted(files.items()):
        if not isinstance(rel, str) or not isinstance(want, str):
            bad.append(str(rel))
            continue
        path = root / rel
        if not path.is_file() or sha256(path) != want:
            bad.append(rel)
    known = {rel for rel in files if isinstance(rel, str)}
    extra: list[str] = []
    if root.is_dir():
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            if rel == RECORD_NAME:
                continue
            if rel not in known:
                extra.append(rel)
    for rel in bad:
        print("changed since the import: %s" % rel, file=sys.stderr)
    for rel in extra:
        print("not from the import: %s" % rel, file=sys.stderr)
    return 1 if (bad or extra) else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--from", dest="src", type=Path, help="an sfx-kit checkout")
    group.add_argument("--check", action="store_true", help="verify vendor/ against IMPORT.json")
    args = ap.parse_args(argv)
    if args.check:
        return check()
    return do_import(args.src.resolve())


if __name__ == "__main__":
    sys.exit(main())
