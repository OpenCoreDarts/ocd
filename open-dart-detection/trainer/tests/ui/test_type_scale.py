"""One type scale for font sizes.

The design hierarchy is the scale: label 12 px, body 14 px, title 16 px, and the page title
(1.6 rem, 25.6 px) as the one step above them. Every piece of text on a pane a player reads outside
the game panel is set at one of those sizes, measured from the built page in portrait and in
landscape. Eleven sizes were on the start screen alone (10.4, 11.52, 12.48, 16.8,
17.6 …) and two sizes for the setup screen's row labels.

Named exceptions, and only these:
- figures: a measured number (a score, an average, a percentage) in an element marked `.fig`,
  whose text is digits and number punctuation only, at one of the figure sizes: 24 px (a stat
  tile), 44 px (headline), 72 px (display).
- a glyph alone on a control (✕, 💬, ?, ⚙, ▾): an icon, not text.
- the drawn board (SVG) and the camera pictures.
The game panel (the dart slots, the score cards, the status cell) scales with its container and is
not one of these panes.

Standing rule: HTTP, DOM ids and user-visible text only.
"""
import pytest

from trainer.tests.ui.pane_tour import PANES, SIZES, open_pane

SCALE = (12.0, 14.0, 16.0, 25.6)
FIGURES = (24.0, 44.0, 72.0)     # a stat tile's value, the headline, the display

# Every visible text run in the roots: its size, and whether it is a named exception.
_PROBE = r"""(roots) => {
  const out = []
  const seen = (e) => { const r = e.getBoundingClientRect()
    return r.width >= 1 && r.height >= 1 && e.checkVisibility({visibilityProperty: true, opacityProperty: true}) }
  const glyph = (t) => t.length <= 3 && !/[\p{L}\p{N}]/u.test(t)
  for (const sel of roots) {
    for (const root of document.querySelectorAll(sel)) {
      const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
      let n
      while ((n = walk.nextNode())) {
        const t = n.textContent.replace(/\s+/g, ' ').trim()
        if (!t) continue
        const e = n.parentElement
        if (!e || e.closest('svg, script, style, template, option')) continue
        if (!seen(e)) continue
        const fs = parseFloat(getComputedStyle(e).fontSize)
        const fig = !!e.closest('.fig') && /^[\d\s.,:%+\-–—·/()×]+$/.test(t)
        out.push({t: t.slice(0, 40), fs, fig, glyph: glyph(t), id: e.id || e.className.toString().slice(0, 40)})
      }
      for (const e of root.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=hidden]), select, textarea')) {
        if (!seen(e)) continue
        out.push({t: '<' + e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + '>', fs: parseFloat(getComputedStyle(e).fontSize),
                  fig: false, glyph: false, id: e.id})
      }
    }
  }
  return out
}"""


def _off_scale(runs):
    def on(fs, sizes):
        return any(abs(fs - s) < 0.05 for s in sizes)
    return sorted({"%s %.2fpx [%s]" % (r["t"], r["fs"], r["id"]) for r in runs
                   if not r["glyph"] and not on(r["fs"], FIGURES if r["fig"] else SCALE)})


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pane", sorted(PANES))
def test_every_pane_sets_its_text_on_the_one_type_scale(ui, pane, size):
    roots = open_pane(ui, pane, size)
    runs = ui.evaluate(_PROBE, roots)
    assert runs, "nothing measured on %s" % pane
    off = _off_scale(runs)
    assert not off, "%s: text off the scale %s: %s" % (pane, SCALE, off[:25])


def test_a_figure_is_a_number_only(ui):
    """The `.fig` exception cannot carry words: a figure's own text is digits and number marks."""
    roots = open_pane(ui, "result", SIZES[0].values[0])
    runs = ui.evaluate(_PROBE, roots)
    figs = [r for r in runs if r["fig"]]
    assert figs, "the result's measured numbers are figures"
    words = ui.evaluate("""() => [...document.querySelectorAll('.fig')].filter(e => e.checkVisibility())
        .flatMap(e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent.trim()))
        .filter(t => t && !/^[\\d\\s.,:%+\\-–—·/()×]+$/.test(t))""")
    assert not words, "words inside a figure: %s" % words
