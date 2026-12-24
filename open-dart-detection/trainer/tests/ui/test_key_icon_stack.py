"""A key's icon sits beside its words while both fit on one line; when they do not,
the icon goes ABOVE the words and both centre, and the words never run on two lines beside it.
See results wrapped, its flag stayed pinned at the left edge while the words centred in what
was left; Revert pull still drew the ↩ emoji.
"""
import json
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_layout_pass import _in_game

# Where each key's icon and words are, as rectangles; the words' line count from their line boxes.
_MEASURE = """(ids) => ids.map(id => {
  const b = document.getElementById(id);
  if (!b || b.classList.contains('hidden')) return null;
  const svg = b.querySelector(':scope > svg.ico');
  const rest = [...b.childNodes].filter(n => n !== svg && (n.nodeType === 1 || n.textContent.trim()));
  const r = document.createRange();
  r.setStartBefore(rest[0]); r.setEndAfter(rest[rest.length - 1]);
  const lh = parseFloat(getComputedStyle(b).lineHeight), wr = r.getBoundingClientRect();
  const box = (q) => ({l: q.left, r: q.right, t: q.top, b: q.bottom, cx: (q.left + q.right) / 2,
                       cy: (q.top + q.bottom) / 2});
  return {id, text: b.textContent.trim(), emoji: /\\p{Extended_Pictographic}/u.test(b.textContent),
          btn: box(b.getBoundingClientRect()), icon: svg ? box(svg.getBoundingClientRect()) : null,
          words: box(wr), lines: Math.round(wr.height / lh)};
})"""


def _game_over_with_revert(ui, width, height):
    _in_game(ui)
    ui.set_viewport_size({"width": width, "height": height})
    u = urlparse(ui.url)
    live = ui.request.get("%s://%s/status" % (u.scheme, u.netloc)).json()
    live.update(is_over=True, resumable=True, disputed=False, rev=int(live.get("rev") or 0) + 50)
    body = json.dumps(live)
    ui.route("**/status", lambda route: route.fulfill(status=200, content_type="application/json",
                                                      body=body))
    ui.route("**/poll*", lambda route: route.fulfill(status=200, content_type="application/json",
                                                     body=body))
    expect(ui.locator("#results")).to_be_visible(timeout=5_000)
    expect(ui.locator("#save")).to_contain_text("Revert pull", timeout=5_000)
    expect(ui.locator("#share")).to_be_visible(timeout=5_000)


# the SM-T510 in the OCD app (CSS px, portrait), a 1200 px-wide portrait, and two
# landscape tablets.
@pytest.mark.parametrize("width,height", [(800, 1112), (1200, 1920), (1280, 800), (1024, 600)])
def test_a_key_puts_its_icon_above_words_that_do_not_fit_beside_it(ui, width, height):
    try:
        _check_keys(ui, width, height)
    finally:
        # The routed /status and /poll must not outlive the page: a poll fulfilled after the
        # context closed failed the NEXT test's setup in CI ("Route.fulfill: Fetch response has
        # been disposed", pipeline 3171650155). Same teardown as test_layout_pass.
        ui.unroute_all(behavior="wait")


def _check_keys(ui, width, height):
    _game_over_with_revert(ui, width, height)
    keys = [k for k in ui.evaluate(_MEASURE, ["results", "save", "share"]) if k]
    assert len(keys) == 3, keys
    for k in keys:
        assert k["icon"], "%s has no drawn icon: %r" % (k["id"], k["text"])
        assert not k["emoji"], "%s still shows an emoji: %r" % (k["id"], k["text"])
        b, i, w = k["btn"], k["icon"], k["words"]
        for part, q in (("icon", i), ("words", w)):
            assert b["l"] - 1 <= q["l"] and q["r"] <= b["r"] + 1 and b["t"] - 1 <= q["t"] \
                and q["b"] <= b["b"] + 1, "%s: the %s leaves its key: %s" % (k["id"], part, k)
        stacked = i["b"] <= w["t"] + 2
        if stacked:
            assert abs(i["cx"] - b["cx"]) <= 3, "%s: the icon above is not centred: %s" % (k["id"], k)
            assert abs(w["cx"] - b["cx"]) <= 3, "%s: the words are not centred: %s" % (k["id"], k)
        else:
            assert k["lines"] == 1, "%s: words on two lines beside the icon: %s" % (k["id"], k)
            assert abs(i["cy"] - w["cy"]) <= 4, "%s: icon and words are neither stacked nor side by side: %s" % (k["id"], k)
            assert abs((min(i["l"], w["l"]) + max(i["r"], w["r"])) / 2 - b["cx"]) <= 3, (
                "%s: icon and words are not centred as one: %s" % (k["id"], k))
    if (width, height) == (800, 1112):
        # the case a showed: icon and words do not fit side by side here, so the stack
        # is exercised
        assert any(k["icon"]["b"] <= k["words"]["t"] + 2 for k in keys), keys
