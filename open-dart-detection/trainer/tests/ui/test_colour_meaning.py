"""Green means status; a button's fill is the accent, once per screen.

Green means status only: no status-green button fills
anywhere; buttons use the accent. `--c-ok` is status (go / throw, a hit, linked,
connected), yet thirteen buttons were filled with it — Create my player ID, Join, Add, Share, My dart
is out, Pair, Finish, Try again, Back up now … — and the results screen had five fills in five
colours. A screen state has one filled primary, in the accent; every other action is a quiet key.

Two halves: the source (a fill hidden by state is still a fill) and the built page, measured.
Standing rule: HTTP, DOM ids and user-visible text only.
"""
import re
from pathlib import Path

import pytest

from trainer.tests.ui.pane_tour import PANES, SIZES, open_pane

UI = Path(__file__).resolve().parents[2] / "ui"

# A filled class list on a control: `bg-ok` / `bg-ok-active` (never `bg-ok-soft`, a tint for a status card).
_OK_FILL = re.compile(r"(?<![\w-])(?:active:)?bg-ok(?:-active)?(?![\w-])")


def _tags(html, names):
    return re.findall(r"<(?:%s)\b[^>]*>" % "|".join(names), html, re.S)


def test_no_control_in_the_markup_or_the_code_is_filled_with_status_green():
    html = (UI / "index.html").read_text(encoding="utf-8")
    bad = [t[:120] for t in _tags(html, ["button", "a"]) if _OK_FILL.search(t)]
    for ts in sorted((UI / "src").rglob("*.ts")):
        if ts.name.endswith(".test.ts"):
            continue
        for i, line in enumerate(ts.read_text(encoding="utf-8").splitlines(), 1):
            if _OK_FILL.search(line) and re.search(r"button|<a\b|\.btn|className *= *['\"]px-", line):
                bad.append("%s:%d %s" % (ts.relative_to(UI), i, line.strip()[:100]))
    css = (UI / "styles" / "custom.css").read_text(encoding="utf-8")
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        if re.search(r"background(?:-color)?:\s*rgb\(var\(--c-ok\)\)", m.group(2)):
            bad.append("custom.css " + m.group(1).strip()[:80])
    assert not bad, "status green used as a button fill (the accent, or a quiet key): %s" % bad


# Every visible control's fill, against the theme's ok and accent; a chosen chip, segment or switch
# (a switch that is on, a selected chip or segment is the accent) is a state, not an action.
_FILLS = r"""(roots) => {
  const tok = (n) => 'rgb(' + getComputedStyle(document.documentElement).getPropertyValue(n).trim().split(/\s+/).join(', ') + ')'
  const ok = [tok('--c-ok'), tok('--c-ok-active')], accent = [tok('--c-accent'), tok('--c-accent-active')]
  const seen = (e) => { const r = e.getBoundingClientRect()
    return r.width >= 1 && r.height >= 1 && e.checkVisibility({visibilityProperty: true, opacityProperty: true}) }
  const chosen = (e) => e.matches('[aria-pressed=true], [aria-selected=true], [aria-checked=true], [aria-current], .on, .is-cur, .sel, .active, [data-on="1"], [data-on=true]')
  const name = (e) => (e.id ? '#' + e.id : e.tagName.toLowerCase()) + ' "' + (e.textContent || '').trim().slice(0, 28) + '"'
  const okFilled = [], primaries = []
  for (const sel of roots) for (const root of document.querySelectorAll(sel)) {
    for (const e of root.querySelectorAll('button, a, [role=button]')) {
      if (!seen(e)) continue
      const bg = getComputedStyle(e).backgroundColor
      if (ok.includes(bg)) okFilled.push(name(e))
      if (accent.includes(bg) && !chosen(e)) primaries.push(name(e))
    }
  }
  return {okFilled, primaries}
}"""


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("pane", sorted(PANES))
def test_no_status_green_button_and_one_filled_primary_per_screen(ui, pane, size):
    roots = open_pane(ui, pane, size)
    m = ui.evaluate(_FILLS, roots)
    assert not m["okFilled"], "%s: buttons filled with status green: %s" % (pane, m["okFilled"])
    assert len(m["primaries"]) <= 1, "%s: more than one filled primary: %s" % (pane, m["primaries"])
