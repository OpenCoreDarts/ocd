"""Board camera is its own panel row, never a third status-bar child and never over the board."""
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


def _leaf_rules(css: str):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = []

    def walk(text):
        i = 0
        while True:
            brace = text.find("{", i)
            if brace < 0:
                return
            depth = 1
            j = brace + 1
            while j < len(text) and depth:
                if text[j] == "{":
                    depth += 1
                elif text[j] == "}":
                    depth -= 1
                j += 1
            body = text[brace + 1:j - 1]
            if "{" in body:
                walk(body)
            else:
                rules.append(body)
            i = j

    walk(css)
    return rules


def _tracks(spec: str) -> int:
    i = n = 0
    while i < len(spec):
        if spec[i].isspace():
            i += 1
            continue
        n += 1
        depth = 0
        while i < len(spec):
            if spec[i] == "(":
                depth += 1
            elif spec[i] == ")":
                depth -= 1
            elif spec[i].isspace() and depth == 0:
                break
            i += 1
    return n


class _Parents(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack: list[str | None] = []
        self.parent: dict[str, str | None] = {}

    def handle_starttag(self, tag, attrs):
        ids = dict(attrs).get("id")
        parent = next((i for i in reversed(self.stack) if i), None)
        if ids:
            self.parent[ids] = parent
        if tag not in VOID:
            self.stack.append(ids)

    def handle_endtag(self, tag):
        if tag not in VOID and self.stack:
            self.stack.pop()


def test_the_board_camera_line_is_a_panel_row_and_not_over_the_board():
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    tree = _Parents()
    tree.feed(html)
    assert tree.parent["board-camera"] == "controls"
    assert tree.parent["ready"] == "status-bar"
    # the sentence and the warning share the cell's right half
    assert tree.parent["say"] == "status-bar" and tree.parent["msg"] == "say"
    assert "board-camera" not in {
        i for i, parent in tree.parent.items() if parent in ("status-bar", "say", "ocd-view-bar")
    }
    element = re.search(r'<div id="board-camera"[^>]*>\s*</div>', html)
    assert element, "the on-air line is empty until a status paints it"
    assert "hidden" in element.group(0)

    css = (ROOT / "ui" / "styles" / "custom.css").read_text(encoding="utf-8")
    seen = 0
    for body in _leaf_rules(css):
        spec = re.search(r"grid-template-areas\s*:\s*(.*?)(?:;|$)", body, re.S)
        if not spec:
            continue
        rows = re.findall(r'"([^"]*)"', spec.group(1))
        cells = [row.split() for row in rows]
        if not any("status" in row for row in cells):
            continue
        seen += 1
        assert any("bcam" in row for row in cells), rows
        assert not any("darts" in row and "bcam" in row for row in cells), rows
        assert all(row == ["bcam", "bcam"] or row == ["bcam"] for row in cells if "bcam" in row)
        tracks = re.search(r"grid-template-rows\s*:\s*(.*?)(?:;|$)", body, re.S)
        if tracks:
            assert _tracks(tracks.group(1)) == len(rows), (len(rows), tracks.group(1))
        else:
            assert len(rows) == 8, rows  # the chalkboard override inherits the tall tracks (no "note" row: the warning is inside the status cell)
    assert seen == 6, seen
    assert "--t-bcam:0px" in css.replace(" ", "")
    assert "#controls:has(#board-camera:not(.hidden))" in css.replace(" ", "")
