"""The control API names no platform.

A controller is data (`controller_name`), never a product the trainer knows. The files that
name dart-room today are listed in KNOWN. A new file that names it fails, and a file that
stops naming it must leave the list. The control API itself names nothing.
"""
from __future__ import annotations

import re
from pathlib import Path

TRAINER = Path(__file__).resolve().parents[1]
NAME = re.compile(r"dart[_-]room", re.I)
SUFFIXES = {".py", ".ts", ".html", ".css"}
SKIP_DIRS = {"node_modules", "static", "tests", "dist"}

# The control API and its Settings pane: must never name a platform.
CLEAN = ["control", "routes/control.py", "ui/src/panes/control.ts"]


def _naming_files() -> set[str]:
    out = set()
    for p in TRAINER.rglob("*"):
        if p.suffix not in SUFFIXES or not p.is_file():
            continue
        rel = p.relative_to(TRAINER)
        if SKIP_DIRS & set(rel.parts) or rel.name.endswith(".test.ts"):
            continue
        if NAME.search(p.read_text(encoding="utf-8", errors="replace")):
            out.add(rel.as_posix())
    return out


KNOWN_PATH = Path(__file__).with_name("control_product_names_known.txt")


def _known() -> set[str]:
    return {ln.strip() for ln in KNOWN_PATH.read_text().splitlines() if ln.strip() and not ln.startswith("#")}


def test_the_control_api_names_no_platform():
    bad = sorted(f for f in _naming_files() if any(f == c or f.startswith(c + "/") for c in CLEAN))
    assert not bad, "the control API must not name a platform: %s" % bad


def test_no_new_file_names_dart_room():
    new = sorted(_naming_files() - _known())
    assert not new, ("new trainer files name dart-room (the open API carries controller_name as data; "
                     "platform code belongs in the bridge): %s" % new)


def test_the_list_only_shrinks():
    gone = sorted(_known() - _naming_files())
    assert not gone, "these no longer name dart-room — remove them from %s: %s" % (KNOWN_PATH.name, gone)
