#!/usr/bin/env python3
"""Extract one version's release notes from trainer/static/changelog.html, as Markdown.

The changelog is the ONE place a release's player-facing story is written (a test already
fails if the current VERSION has no entry), so a release should quote the changelog rather than
invent a second description that drifts from it.

    python3 scripts/release_notes.py 0.9.54            # -> markdown on stdout
    python3 scripts/release_notes.py 0.9.54 -o notes.md

Exits non-zero if the version has no entry — a release whose notes silently came out empty
is worse than a failed pipeline, because nobody looks at it again.
"""
from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parent.parent / "trainer" / "static" / "changelog.html"


def _text(fragment: str) -> str:
    """Tags out, entities decoded, whitespace collapsed."""
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def extract(version: str, changelog: str) -> str:
    """The <dd> body for `version`, as Markdown: bold headline + one bullet per <li>."""
    # Each entry is  <dt>0.9.54<span class="rel-ts">…</span></dt><dd> … </dd>
    row = re.search(
        r"<dt>\s*" + re.escape(version) + r"\s*(?:<span[^>]*>(?P<ts>[^<]*)</span>)?\s*</dt>"
        r"\s*<dd>(?P<body>.*?)</dd>",
        changelog, re.S)
    if not row:
        raise SystemExit("no changelog entry for %s — add one before releasing" % version)

    body, out = row.group("body"), []
    headline = re.search(r"<b>(.*?)</b>", body, re.S)
    if headline:
        out.append("**%s**" % " ".join(_text(headline.group(1)).split()))
    for li in re.findall(r"<li>(.*?)</li>", body, re.S):
        item = " ".join(_text(li).split())
        if item:
            out.append("- " + item)
    if len(out) <= (1 if headline else 0):
        raise SystemExit("changelog entry for %s has no bullets" % version)

    ts = (row.group("ts") or "").strip()
    if ts:
        out.append("")
        out.append("_Released %s._" % ts)
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("version", help="e.g. 0.9.54 (no 'v' prefix)")
    ap.add_argument("-o", "--out", help="write here instead of stdout")
    ap.add_argument("--changelog", default=str(CHANGELOG))
    args = ap.parse_args(argv)

    notes = extract(args.version, Path(args.changelog).read_text(encoding="utf-8"))
    if args.out:
        Path(args.out).write_text(notes, encoding="utf-8")
        print("wrote %s (%d bytes)" % (args.out, len(notes)))
    else:
        sys.stdout.write(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
