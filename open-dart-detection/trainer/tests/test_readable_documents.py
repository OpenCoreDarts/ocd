"""The documents a board owner follows are readable: short blocks, and a command stands alone.

A command inside a sentence cannot be copied and is easy to miss, and a long paragraph hides the
step that matters. Headings, tables and code blocks are left out of the count.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LIMIT = 300  # visible characters: about three lines on a wide page
DOCUMENTS = (
    "README.md", "INSTALL.md", "HARDWARE.md", "SUPPORT.md", "SECURITY.md", "CONTRIBUTING.md",
    "docs/TROUBLESHOOTING.md", "docs/BUILD_ON_THE_BOARD.md", "docs/PERFORMANCE_PI.md",
    "packaging/README.md", "packaging/pydeps/README.md", "ocd-sfx/README.md", "ocd-wled/README.md",
    "android/README.md", "docs/INDEX_FORMAT.md", "docs/WITHOUT_OCDARTS.md",
)
COMMAND = re.compile(
    r"^(sudo|apt|apt-get|curl|wget|ssh|scp|rsync|systemctl|journalctl|pip3?|pipx|git|docker|python3?|npm|nano|cat|cd"
    r"|dpkg|dpkg-query|gpg|v4l2-ctl|vcgencmd|bash|sh|export|mount|umount|chown|chmod|cp|mv|rm|tar)\s+\S")


def _path(name: str) -> Path:
    """Some documents sit one level up in a published checkout."""
    here = ROOT / name
    return here if here.is_file() else ROOT.parent / name


def _blocks(text: str) -> list[tuple[int, str]]:
    """(line, text) of every paragraph and list item, without code blocks, tables and headings."""
    out: list[tuple[int, str]] = []
    buf: list[str] = []
    start = 0
    fenced = False

    def close() -> None:
        if buf:
            out.append((start, " ".join(buf)))
            buf.clear()

    for number, line in enumerate(text.splitlines(), 1):
        bare = line.strip()
        if bare.startswith("```"):
            close()
            fenced = not fenced
            continue
        if fenced:
            continue
        if not bare or bare.startswith(("#", "|", "<")):
            close()
            continue
        if re.match(r"([-*]|\d+\.)\s", bare):
            close()
        if not buf:
            start = number
        buf.append(bare)
    close()
    return out


def _visible(block: str) -> str:
    return re.sub(r"\]\([^)]*\)", "]", block).replace("*", "").replace("`", "")


def _long(text: str) -> list[str]:
    return ["line %d (%d): %s" % (n, len(_visible(b)), _visible(b)[:80])
            for n, b in _blocks(text) if len(_visible(b)) > LIMIT]


def _buried(text: str) -> list[str]:
    return ["line %d: %s" % (n, code)
            for n, b in _blocks(text) for code in re.findall(r"`([^`]+)`", b) if COMMAND.match(code)]


@pytest.mark.parametrize("name", DOCUMENTS)
def test_a_document_has_no_wall_of_text(name):
    bad = _long(_path(name).read_text(encoding="utf-8"))
    assert not bad, "split these into steps, a list or short paragraphs:\n" + "\n".join(bad)


@pytest.mark.parametrize("name", DOCUMENTS)
def test_a_document_puts_a_command_in_its_own_code_block(name):
    bad = _buried(_path(name).read_text(encoding="utf-8"))
    assert not bad, "move these out of the sentence into a code block:\n" + "\n".join(bad)


def test_the_check_sees_a_wall_and_a_buried_command():
    wall = "Fetch the packages. " * 20
    assert _long(wall) and _long("- " + wall)
    assert _buried("Then run `sudo apt update` and wait.")
    assert _buried("1. Restart it:\n   `sudo systemctl restart ocd-core`.")


def test_the_check_leaves_steps_and_names_alone():
    steps = "1. Restart the board software:\n\n   ```bash\n   sudo systemctl restart ocd-core\n   ```\n"
    assert not _buried(steps) and not _long(steps)
    assert not _buried("Set `DT_PORT` in `/etc/ocd-core/config.env`. The `git` command is not needed.")
