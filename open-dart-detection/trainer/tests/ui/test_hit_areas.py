"""Every control takes a thumb.

The tablet is touched between visits, darts in the other hand ("controls the size of a
thumb"). On every pane a player reads outside the game panel, each control answers a tap anywhere
in the 44 × 44 px square centred on it: measured with the browser's own hit test at the square's
four edges, so a control that keeps a small look and extends its area (padding, an `::after`) passes,
and two areas that overlap fail — the neighbour takes the tap.

Named exceptions, and only these:
- a link inside a running sentence (WCAG 2.5.8's inline exception);
- a checkbox or radio inside its `<label>`: the label is the control and is measured;
- a text field, which is as wide as its row (its height is measured: at least 44 px).

Measured in portrait and in landscape. The line's ✕ in the game panel's status cell, the one
control the audit found under even WCAG's 24 px, is measured on its own.

Standing rule: HTTP, DOM ids and user-visible text only.
"""
import pytest
from playwright.sync_api import expect

from trainer.tests.ui.pane_tour import PANES, SIZES, open_pane

HALF = 21     # the 44 px square's edge, a pixel in (elementFromPoint rounds)

# The controls of the roots, each scrolled into view, then hit-tested at the square's four edges.
_PROBE = r"""async ([roots, half]) => {
  const seen = (e) => { const r = e.getBoundingClientRect()
    return r.width >= 1 && r.height >= 1 && e.checkVisibility({visibilityProperty: true, opacityProperty: true}) }
  const inline = (e) => e.tagName === 'A' && getComputedStyle(e).display === 'inline'
      && /\S/.test((e.parentElement.textContent || '').replace(e.textContent, ''))
  const els = new Set()
  for (const sel of roots) for (const root of document.querySelectorAll(sel)) {
    for (const e of root.querySelectorAll('button, a[href], select, summary, [role=button], input, label')) {
      if (!seen(e)) continue
      if (e.disabled) continue
      if (e.tagName === 'INPUT') {
        if (['checkbox', 'radio'].includes(e.type)) { const l = e.closest('label'); if (l && seen(l)) els.add(l); continue }
        if (e.type === 'hidden') continue
      }
      if (e.tagName === 'LABEL' && !e.querySelector('input[type=checkbox], input[type=radio]')) continue
      if (e.tagName !== 'LABEL' && e.closest('label') && e.closest('label').querySelector('input[type=checkbox], input[type=radio]')) continue
      if (inline(e)) continue
      els.add(e)
    }
  }
  const out = []
  for (const e of els) {
    e.scrollIntoView({block: 'center', inline: 'center'})
    await new Promise(requestAnimationFrame)
    if (!seen(e)) continue      // a picker that closes when the page scrolls took it away
    const r = e.getBoundingClientRect()
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2
    const text = e.tagName === 'INPUT' || e.tagName === 'SELECT' || e.tagName === 'TEXTAREA'
    const pts = text ? [[cx, cy - half], [cx, cy + half]] : [[cx - half, cy], [cx + half, cy], [cx, cy - half], [cx, cy + half]]
    const miss = pts.filter(([x, y]) => { const h = document.elementFromPoint(x, y); return !h || !(h === e || e.contains(h)) })
    if (miss.length) out.push((e.id ? '#' + e.id : e.tagName.toLowerCase() + '.' + e.className.toString().split(' ')[0])
                              + ' "' + (e.textContent || e.getAttribute('aria-label') || '').trim().slice(0, 24) + '" '
                              + Math.round(r.width) + '×' + Math.round(r.height))
  }
  return [els.size, out]
}"""


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pane", sorted(PANES))
def test_every_control_answers_a_thumb_in_its_44_px_square(ui, pane, size):
    roots = open_pane(ui, pane, size)
    n, small = ui.evaluate(_PROBE, [roots, HALF])
    assert n, "no controls measured on %s" % pane
    assert not small, "%s: %d of %d controls miss part of their 44 px square: %s" % (pane, len(small), n, small[:20])


@pytest.mark.parametrize("size", SIZES + [pytest.param({"width": 412, "height": 915}, id="phone")])
def test_the_camera_lines_cross_in_the_status_cell_takes_a_thumb(ui, size):
    """The camera-moved notice's ✕ ("hide for this game") was 20 × 20 px inside the status cell; the
    cell clips its lines, so the phone, where the ✕ sits in the clamp's corner, is measured too."""
    from trainer.tests.ui.test_camera_moved_notice import _patch, _severe
    from trainer.tests.ui.test_cameras_pane import _in_game
    ui.set_viewport_size(size)
    _patch(ui, _severe())
    _in_game(ui)
    note = ui.locator("#drift")
    expect(note).to_contain_text("too far off", timeout=10_000)
    n, small = ui.evaluate(_PROBE, [["#drift"], HALF])
    assert n == 1, "the line has one ✕"
    assert not small, "the close control misses part of its 44 px square: %s" % small
    try:
        ui.unroute_all(behavior="ignoreErrors")
    except Exception:
        pass
