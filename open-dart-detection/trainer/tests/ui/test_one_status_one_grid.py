"""The game panel says one thing once, and its keys sit on one grid.

1. The turn is said ONCE, by the status cell: no banner over the panel, no "Alice to throw" line
   under the cards, and the game's format only before the first dart.
2. The status cell's sentence is set at the title size and is a short instruction, never a dart
   counter.
3. The remaining score is said once: the card says what is left, the chalkboard lists the visits.
4. A warning is said inside the status cell; the separate warning row under it is gone.
5. End match is an outlined key. On the opponent's turn the keys stay where they are,
   dimmed — the panel does not move between turns ("it really is visually disturbing to change
   the layout between each throw").
6. The key rows sit on the dart slots' grid; no key's words run onto two lines.
7. A finished game offers no Detect now; Cricket's mark legend is in the rules.

The states come from the design harness (design/scenarios.py) on a throwaway data dir, served by a
real uvicorn, at the three shapes the audit measured: the phone, the SM-T510 upright and
sideways. HTTP, DOM ids and user-visible text only.
"""
import re
import tempfile

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect

from design.design_server import build_app
from design.scenarios import _MATCH501, apply_scenario, reset
from trainer.tests.conftest import _serve

PHONE = {"width": 412, "height": 915}
TABLET = {"width": 800, "height": 1280}
LANDSCAPE = {"width": 1280, "height": 800}
SHAPES = {"phone": PHONE, "tablet": TABLET, "landscape": LANDSCAPE}

TITLE_PX = 16.0          #  typography.title: 1rem


@pytest.fixture(scope="module")
def harness():
    # the server may still write while it stops, so a file that appears late is no error
    with tempfile.TemporaryDirectory(prefix="ocd-batch-a-", ignore_cleanup_errors=True) as data:
        app = build_app(data)
        tc = TestClient(app)
        gen = _serve(app)
        url = next(gen)
        yield url, tc
        try:
            next(gen)
        except StopIteration:
            pass


def _page(browser, url, shape):
    ctx = browser.new_context(viewport=SHAPES[shape], has_touch=True)
    page = ctx.new_page()
    page.goto(url, wait_until="domcontentloaded")
    expect(page.locator("#controls")).to_be_visible(timeout=10_000)
    expect(page.locator("#ready")).not_to_have_text("●", timeout=10_000)
    page.wait_for_timeout(900)            # the poll's second envelope (turn, lock) has landed
    return ctx, page


# Every visible text on the page outside the drawn board, with its element's rect.
TEXTS = """() => {
  const out = [];
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    const t = n.textContent.replace(/\\s+/g, ' ').trim();
    const el = n.parentElement;
    if (!t || !el || el.closest('svg, script, style, [aria-hidden="true"]')) continue;
    if (!el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) continue;
    const r = document.createRange(); r.selectNodeContents(n);
    const b = r.getBoundingClientRect();
    if (b.width < 1 || b.height < 1 || b.bottom <= 0 || b.top >= innerHeight) continue;
    out.push({t, inStatus: !!el.closest('#status-bar'), id: (el.closest('[id]') || {}).id || ''});
  }
  return out;
}"""

TURN = re.compile(r"to throw|your turn|’s turn|'s turn|is throwing|is checking|takes the leg|\bbusts\b",
                  re.I)


def _turn_statements(page):
    texts = page.evaluate(TEXTS)
    # one statement = one element's text; a status cell's two text nodes are one cell
    hits = [x for x in texts if TURN.search(x["t"])]
    return hits, texts


TURN_STATES = ["match501-2p", "x01-3p", "cricket-2p", "online-your-turn", "online-their-turn",
               "online-their-check"]


@pytest.mark.parametrize("state", TURN_STATES)
def test_the_turn_is_said_once_by_the_status_cell(browser, harness, state):
    """The banner over the panel and the turn line under the cards go; the status cell
    is the one place that says whose turn it is (the ring on the card shows it too)."""
    url, tc = harness
    apply_scenario(tc, state)
    for shape in SHAPES:
        ctx, page = _page(browser, url, shape)
        try:
            hits, _ = _turn_statements(page)
            assert len(hits) <= 1, (state, shape, hits)
            assert all(h["inStatus"] for h in hits), (state, shape, hits)
            expect(page.locator("#online-turn")).to_be_hidden()
            # zero statements is not proof: the ring marks one thrower, and the cell says the phase
            assert page.locator(".is-turn:visible, .cr-on:visible").count() == 1, (state, shape)
            expect(page.locator("#ready .ready-txt")).not_to_have_text("")
            if state.startswith("online-their"):
                # the waiting player is told what the other player is doing, in the cell, once
                assert len(hits) == 1, (state, shape, hits)
            # the format is not repeated on every visit: these states are past the first dart
            fmt = [x for x in page.evaluate(TEXTS) if re.search(r"first to \d", x["t"])]
            assert not fmt, (state, shape, fmt)
        finally:
            ctx.close()


def test_the_game_format_is_shown_before_the_first_dart_only(browser, harness):
    """The game format is shown once, not every visit."""
    url, tc = harness
    reset(tc)
    tc.post("/game/new", json={"mode": "match501", "player": "Alice", "config": dict(_MATCH501)})
    for shape in SHAPES:
        ctx, page = _page(browser, url, shape)
        try:
            fmt = [x for x in page.evaluate(TEXTS) if re.search(r"first to 3", x["t"])]
            assert len(fmt) == 1, (shape, fmt)
        finally:
            ctx.close()


# The status cell: the sentence's computed type, and every text line inside the cell.
CELL = """() => {
  const bar = document.getElementById('status-bar').getBoundingClientRect();
  const msg = document.getElementById('msg'), cs = getComputedStyle(msg);
  const lines = [];
  const w = document.createTreeWalker(document.getElementById('status-bar'), NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    if (!n.textContent.trim() || !n.parentElement.checkVisibility()) continue;
    const r = document.createRange(); r.selectNodeContents(n);
    for (const b of r.getClientRects()) if (b.width > 0) lines.push([b.left, b.top, b.right, b.bottom]);
  }
  return {bar: [bar.left, bar.top, bar.right, bar.bottom], size: parseFloat(cs.fontSize),
          weight: parseInt(cs.fontWeight, 10), text: msg.textContent.trim(), lines,
          clamped: (() => { const s = document.getElementById('say');
            return !!s && s.checkVisibility() && s.scrollHeight > s.clientHeight + 1; })()};
}"""


def _fits(cell):
    l, t, r, b = cell["bar"]
    return [x for x in cell["lines"] if x[0] < l - 0.5 or x[2] > r + 0.5 or x[1] < t - 0.5 or x[3] > b + 0.5]


@pytest.mark.parametrize("state", ["x01-solo-mid", "match501-2p", "held-review", "online-their-turn",
                                   "online-their-check", "status-longest", "game-over"])
def test_the_status_cell_says_a_short_instruction_at_the_title_size(browser, harness, state):
    """The sentence at the title size, a short instruction, no dart counter; and the
    longest one (the wedged pull prompt) still fits the cell whole on every shape."""
    url, tc = harness
    apply_scenario(tc, state)
    for shape in SHAPES:
        ctx, page = _page(browser, url, shape)
        try:
            cell = page.evaluate(CELL)
            assert cell["size"] == pytest.approx(TITLE_PX, abs=0.01), (state, shape, cell["size"])
            assert cell["weight"] >= 700, (state, shape, cell["weight"])
            assert not re.search(r"\b\d+ darts?\b", cell["text"]), (state, shape, cell["text"])
            assert not _fits(cell) and not cell["clamped"], (state, shape, cell)
        finally:
            ctx.close()


# The chalkboard's numbers, and the score each card / the score box shows.
CHALK = """() => {
  const ch = document.getElementById('chalk');
  const vis = ch && ch.checkVisibility();
  const nums = vis ? [...ch.querySelectorAll('.ch-row span')].filter(s => s.checkVisibility())
      .map(s => s.textContent.trim()).filter(Boolean) : [];
  const head = vis ? ch.textContent : '';
  const rows = vis ? [...ch.querySelectorAll('.ch-row')].reduce((h, r) => h + r.getBoundingClientRect().height, 0) : 0;
  const box = vis ? ch.getBoundingClientRect().height : 0;
  const heads = vis ? [...ch.querySelectorAll('.ch-head')].reduce((h, r) => Math.max(h, r.getBoundingClientRect().height), 0) : 0;
  return {vis, nums, head, rows, box, heads};
}"""


@pytest.mark.parametrize("state,shape,lefts", [
    ("match501-chalk", "landscape", ["20", "10", "301"]),
    ("x01-solo-mid", "tablet", ["321", "501"]),
])
def test_the_remaining_score_is_said_once_on_the_card(browser, harness, state, shape, lefts):
    """The card says what is left; the chalkboard lists the visits only, and is as tall
    as its rows (a tall, mostly empty box gave the first visits of a leg nothing to show)."""
    url, tc = harness
    apply_scenario(tc, state)
    ctx, page = _page(browser, url, shape)
    try:
        ch = page.evaluate(CHALK)
        assert ch["vis"], "the chalkboard shows in this state"
        for n in lefts:
            assert n not in ch["nums"], (state, n, ch["nums"])
        assert not re.search(r"\bleft\b", ch["head"], re.I), ch["head"]
        if state == "match501-chalk":
            assert ch["box"] <= ch["rows"] + ch["heads"] + 24, ch       # its height follows its rows
    finally:
        ctx.close()


@pytest.mark.parametrize("shape", list(SHAPES))
def test_a_warning_is_said_inside_the_status_cell(browser, harness, shape):
    """The no-model line (and every line of the same chain) sits inside the status cell; no warning row of its own between the panel's rows."""
    url, tc = harness
    apply_scenario(tc, "no-model")
    ctx, page = _page(browser, url, shape)
    try:
        note = page.locator("#drift")
        expect(note).to_contain_text("No model yet")
        inside = page.evaluate("""() => {
          const b = document.getElementById('status-bar'), d = document.getElementById('drift');
          return b.contains(d);
        }""")
        assert inside, "the warning is a part of the status cell"
        cell = page.evaluate(CELL)
        assert not _fits(cell), (shape, cell)
    finally:
        ctx.close()


# The panel's boxes: the dart slots, the status cell, each key row and every key shown in them.
PANEL = """() => {
  const vis = (e) => !!e && e.checkVisibility();
  const r = (e) => { const b = e.getBoundingClientRect();
    return [b.left, b.top, b.width, b.height].map(x => Math.round(x * 10) / 10); };
  const box = (id) => { const e = document.getElementById(id); return vis(e) ? r(e) : null; };
  const keys = {};
  for (const row of ['dart-count-family', 'secondary-row', 'action-main', 'menu-row'])
    for (const b of document.getElementById(row).children)
      if (vis(b)) keys[b.id] = {rect: r(b), off: !!b.disabled, text: b.textContent.trim(),
                                opacity: parseFloat(getComputedStyle(b).opacity)};
  return {slots: [...document.querySelectorAll('#darts > button')].filter(vis).map(r),
          status: box('status-bar'), fam: box('dart-count-family'), sec: box('secondary-row'),
          main: box('action-main'), menu: box('menu-row'), keys};
}"""

# the keys that act on this board's visit: they do nothing while the other board throws
VISIT_KEYS = {"save", "visit", "bounce", "phantom", "missing", "detect"}


def _same(a, b, tol=1.0):
    """Two boxes (or two lists of boxes) on the same pixels."""
    if a is None or b is None:
        return a is b
    if a and isinstance(a[0], list):
        return len(a) == len(b) and all(_same(x, y, tol) for x, y in zip(a, b))
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def _panel(browser, url, tc, state, shape):
    apply_scenario(tc, state)
    ctx, page = _page(browser, url, shape)
    try:
        return page.evaluate(PANEL)
    finally:
        ctx.close()


@pytest.mark.parametrize("state", ["online-their-turn", "online-their-check"])
def test_on_the_opponents_turn_the_keys_stay_in_place_dimmed(browser, harness, state):
    """Hiding the standard buttons when you are not throwing gained space that is
    basically useless. The keys stay greyed instead: changing the layout between each
    throw is visually disturbing, and at first sight it looks as if something is broken.

    So nothing in the panel moves between this board's turn and the other board's: the slots, the
    status cell, every key row and every key are on the same pixels. The visit's keys are shown,
    disabled and dimmed. The one key this board may still need on the other player's turn — Revert
    pull, or Pulled — stays live, in the Confirm slot where Confirm stood."""
    url, tc = harness
    for shape in SHAPES:
        mine = _panel(browser, url, tc, "online-your-turn", shape)
        theirs = _panel(browser, url, tc, state, shape)
        for part in ("slots", "status", "fam", "sec", "main", "menu"):
            assert mine[part], (shape, part, "is not shown on this board's own turn")
            assert _same(mine[part], theirs[part]), (shape, part, mine[part], theirs[part])
        assert set(theirs["keys"]) == set(mine["keys"]), (shape, sorted(mine["keys"]), sorted(theirs["keys"]))
        for kid, k in theirs["keys"].items():
            assert _same(k["rect"], mine["keys"][kid]["rect"]), (shape, kid, mine["keys"][kid], k)
            if kid == "save" and not k["off"]:
                assert "Revert pull" in k["text"] or "Pulled" in k["text"], (shape, "a live Confirm slot", k)
                assert k["opacity"] == 1, (shape, kid, "a live key is dimmed", k)
            elif kid in VISIT_KEYS:
                assert k["off"], (shape, kid, "takes a tap while the other board throws")
                assert k["opacity"] <= 0.5, (shape, kid, "is not dimmed", k)
        if state == "online-their-check":      # nothing of this board's to take back: Confirm is dimmed
            assert theirs["keys"]["save"]["off"], (shape, theirs["keys"]["save"])
        assert not mine["keys"]["save"]["off"] and mine["keys"]["save"]["opacity"] == 1, (shape, mine["keys"]["save"])


OUTLINE = """() => {
  const ng = document.getElementById('newgame'), cs = getComputedStyle(ng);
  return {ngText: ng.textContent.trim(), ngBg: cs.backgroundColor, ngBorder: cs.borderTopColor,
          ngBorderW: parseFloat(cs.borderTopWidth), danger: getComputedStyle(document.documentElement)
            .getPropertyValue('--c-danger').trim()};
}"""


@pytest.mark.parametrize("state", ["online-their-turn", "online-their-check", "online-your-turn"])
def test_end_match_is_an_outlined_key(browser, harness, state):
    """End match is an outlined danger key — never a second filled key beside the primary."""
    url, tc = harness
    apply_scenario(tc, state)
    for shape in SHAPES:
        ctx, page = _page(browser, url, shape)
        try:
            f = page.evaluate(OUTLINE)
            assert f["ngText"] == "End match", f
            danger = "rgb(%s)" % ", ".join(f["danger"].split())
            assert f["ngBg"] != danger and f["ngBorderW"] >= 2 and f["ngBorder"] == danger, f
        finally:
            ctx.close()


# Edges of the dart slots and of every key in the rows under them.
EDGES = """() => {
  const r = (e) => { const b = e.getBoundingClientRect(); return {l: b.left, r: b.right, w: b.width}; };
  const vis = (e) => e && e.checkVisibility();
  const slots = [...document.querySelectorAll('#darts > button')].filter(vis).map(r);
  const row = (id) => [...document.getElementById(id).children].filter(vis).map(e => ({id: e.id, ...r(e)}));
  const panel = document.getElementById('controls'), cs = getComputedStyle(panel);
  const pb = panel.getBoundingClientRect();
  const words = (id) => { const e = document.getElementById(id); if (!vis(e)) return 0;
    const tops = new Set();
    const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      if (!n.textContent.trim() || !n.parentElement.checkVisibility()) continue;
      const rg = document.createRange(); rg.selectNodeContents(n);
      for (const b of rg.getClientRects()) if (b.width > 0) tops.add(Math.round(b.top));
    }
    return tops.size; };
  const font = (id) => { const e = document.getElementById(id); const s = getComputedStyle(e);
    return {size: parseFloat(s.fontSize), weight: parseInt(s.fontWeight, 10)}; };
  return {slots, fam: row('dart-count-family'), sec: row('secondary-row'), menu: row('menu-row'),
          left: pb.left + parseFloat(cs.paddingLeft), right: pb.right - parseFloat(cs.paddingRight),
          visitLines: words('visit'), detectLines: words('detect'),
          ng: font('newgame'), visit: font('visit')};
}"""


def _lines(e):
    """The slot grid's vertical lines: each slot's left and right edge, carried across the panel
    with the slots' own pitch (slot + gap), so the half the slots do not sit in has them too."""
    s = sorted(e["slots"], key=lambda x: x["l"])
    pitch = s[1]["l"] - s[0]["l"]
    w = s[0]["w"]
    xs = set()
    k = -12
    while k <= 12:
        x0 = s[0]["l"] + k * pitch
        xs.add(round(x0, 1))
        xs.add(round(x0 + w, 1))
        k += 1
    return xs, pitch, w


def _on(x, xs, tol=1.5):
    return any(abs(x - g) <= tol for g in xs)


@pytest.mark.parametrize("state", ["match501-2p", "x01-solo-mid", "online-your-turn"])
def test_the_key_rows_sit_on_the_dart_slots_grid(browser, harness, state):
    """Bounce · Phantom · Dart on the slots' columns, Clear visit over two of them and
    Detect now over one, the menu row's block and New game / End match on the same lines; no key
    runs its words onto two lines; New game / End match in the keys' weight, no larger than them."""
    url, tc = harness
    apply_scenario(tc, state)
    for shape in SHAPES:
        ctx, page = _page(browser, url, shape)
        try:
            e = page.evaluate(EDGES)
            xs, pitch, w = _lines(e)
            for k in e["fam"] + e["sec"]:
                assert _on(k["l"], xs) and _on(k["r"], xs), (state, shape, k, sorted(xs))
            menu = e["menu"]
            ng = [k for k in menu if k["id"] == "newgame"][0]
            icons = [k for k in menu if k["id"] != "newgame"]
            assert _on(icons[0]["l"], xs) and _on(icons[-1]["r"], xs), (state, shape, menu, sorted(xs))
            assert _on(ng["l"], xs) and _on(ng["r"], xs), (state, shape, ng, sorted(xs))
            assert e["visitLines"] <= 1 and e["detectLines"] <= 1, (state, shape, e)
            assert e["ng"]["weight"] >= 700, (state, shape, e["ng"])
            assert e["ng"]["size"] <= e["visit"]["size"] + 0.5, (state, shape, e["ng"], e["visit"])
        finally:
            ctx.close()


def test_a_finished_game_offers_no_detect_now(browser, harness):
    """A game that is over takes no dart, so the cameras have nothing to look for."""
    url, tc = harness
    apply_scenario(tc, "game-over")
    ctx, page = _page(browser, url, "tablet")
    try:
        expect(page.locator("#results")).to_be_visible(timeout=10_000)
        expect(page.locator("#detect")).to_be_hidden()
    finally:
        ctx.close()


def test_cricket_says_its_marks_in_the_rules_not_under_the_table(browser, harness):
    """The 10 px legend line under the Cricket table goes; the marks are explained in the
    game's ? rules."""
    url, tc = harness
    apply_scenario(tc, "cricket-2p")
    ctx, page = _page(browser, url, "tablet")
    try:
        texts = " ".join(x["t"] for x in page.evaluate(TEXTS))
        assert "⊗" not in texts, texts
        page.click("#rules")
        expect(page.locator("#help-body")).to_contain_text("⊗")
    finally:
        ctx.close()


# Every line of the warning chain as render.ts writes it (the longest form of each: two cameras,
# a server's reason appended), and the longest instruction the board sends.
CHAIN = {
    "cm1": '<span class="text-warn-text font-semibold"><span class="underline">📷 Camera 2 (lower left) has moved'
           ' — scores may be off. Recalibrate?</span> <button type="button" class="px-1">✕</button></span>',
    "cm3": '<span class="text-warn-text font-semibold">📷 Camera 2 (lower left) keeps moving — tighten its mount,'
           ' then recalibrate</span>',
    "cm4": '<span class="text-warn-text font-semibold">📷 Camera 1 (lower left) and Camera 2 (right) are too far off'
           ' — scoring uses 1 camera. Check the calibration page. <button type="button">✕</button></span>',
    "pa13": '<span class="text-warn-text">📡 not connected to the dataset. Games and stats work; nothing is shared.'
            ' Restart the trainer when the board is online. <button type="button">✕</button></span>',
    "central": '<span class="text-danger-text font-bold">🚫 central is REJECTING this rig — your throws stay on'
               ' this board and are NOT uploaded. token revoked</span>',
    "stats": '<span class="text-danger-text font-bold">💾 stats are NOT being saved on this board — restart the'
             ' trainer to repair it. disk I/O error</span>',
    "pa14": '<span class="text-warn-text font-semibold">⚠ Two darts may have landed together. Check this visit:'
            ' one may be missing.</span>',
}
LONGEST = "⚠ Board not empty — pull ALL darts, then tap 🖐 Pulled (stuck? 📷 Cameras)"
CHAIN_SHAPES = [(412, 915), (800, 1112), (1280, 632), (800, 1280), (1280, 800)]


def test_every_warning_fits_the_status_cell_and_yields_to_an_instruction(ui):
    """The copy has to fit: each line of the chain alone fits the cell whole on every tablet and phone shape; with an instruction in the cell the warning waits (one sentence at a time — it is back the moment the slot is empty), except the line about the darts of this visit, which stands in for the instruction."""
    from trainer.tests.ui.test_cameras_pane import _in_game
    _in_game(ui)
    put = """([h, m, rank]) => { const d = document.getElementById('drift'), g = document.getElementById('msg');
      d.innerHTML = h; d.dataset.html = h; d.dataset.rank = rank; g.textContent = m;
      const s = document.getElementById('say');
      return {over: s.scrollHeight > s.clientHeight + 1 || s.scrollWidth > s.clientWidth + 1,
              // a line the clamp cut lies below the warning's box (Range rects: an emoji's taller
              // glyph makes scrollHeight overshoot by a pixel on a line that is whole)
              clamped: d.checkVisibility() && (() => { const b = d.getBoundingClientRect(); let low = 0;
                const w = document.createTreeWalker(d, NodeFilter.SHOW_TEXT);
                for (let n = w.nextNode(); n; n = w.nextNode()) { const r = document.createRange();
                  r.selectNodeContents(n); for (const x of r.getClientRects()) if (x.width > 0)
                    low = Math.max(low, (x.top + x.bottom) / 2); }
                return low > b.bottom; })(),
              warn: d.checkVisibility(), msg: g.checkVisibility()}; }"""
    bad = []
    for w, h in CHAIN_SHAPES:
        ui.set_viewport_size({"width": w, "height": h})
        ui.wait_for_timeout(150)
        for name, html in CHAIN.items():
            rank = "first" if name == "pa14" else "after"
            alone = ui.evaluate(put, [html, "", rank])
            if alone["over"] or alone["clamped"] or not alone["warn"]:
                bad.append(("alone", name, w, h, alone))
            both = ui.evaluate(put, [html, LONGEST, rank])
            if both["over"] or (both["warn"] and both["msg"]):
                bad.append(("with the prompt", name, w, h, both))
            if name == "pa14" and not both["warn"]:
                bad.append(("the notice yields", name, w, h, both))
    ui.evaluate("() => { document.getElementById('drift').innerHTML = ''; document.getElementById('msg').textContent = '' }")
    assert not bad, bad


@pytest.mark.parametrize("confirmed", [False, True])
def test_the_catch_up_round_is_said_by_the_status_cell(browser, harness, confirmed):
    """The catch-up line left the cards' footer; the status cell says it — while
    the checkout darts stand and once they are confirmed, until the pull."""
    from design.scenarios import mm
    url, tc = harness
    reset(tc)
    tc.post("/game/new", json={"mode": "x01", "player": "Alice",
                               "config": {"start": 170, "players": ["Alice", "Owen"], "catch_up": True}})
    ctx, page = _page(browser, url, "tablet")      # the board is open while the darts land
    try:
        for score in ("T20", "T20", "BULL"):
            tc.post("/review/add", json={"contact_mm": mm(score)})
        if confirmed:
            tc.post("/visit/commit")
        expect(page.locator("#status-bar")).to_contain_text("catch-up", timeout=10_000)
    finally:
        ctx.close()
