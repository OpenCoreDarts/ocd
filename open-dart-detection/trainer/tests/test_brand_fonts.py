"""Board faces: self-hosted, licensed, and never fetched from the internet."""
from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from trainer.tests._paths import exported_or_private

TRAINER = Path(__file__).resolve().parent.parent
ODD = TRAINER.parent
UI = TRAINER / "ui"
FONTS = UI / "styles" / "fonts"
FONT_FILES = (
    "atkinson-hyperlegible-latin-400-italic.woff2",
    "atkinson-hyperlegible-latin-400.woff2",
    "atkinson-hyperlegible-latin-700.woff2",
    "bungee-400-latin-ext.woff2",
    "bungee-400-latin.woff2",
)
FACE_NAMES = ("Bungee", "Atkinson Hyperlegible")
TOKEN_FILES = {
    UI / "styles" / "theme.css",
    UI / "styles" / "fonts.css",
}
SCAN_ROOTS = (
    UI / "index.html",
    UI / "styles",
    UI / "src",
    TRAINER / "static" / "modes.html",
    TRAINER / "static" / "changelog.html",
    TRAINER / "static" / "checkout-chart.html",
    TRAINER / "static" / "index.html",
    ODD / "ocd_dartswitch" / "switch_ui.html",
)
BOARD_PAGES = (
    UI / "index.html",
    TRAINER / "static" / "index.html",
    TRAINER / "static" / "modes.html",
    TRAINER / "static" / "changelog.html",
    TRAINER / "static" / "checkout-chart.html",
    ODD / "ocd_dartswitch" / "switch_ui.html",
    UI / "styles" / "fonts.css",
)


def _files(root: Path):
    if root.is_file():
        yield root
        return
    for path in root.rglob("*"):
        if path.suffix.lower() in {".css", ".html", ".ts", ".js"} and path.is_file():
            yield path


def test_no_raw_font_name_outside_the_token_file():
    bad = []
    for root in SCAN_ROOTS:
        for path in _files(root):
            if path in TOKEN_FILES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if "@font-face" in text:
                continue
            for name in FACE_NAMES:
                if name in text:
                    bad.append("%s names %s" % (path.relative_to(ODD), name))
    assert not bad, "font names belong in the token file or an @font-face block:\n" + "\n".join(bad)


def test_no_http_font_source_in_any_board_page():
    bad = []
    for path in BOARD_PAGES:
        text = path.read_text(encoding="utf-8", errors="replace")
        if re.search(r"@font-face[^}]*url\(\s*['\"]?https?://", text, re.I | re.S):
            bad.append("%s loads a face from the internet" % path.name)
        if re.search(r"fonts\.googleapis|fonts\.gstatic|use\.typekit", text, re.I):
            bad.append("%s names a font service" % path.name)
        if re.search(r"<link[^>]+href=['\"]https?://[^'\"]+\.(?:css|woff2?)", text, re.I):
            bad.append("%s links a remote stylesheet or face" % path.name)
    assert not bad, "\n".join(bad)


def test_font_files_exist_and_are_served_or_inlined(mk_app):
    import numpy as np

    for name in FONT_FILES:
        path = FONTS / name
        assert path.is_file(), "%s missing" % name
        assert path.stat().st_size > 1000, name
    for licence in ("OFL-Bungee.txt", "OFL-AtkinsonHyperlegible.txt"):
        assert (FONTS / licence).is_file(), licence
        assert "SIL OPEN FONT LICENSE" in (FONTS / licence).read_text(encoding="utf-8")
    css = (UI / "styles" / "fonts.css").read_text(encoding="utf-8")
    assert "font-display: swap" in css
    for name in FONT_FILES:
        assert name in css
    frame = np.zeros((720, 1280, 3), np.uint8)
    client = TestClient(mk_app(lambda: {0: frame, 1: frame, 2: frame}))
    served = client.get("/fonts.css")
    assert served.status_code == 200
    assert "url(\"/fonts/" in served.text
    for name in FONT_FILES:
        got = client.get("/fonts/" + name)
        assert got.status_code == 200, name
        assert got.content == (FONTS / name).read_bytes()
    built = (TRAINER / "static" / "index.html").read_text(encoding="utf-8")
    assert "font-display: swap" in built or "font-display:swap" in built
    assert "data:font/woff2" in built or "/fonts/" in built or "bungee-400-latin" in built


def test_the_served_faces_are_in_the_folder_the_package_ships():
    """The package leaves trainer/ui out, so a face served from there is missing on a board."""
    from trainer.routes import status

    static = TRAINER / "static"
    assert status._FONTS == static / "fonts"
    assert (static / "fonts.css").read_bytes() == (UI / "styles" / "fonts.css").read_bytes()
    for name in (*FONT_FILES, "OFL-Bungee.txt", "OFL-AtkinsonHyperlegible.txt"):
        assert (static / "fonts" / name).read_bytes() == (FONTS / name).read_bytes(), name


def test_an_inlined_face_is_exactly_a_published_font_file():
    import base64

    known = {(FONTS / name).read_bytes() for name in FONT_FILES}
    pages = [ODD / "ocd_dartswitch" / "switch_ui.html"]
    pages += [TRAINER / "static" / name for name in ("checkout-chart.html", "index.html")]
    published_copy = ODD / "docs" / "checkout-chart.html"
    if published_copy.exists():
        pages.append(published_copy)
    for page in pages:
        faces = re.findall(r"data:font/woff2;base64,([A-Za-z0-9+/=]+)", page.read_text(encoding="utf-8"))
        assert faces, page.name
        for face in faces:
            assert base64.b64decode(face, validate=True) in known, page.name


def test_font_licences_are_packaged_and_exported():
    for build in ("nfpm.yaml", "nfpm-offline.yaml"):
        text = (ODD / "packaging" / "ocd-core" / build).read_text(encoding="utf-8")
        assert "OFL-Bungee.txt" in text and "OFL-AtkinsonHyperlegible.txt" in text, build
    notice = exported_or_private(ODD / "NOTICE.public", ODD.parent / "NOTICE").read_text(encoding="utf-8")
    assert "Bungee" in notice and "Atkinson Hyperlegible" in notice
    for name in ("wordmark-dark.svg", "wordmark-light.svg"):
        assert (ODD / "docs" / "img" / name).is_file(), name
    readme = (ODD / "README.md").read_text(encoding="utf-8")
    public = exported_or_private(ODD / "README.public.md", ODD.parent / "README.md").read_text(encoding="utf-8")
    assert 'alt="OCDarts — Open Core Darts"' in readme
    assert "docs/img/wordmark-light.svg" in readme and "docs/img/wordmark-dark.svg" in readme
    # The front page opens with one picture that carries the wordmark.
    header = re.search(r'<img src="open-dart-detection/(docs/img/header\.webp)"[^>]* alt="OCDarts[^"]+"', public)
    assert header and (ODD / header.group(1)).is_file()
    assert "wordmark-" not in public
