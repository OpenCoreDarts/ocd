"""The dart slots are fitted once per change, not on every repaint (perf run, SM-T510).

renderView repaints the slots several times a dart and fitted their text each time — two forced
layouts per slot plus up to six correction passes, and again one frame later: 89 % of renderView,
~80 ms a repaint on the tablet, every repaint a long task. The fit now remembers what it depends on
(the values, the slots' sizes, the fonts) and puts the same size back without measuring. A real
change — another size, another value — still fits from scratch (holds).
"""
from trainer.tests.ui.test_layout_pass import _in_game

# Counts Range measurements: the fit's only text measure (visit.ts _textBox and its check pass).
_COUNT = """() => { window.__measures = 0;
  const orig = Range.prototype.getBoundingClientRect;
  Range.prototype.getBoundingClientRect = function () { window.__measures++; return orig.call(this); };
  return true; }"""


def _fonts(ui):
    return ui.evaluate("() => [...document.querySelectorAll('#darts .slot-val')].map(e => e.style.fontSize)")


def test_an_unchanged_slot_row_is_not_measured_again_and_a_new_size_is(ui):
    _in_game(ui)
    ui.set_viewport_size({"width": 800, "height": 1112})
    ui.wait_for_timeout(600)
    before = _fonts(ui)
    assert before and all(before), "the slots were fitted: %s" % before
    ui.evaluate(_COUNT)
    ui.evaluate("() => window.dispatchEvent(new Event('resize'))")     # a refit request, same sizes
    ui.wait_for_timeout(200)
    assert ui.evaluate("() => window.__measures") == 0, "an unchanged row was measured again"
    assert _fonts(ui) == before
    ui.set_viewport_size({"width": 1280, "height": 800})               # a real change: fit again
    ui.wait_for_timeout(600)
    assert ui.evaluate("() => window.__measures") > 0, "a new slot size must be fitted"
    after = _fonts(ui)
    assert after and all(after)


def test_the_slot_row_stays_valid_xml_for_the_screen_capture(ui):
    """Feedback and Share serialise the page as XML. A memo kept as an attribute with
    control characters (U+0001) made every capture fail, and no picture came out
    (caught by test_summary). Nothing the slots carry may break the XML."""
    _in_game(ui)
    ui.wait_for_timeout(600)
    bad = ui.evaluate("""() => {
      const xml = new XMLSerializer().serializeToString(document.getElementById('darts'));
      const doc = new DOMParser().parseFromString(xml, 'application/xml');
      return doc.getElementsByTagName('parsererror').length ? xml.slice(0, 200) : null; }""")
    assert bad is None, "the slot row does not serialise to valid XML: %r" % bad
