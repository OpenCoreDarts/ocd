"""Trainer explainers break at their logical seams.

A rules pane is read at a glance. 220 characters of visible text is about three
short sentences; a longer block reads as one unreadable run. A single sentence
longer than 220 characters stays whole.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HELP = ROOT / "trainer" / "ui" / "src" / "panes" / "help.ts"
LIMIT = 220
TAGS = {"p", "li", "dd", "figcaption"}
EXCEPTIONS = (
    "A 2-dart out beats a 3-dart cover",
)


class _Blocks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.buf: list[str] = []
        self.blocks: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in TAGS:
            self.stack.append(tag)
            self.buf.append("")

    def handle_endtag(self, tag: str) -> None:
        if self.stack and tag == self.stack[-1]:
            text = re.sub(r"\s+", " ", self.buf.pop()).strip()
            self.stack.pop()
            if text:
                self.blocks.append((tag, text))

    def handle_data(self, data: str) -> None:
        if self.buf:
            self.buf[-1] += data


def _html_chunks(src: str) -> str:
    chunks = re.findall(r"html:\s*`([^`]*)`", src)
    chunks += re.findall(r"html:\s*\"([^\"]*)\"", src)
    return "\n".join(chunks)


def test_help_pane_blocks_stay_under_the_limit():
    src = HELP.read_text(encoding="utf-8")
    parser = _Blocks()
    parser.feed(_html_chunks(src))
    parser.close()
    bad = []
    for tag, text in parser.blocks:
        if len(text) > LIMIT and not any(text.startswith(prefix) for prefix in EXCEPTIONS):
            bad.append("%s (%d): %s" % (tag, len(text), text[:80]))
    assert not bad, "help blocks longer than %d characters:\n%s" % (LIMIT, "\n".join(bad))
