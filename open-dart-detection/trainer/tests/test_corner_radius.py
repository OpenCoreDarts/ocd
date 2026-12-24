"""One corner on every web surface of the board: 6px, from --radius.

A button, chip, badge, card, slot, cell, field or tab uses the token. A circle
stays a circle: 50% (the board's marks, status dots, toggle knobs, swatches).
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TRAINER = ROOT / "trainer"
MATCH = ROOT / "match-ui"
SWITCH = ROOT / "ocd_dartswitch" / "switch_ui.html"

TOKEN = "6px"
CIRCLE = {"50%", "50.0%"}
ZERO = {"0", "0px", "0rem"}
OK_VALUE = CIRCLE | ZERO | {"var(--radius)", TOKEN}

RADIUS_DECL = re.compile(
    r"border(?:-(?:top|bottom|left|right)){0,2}-radius\s*:\s*([^;}{]+)",
    re.I,
)
TW_BAD = re.compile(
    r"(?<![\w-])rounded(?:-(?:sm|md|lg|xl|2xl|3xl)|-(?:t|b|l|r|tl|tr|bl|br)(?:-(?:sm|md|lg|xl|2xl|3xl))?)?(?![\w-])"
)
TW_OK = re.compile(
    r"(?<![\w-])rounded(?:-(?:t|b|l|r|tl|tr|bl|br))?-theme(?![\w-])"
    r"|(?<![\w-])rounded-none(?![\w-])"
)
# Colour swatches are circles; a rounded-full anywhere else is a pill.
TW_SWATCH = re.compile(
    r"w-3 h-3 rounded-full|rounded-full mr-1"
)


def _theme_radii() -> list[str]:
    text = (TRAINER / "ui" / "styles" / "theme.css").read_text(encoding="utf-8")
    return re.findall(r"--radius:\s*([^;]+);", text)


def _ok_radius_value(raw: str) -> bool:
    cleaned = raw.strip().rstrip("!important").strip()
    # Keep calc() intact: a space inside it is not a corner list.
    parts = re.findall(r"calc\([^)]+\)|[^\s]+", cleaned)
    if not parts:
        return False
    return all(p in OK_VALUE for p in parts)


def _scan_css_like(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    bad = []
    for m in RADIUS_DECL.finditer(text):
        if not _ok_radius_value(m.group(1)):
            bad.append("%s: border-radius: %s" % (path.relative_to(ROOT), m.group(1).strip()))
    return bad


def _scan_tailwind(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    stripped = TW_OK.sub(" ", text)
    stripped = TW_SWATCH.sub(" ", stripped)
    bad = []
    for m in TW_BAD.finditer(stripped):
        token = m.group(0)
        window = text[max(0, m.start() - 16): m.end() + 16]
        if token == "rounded" and ("rounded down" in window or "never rounded" in window):
            continue
        bad.append("%s: %s" % (path.relative_to(ROOT), token))
    if "rounded-full" in stripped:
        for m in re.finditer(r"(?<![\w-])rounded-full(?![\w-])", stripped):
            bad.append("%s: rounded-full" % path.relative_to(ROOT))
    return bad


def _files() -> list[Path]:
    out: list[Path] = []
    ui = TRAINER / "ui"
    out.append(ui / "index.html")
    out.extend(sorted((ui / "src").rglob("*.ts")))
    out.extend(sorted((ui / "styles").glob("*.css")))
    out.extend(sorted((TRAINER / "static").glob("*.css")))
    out.extend(p for p in sorted((TRAINER / "static").glob("*.html")) if p.name != "index.html")
    out.append(TRAINER / "guest_page" / "guest.css")
    if MATCH.is_dir():
        out.extend(sorted((MATCH / "src").rglob("*.ts")))
        out.extend(sorted((MATCH / "styles").glob("*.css")))
    out.append(SWITCH)
    return [p for p in out if p.is_file() and not p.name.endswith(".test.ts")]


def test_every_theme_block_sets_the_six_pixel_corner():
    values = _theme_radii()
    assert values, "theme.css names no --radius"
    assert all(v.strip() == TOKEN for v in values), values
    static = (TRAINER / "static" / "theme.css").read_text(encoding="utf-8")
    assert static.count("--radius: 6px") == 5
    switch = SWITCH.read_text(encoding="utf-8")
    assert "--radius: 6px" in switch
    guest = (TRAINER / "guest_page" / "guest.css").read_text(encoding="utf-8")
    assert "--radius: 6px" in guest


def test_web_surfaces_use_the_corner_token_or_a_circle():
    bad: list[str] = []
    for path in _files():
        bad.extend(_scan_css_like(path))
        if path.suffix in {".html", ".ts", ".css"}:
            bad.extend(_scan_tailwind(path))
    assert not bad, "radii that are not the 6px token or a circle:\n" + "\n".join(bad)
