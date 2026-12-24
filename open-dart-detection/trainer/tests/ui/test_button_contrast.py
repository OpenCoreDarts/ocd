"""The primary slot (#save) and the panel's colour hierarchy, measured in the browser in every theme.

white on dart-room's bright teal accent was 1.9:1 on "Pulled — re-sync" — #save
carried no ink class and inherited near-white. Every look of #save now carries its fill's
own ink (render.ts SAVE_LOOKS); this reads the real computed colours, so a purged class or an
inherited ink fails here even when the class names look right.
"""
import json
import re
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_layout_pass import _in_game

THEMES = ["ocd", "dark", "dart-room", "light", "amber"]


def _rgb(css):
    m = re.match(r"rgba?\((\d+),\s*(\d+),\s*(\d+)", css)
    assert m, css
    return tuple(int(x) for x in m.groups())


def _contrast(a, b):
    def lum(rgb):
        def ch(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        return 0.2126 * ch(rgb[0]) + 0.7152 * ch(rgb[1]) + 0.0722 * ch(rgb[2])
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _ink_on_fill(locator):
    c = locator.evaluate("el => { const s = getComputedStyle(el); return [s.color, s.backgroundColor]; }")
    return _contrast(_rgb(c[0]), _rgb(c[1]))


def _theme(page, theme):
    page.evaluate("t => localStorage.setItem('dt_theme', t)", theme)
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#save", state="attached")
    assert page.evaluate("() => document.documentElement.dataset.theme") == theme


@pytest.mark.parametrize("theme", THEMES)
def test_save_reads_at_wcag_aa_as_confirm_and_as_pulled_resync(ui, theme):
    _in_game(ui)
    _theme(ui, theme)
    save = ui.locator("#save")
    expect(save).to_be_visible(timeout=5_000)
    assert _ink_on_fill(save) >= 4.5, "Confirm in %s" % theme

    u = urlparse(ui.url)
    live = ui.request.get("%s://%s/status" % (u.scheme, u.netloc)).json()
    live.update(disputed=True, resumable=False, rev=int(live.get("rev") or 0) + 50)
    body = json.dumps(live)
    ui.route("**/status", lambda r: r.fulfill(status=200, content_type="application/json", body=body))
    ui.route("**/poll*", lambda r: r.fulfill(status=200, content_type="application/json", body=body))
    expect(save).to_contain_text("Pulled", timeout=5_000)
    expect(save).to_have_attribute("data-look", "resync")
    assert _ink_on_fill(save) >= 4.5, "Pulled — re-sync in %s" % theme
    ui.unroute_all(behavior="wait")


@pytest.mark.parametrize("theme", ["dart-room", "light"])
def test_one_filled_primary_corrections_are_neutral_with_a_coloured_edge(ui, theme):
    """Confirm is the one filled button; Darts pulled and Detect are a surface
    with a coloured edge, their label readable on it."""
    _in_game(ui)
    _theme(ui, theme)
    expect(ui.locator("#save")).to_be_visible(timeout=5_000)
    visit = ui.locator("#visit")
    expect(visit).to_be_visible()
    look = visit.evaluate("el => { const s = getComputedStyle(el);"
                          " return [s.backgroundColor, s.borderTopColor, s.borderTopWidth, el.dataset.look]; }")
    surf = ui.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--c-surface-2').trim()")
    surface2 = tuple(int(x) for x in surf.split())
    # "clear" is outlined (transparent), "pulled" a surface: never a solid semantic fill beside Confirm
    assert look[0] == "rgba(0, 0, 0, 0)" or _rgb(look[0]) == surface2, (look, "is a solid fill")
    assert look[2] == "2px", "no coloured edge: %s" % (look,)
    if look[0] != "rgba(0, 0, 0, 0)":
        assert _ink_on_fill(visit) >= 4.5
    # the neutral-with-edge keys of the dart-count family, in the markup the panel shows them from
    for key in ("bounce", "phantom", "missing", "bounce-hit", "bounce-missed", "detect"):
        cls = ui.locator("#" + key).get_attribute("class") or ""
        assert "bg-surface-2" in cls and "border-2" in cls and re.search(r"\bborder-(danger|warn|info)\b", cls), key
