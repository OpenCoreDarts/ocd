"""Edge-glow structural guards: one inert #glow node, token colours with alpha
in the shadow (no compositor-promoting opacity), gated by the home surfaces
(#start / #tournaments-root) rather than a z-index fight or a special idle call.
"""
import re
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "ui"
STATIC = Path(__file__).resolve().parents[1] / "static"
GLOW_TS = (UI / "src" / "lib" / "glow.ts").read_text()
THEME_TS = (UI / "src" / "lib" / "theme.ts").read_text()
START_TS = (UI / "src" / "panes" / "start.ts").read_text()
MAIN_TS = (UI / "src" / "main.ts").read_text()
CSS = (UI / "styles" / "custom.css").read_text()


def test_glow_element_in_source_and_build():
    assert 'id="glow"' in (UI / "index.html").read_text()
    assert 'id="glow"' in (STATIC / "index.html").read_text(), \
        "built index.html lacks #glow — run npm run build (vite inlines the source)"


def test_glow_lives_inside_the_game_shell():
    """A page-level position:fixed overlay sits in Android Chromium's hit-test
    path at the screen edge even with pointer-events:none — that is the band a
    crosshair drag uses. Glow must be a descendant of #game-shell."""
    html = (UI / "index.html").read_text()
    shell = html[html.index('id="game-shell"'):html.index('id="lb-pane"')]
    assert 'id="glow"' in shell, "#glow must be inside #game-shell, not a body overlay"
    assert html.find('id="glow"') > html.find('id="game-shell"')
    built = (STATIC / "index.html").read_text()
    assert built.find('id="glow"') > built.find('id="game-shell"'), \
        "built index.html still has #glow as a body overlay — run npm run build"


def test_glow_css_is_inert_geometry_only():
    block = re.search(r"#glow\{[^}]*\}", CSS)
    assert block, "#glow rule missing from custom.css"
    rule = block.group(0).replace(" ", "")
    assert "pointer-events:none" in rule
    assert "touch-action:none" in rule
    assert "position:absolute" in rule, \
        "glow must not be position:fixed — that overlay stole edge drags"
    assert "position:fixed" not in rule
    assert "--glow-r" in block.group(0), "glow geometry must stay in CSS (--glow-r)"
    assert "currentColor" not in block.group(0)
    assert "transition" not in block.group(0)
    assert "opacity" not in rule, \
        "opacity != 1 promotes a compositor layer; put the 50% in the shadow colour"
    assert not re.search(r"#glow\{[^}]*(#[0-9a-fA-F]{3}|rgb\()", CSS), \
        "glow colors must come from themeColor(), never literals"
    z = re.search(r"z-index:(\d+)", rule)
    assert z and int(z.group(1)) < 10, \
        "glow must stack under the home surfaces (#start / #tournaments-root are z-10)"
    assert not re.search(r"#glow\.on\{[^}]*opacity", CSS), \
        "#glow.on must not set opacity — that is the layer that stuck on the tablet"
    assert "position:relative" in CSS.replace(" ", "") or \
        "#game-shell{position:relative}" in CSS.replace(" ", ""), \
        "#game-shell must be the containing block for absolute #glow"


def test_glow_paints_the_same_node_with_token_alpha():
    assert "replaceWith" not in GLOW_TS, \
        "do not remount #glow — that was a workaround for opacity-promoted layers"
    assert "boxShadow" in GLOW_TS
    assert "themeColor(" in GLOW_TS
    assert re.search(r"themeColor\([^)]+,\s*(?:[\d.]+|ALPHA)\)", GLOW_TS), \
        "shadow colour must include alpha so #glow can stay opacity:1"


def test_theme_color_accepts_alpha():
    fn = re.search(r"export function themeColor\(([^)]*)\)", THEME_TS)
    assert fn and "alpha" in fn.group(1), \
        "themeColor(name, alpha?) is the one way TS reads a colour with opacity"


def test_glow_is_gated_by_home_surfaces_not_a_picker_idle_call():
    assert "MutationObserver" in GLOW_TS
    assert "start" in GLOW_TS and "tournaments-root" in GLOW_TS
    assert "initGlow" in GLOW_TS and "initGlow" in MAIN_TS
    assert "setReady('idle')" not in START_TS, \
        "the picker is a view — it must not special-case the glow via setReady('idle')"
