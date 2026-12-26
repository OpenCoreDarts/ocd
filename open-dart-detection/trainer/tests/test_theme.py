"""Theme token contract: five complete themes, one canonical file, every ink readable on its fill.

theme.css is the single source of truth for every UI color. The static/ copy is
what the server serves to modes/changelog; the build refreshes it, this test
catches a hand-edit that skipped the build.
"""
import re
from pathlib import Path

TRAINER = Path(__file__).resolve().parent.parent
CANON = TRAINER / "ui" / "styles" / "theme.css"
COPY = TRAINER / "static" / "theme.css"
THEMES = {"ocd", "dark", "dart-room", "light", "amber"}
FAMILIES = ("accent", "ok", "info", "warn", "danger", "tournament", "feedback", "calib")


def _blocks():
    css = CANON.read_text()
    return {
        m.group(1): m.group(2)
        for m in re.finditer(r'\[data-theme="([a-z-]+)"\]\s*\{([^}]*)\}', css)
    }


def test_five_complete_theme_blocks():
    blocks = _blocks()
    assert set(blocks) == THEMES
    names = {t: set(re.findall(r"--[\w-]+(?=\s*:)", b)) for t, b in blocks.items()}
    for t in THEMES:
        assert names[t] == names["dart-room"], (
            "themes must define the identical token set; %s differs by %s" % (t, names[t] ^ names["dart-room"]))
    assert len(names["dark"]) >= 50  # 9 neutrals + 8 families x 5 + fonts/radius


def test_every_theme_defines_the_three_font_tokens():
    blocks = _blocks()
    fallback = 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'
    for theme, body in blocks.items():
        for token, face in (("--font-sign", "Bungee"),
                            ("--font-display", "Atkinson Hyperlegible"),
                            ("--font-body", "Atkinson Hyperlegible")):
            m = re.search(r"%s:\s*([^;]+);" % token, body)
            assert m, "%s missing %s" % (theme, token)
            value = m.group(1).strip()
            assert value.startswith('"%s"' % face), (theme, token, value)
            assert fallback in value, (theme, token, value)


# The head script runs before stylesheets. A saved choice is one of these; anything else,
# including a board that never chose, is the Open Core Darts theme.
_SAVED = ("ocd", "dart-room", "light", "dark", "amber")
_HEADS = (
    TRAINER / "ui" / "index.html",
    TRAINER / "static" / "modes.html",
    TRAINER / "static" / "changelog.html",
)


def test_ocd_is_the_default_and_a_saved_choice_stays():
    theme_ts = (TRAINER / "ui" / "src" / "lib" / "theme.ts").read_text()
    assert "const FALLBACK = 'ocd'" in theme_ts
    for name in _SAVED:
        assert "'%s'" % name in theme_ts
    for path in _HEADS:
        text = path.read_text()
        assert ":'ocd'" in text and "dataset.theme='ocd'" in text, path.name
        for name in _SAVED:
            assert "'%s'" % name in text, (path.name, name)
    html = (TRAINER / "ui" / "index.html").read_text()
    button = re.search(r'<button[^>]*data-th="ocd"[^>]*>.*?</button>', html)
    assert button and "Open Core Darts" in button.group(0)


def test_the_board_names_itself_open_core_darts():
    """Tab, installable name and home-screen mark. The hosted build must
    not rename the tab: it is the same board."""
    html = (TRAINER / "ui" / "index.html").read_text()
    assert "<title>Open Core Darts (OCD)</title>" in html
    assert '"name":"Open Core Darts (OCD)"' in html
    assert '"short_name":"OCD"' in html
    assert 'apple-mobile-web-app-title" content="OCD"' in html
    assert "%23f97316" in html and "%23c2410c" not in html and "%2300d4aa" not in html
    modes = (TRAINER / "static" / "modes.html").read_text()
    notes = (TRAINER / "static" / "changelog.html").read_text()
    assert "<title>Open Core Darts (OCD) — Game modes</title>" in modes
    assert "<title>Open Core Darts (OCD) — What's new</title>" in notes
    assert "Dart Trainer" not in notes.split("<body>", 1)[0]
    assert "Open Core Darts (OCD) release notes" in notes
    vite = (TRAINER / "ui" / "vite.config.ts").read_text()
    assert "Dart Room" not in vite and "OCD Trainer" not in vite
    # Hosted site SVG icon checks live in the site's own test suite so this test stays self-contained.


def _rgb(blocks, theme):
    return {k: tuple(int(x) for x in v.split())
            for k, v in re.findall(r"--(c-[\w-]+):\s*([\d ]+);", blocks[theme])}


def _contrast(a, b):
    """WCAG 2 contrast ratio of two sRGB colours."""
    def lum(rgb):
        def ch(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        r, g, b = rgb
        return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_every_ink_reaches_wcag_aa_on_its_fill_and_every_text_on_the_surfaces():
    """WCAG AA, 4.5:1, in every theme: a family's -contrast ink on its fill (a button's label), and
    its -text colour on surface-1 and surface-2 (a coloured word on a card). White on dart-room's
    ok / danger / calib fills was 3.6-3.8:1 and on light's accent 3.40:1 until the inks were darkened."""
    blocks = _blocks()
    bad = []
    for t in sorted(THEMES):
        c = _rgb(blocks, t)
        for f in FAMILIES:
            pairs = [("fill", c["c-" + f], c["c-%s-contrast" % f]),
                     ("text on surface-1", c["c-%s-text" % f], c["c-surface-1"]),
                     ("text on surface-2", c["c-%s-text" % f], c["c-surface-2"])]
            for what, a, b in pairs:
                r = _contrast(a, b)
                if r < 4.5:
                    bad.append("%s %s %s: %.2f:1" % (t, f, what, r))
    assert not bad, "under WCAG AA 4.5:1:\n" + "\n".join(bad)


def test_a_resting_fill_is_never_a_pressed_shade_whose_ink_fails():
    """`bg-<f>-active` is the PRESSED shade. With the dark ink on dart-room's ok / danger / warn the
    pressed shade is ~3.5:1, fine for the instant a finger is on it, not for a banner or a chip that
    sits there (offline banner, online alerts, chips: moved to the base fill)."""
    resting = re.compile(r"(?<![:\w-])bg-(ok|danger|warn|calib)-active\b")
    bad = [f"{p.name}:{i}: {line.strip()[:90]}"
           for p in _source_files()
           for i, line in enumerate(p.read_text().splitlines(), 1)
           if resting.search(line) and not p.name.endswith(".test.ts")]
    assert not bad, "resting fill on a pressed shade (use bg-<family> with text-<family>-contrast):\n" + "\n".join(bad)


def test_board_palette_fixed_on_root_not_in_themes():
    css = CANON.read_text()
    block = re.search(r":root\s*\{([^}]*)\}", css)
    assert block is not None
    root = block.group(1)
    for tok in ("--ring-triple", "--ring-double", "--ring-bull", "--board-wire"):
        assert tok in root
    for _, body in _blocks().items():
        assert "--ring-" not in body and "--board-" not in body


def test_static_copy_is_current():
    assert COPY.exists(), "run: cd trainer/ui && npm run build"
    assert COPY.read_text() == CANON.read_text()


def test_theme_css_served(mk_client):
    """/modes and /changelog link /theme.css — without this route they render unstyled."""
    r = mk_client().get("/theme.css")
    assert r.status_code == 200
    assert "text/css" in r.headers["content-type"]
    assert '[data-theme="dart-room"]' in r.text


# ── guards: chrome must come from tokens, or the theme system silently rots ──

UI = TRAINER / "ui"
PALETTE_RE = re.compile(
    r"(?:bg|text|border|ring|fill|stroke|divide|from|via|to|outline|decoration"
    r"|placeholder|caret|shadow)-(?:slate|gray|zinc|neutral|stone|red|orange"
    r"|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple"
    r"|fuchsia|pink|rose)-\d{2,3}\b"
)
ARBITRARY_RE = re.compile(r"(?:bg|text|border|ring|fill|stroke|from|via|to)-\[#")
HEX_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
TS_COMMENT_RE = re.compile(r"(^|\s)//.*$")  # requires whitespace before // so http:// survives


def _source_files():
    yield from sorted((UI / "src").rglob("*.ts"))
    yield UI / "index.html"
    yield UI / "styles" / "custom.css"
    yield TRAINER / "static" / "modes.html"
    yield TRAINER / "static" / "changelog.html"


# (path-suffix, line-substring): a hit is allowed only when BOTH match.
ALLOW = [
    ("main.ts", "#f87171"),              # error canary: must not depend on theme.ts
    ("calibrate.ts", "#f0f"),            # legend for colors BAKED INTO the overlay PNGs
    ("calibrate.ts", "#0ff"),
    ("calibrate.ts", "#ff0"),
    ("colors.ts", "#"),                  # player LED/scoreboard palette (user data, not chrome)
    ("index.html", "apple-touch-icon"),  # icon data-URIs are artwork, not chrome
    ("index.html", "manifest"),
    ("index.html", "data-th="),          # theme swatches DEPICT other themes
    ("index.html", "theme-color"),       # static initial value; setTheme() keeps it live
    ("modes.html", "theme-color"),
    ("changelog.html", "theme-color"),
]
ALLOW_BARE = {"#000", "#fff", "#000000", "#ffffff"}  # pure b/w strokes / masks


def _allowed(path, line):
    return any(str(path).endswith(sfx) and frag in line for sfx, frag in ALLOW)


def test_no_raw_palette_classes():
    bad = [
        f"{p.name}:{i}: {line.strip()[:90]}"
        for p in _source_files()
        for i, line in enumerate(p.read_text().splitlines(), 1)
        if (PALETTE_RE.search(line) or ARBITRARY_RE.search(line)) and not _allowed(p, line)
    ]
    assert not bad, "raw palette/arbitrary color classes (use theme tokens):\n" + "\n".join(bad)


def test_no_chrome_hex_in_ts_or_custom_css():
    # Shipped code only: a *.test.ts never reaches a screen, and a hex-looking string in it (a
    # player tag like "#0011") is data, not a colour.
    files = sorted(p for p in (UI / "src").rglob("*.ts") if not p.name.endswith(".test.ts")) \
        + [UI / "styles" / "custom.css"]
    bad = []
    for p in files:
        for i, line in enumerate(p.read_text().splitlines(), 1):
            scan = TS_COMMENT_RE.sub("", line) if p.suffix == ".ts" else line
            hits = [h for h in HEX_RE.findall(scan) if h.lower() not in ALLOW_BARE]
            if hits and not _allowed(p, scan):
                bad.append(f"{p.name}:{i}: {line.strip()[:90]}")
    assert not bad, "hex literals outside theme.css (use themeColor()/var()):\n" + "\n".join(bad)


# A filled button's label takes the fill's own ink. It inherited the page's near-white on "Pulled —
# re-sync" (#save had no ink class): 1.9:1 on dart-room's teal. A class list with
# a semantic fill names that family's -contrast ink and no other (white, black, ink, another family's).
_FILL_RE = re.compile(r"(?<![:\w-])bg-(%s)(?:-active)?(?![\w/-])" % "|".join(FAMILIES))
_INK_RE = re.compile(r"(?<![:\w-])text-(white|black|ink(?:-bright|-muted|-faint)?|(?:%s)-(?:text|contrast))(?![\w-])"
                     % "|".join(FAMILIES))


def _class_lists():
    html = (UI / "index.html").read_text()
    for m in re.finditer(r'class="([^"]*)"', html):
        yield "index.html", m.group(1)
    for p in sorted((UI / "src").rglob("*.ts")):
        if p.name.endswith(".test.ts"):
            continue
        for m in re.finditer(r"'([^'\n]*)'|`([^`\n]*)`", p.read_text()):
            yield p.name, m.group(1) if m.group(1) is not None else m.group(2)


def test_a_filled_class_list_carries_its_fills_own_ink():
    bad = []
    for where, cls in _class_lists():
        fams = {m.group(1) for m in _FILL_RE.finditer(cls)}
        if len(fams) != 1 or len(cls.split()) <= 2:
            continue                     # a toggle fragment ('bg-ok'): its ink travels beside it
        fam = fams.pop()
        inks = set(_INK_RE.findall(cls))
        if inks != {"%s-contrast" % fam}:
            bad.append("%s: %s" % (where, cls[:100]))
    assert not bad, "a semantic fill without its own -contrast ink:\n" + "\n".join(bad)


def test_brand_highlight_is_accent_and_status_stays_ok():
    """the brand's one highlight (Confirm, Start, the chosen view, a switch that
    is on, a selected chip) is --c-accent, so a theme changes it in one block; --c-ok means status
    only (go, hit, linked, connected)."""
    css = (UI / "styles" / "custom.css").read_text()
    html = (UI / "index.html").read_text()
    for rule in (".su-start{", "#play-resume-slot .home-go:not(.hidden){", "#home .home-key{", ".su-switch:checked{", ".su-seg>button.on{"):
        body = css.split(rule, 1)[1].split("}", 1)[0]
        assert "--c-accent" in body and "--c-ok" not in body, rule
    save = re.search(r'<button id="save"[^>]*>', html)
    view = re.search(r'<button id="view-trainer"[^>]*>', html)
    assert save is not None and view is not None, "#save / #view-trainer missing from index.html"
    assert "bg-accent" in save.group(0) and "text-accent-contrast" in save.group(0)
    assert "bg-ok" not in view.group(0)
