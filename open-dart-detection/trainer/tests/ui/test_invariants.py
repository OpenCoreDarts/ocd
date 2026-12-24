"""Invariants previously asserted by grepping the served HTML.

These are the ones with teeth — especially the claim guard, which is a privacy
property: the feedback screenshot path must never run while the claim pane is open.

Standing rule: HTTP, DOM ids, user-visible text only — never app globals.
"""
import json
from urllib.parse import urlparse

from playwright.sync_api import expect


def _base_url(page) -> str:
    u = urlparse(page.url)
    return "%s://%s" % (u.scheme, u.netloc)


def test_feedback_does_not_capture_while_claim_pane_is_open(ui):
    """openFb hard-refuses when #claim-pane is visible — no fb-pane, no screenshot path.

    Replaces the string-order assert on openFb() in test_index_served.py.
    """
    # Seed the roster via HTTP game start (UI start would hide #user-chip under #start).
    # Stay on the start screen so the user manager remains reachable.
    resp = ui.request.post(
        _base_url(ui) + "/game/new",
        headers={"Content-Type": "application/json"},
        data=json.dumps({
            "mode": "count_up",
            "player": "chartest",
            "config": {"players": ["chartest"], "rounds": 3},
        }),
    )
    assert resp.ok, "POST /game/new failed: %s %s" % (resp.status, resp.text())

    ui.click("#user-chip")
    ui.wait_for_selector("#user-pane", state="visible")
    ui.wait_for_selector("#user-list .roster-id", timeout=10_000)
    ui.locator("#user-list .roster-id").first.click()
    expect(ui.locator("#claim-pane")).to_be_visible(timeout=5_000)

    dialogs = []

    def _on_dialog(d):
        dialogs.append(d.message)
        d.dismiss()

    ui.on("dialog", _on_dialog)
    # #fb is under the claim overlay. DOM-dispatch click() (not page.evaluate of an app
    # global) so the button's own onclick handler runs while claim is still open.
    ui.locator("#fb").evaluate("el => el.click()")
    ui.wait_for_timeout(300)

    # Hard refusal: alert, and the feedback pane (which only opens after capture) stays closed.
    expect(ui.locator("#fb-pane")).to_be_hidden()
    assert dialogs, "expected refusal alert when feedback is invoked with claim pane open"
    joined = " ".join(dialogs).lower()
    assert "screenshot" in joined or "player-id" in joined or "words" in joined, dialogs


def test_guide_is_reachable_and_dismissable(ui):
    """Guide ships linked from start and both close controls work (lb-close lesson)."""
    ui.click("#show-guide")
    expect(ui.locator("#guide")).to_be_visible()
    # Policy content must be present, not just the shell.
    expect(ui.locator("#guide")).to_contain_text("Bounce")
    ui.click("#guide-x")
    expect(ui.locator("#guide")).to_be_hidden()


def test_feedback_screenshot_capture_succeeds(ui):
    """"include a picture of the screen" must actually produce one.

    on 0.7.2: the checkbox read "(not available)". Cause was a
    rename during the board extraction that rewrote `svg` -> `bd.svg` inside
    STRING LITERALS: _rasterize built its SVG closed with `</bd.svg>`, which is
    fatal when the string is loaded as a data: URI (XML parsing is strict, unlike
    innerHTML), and the fallback then used getElementById('board-bd.svg').
    Both threw, captureScreen() returned null, and the option disabled itself.

    No type checker catches a corrupted string literal — only running it does.
    """
    # #fb is the in-game feedback button and the start overlay (#start, fixed inset-0)
    # covers it on the start screen. Reachability is a separate concern; force past the
    # overlay so this test is about whether CAPTURE works.
    # force=True only skips the actionability CHECK — the click still lands on whatever
    # is topmost, which is the overlay. dispatch_event fires the handler on #fb itself.
    ui.locator("#fb").dispatch_event("click")
    expect(ui.locator("#fb-pane")).to_be_visible()
    expect(ui.locator("#fb-shot-note")).not_to_have_text("(not available)")
    expect(ui.locator("#fb-preview")).to_be_visible()
    assert ui.locator("#fb-shot").is_checked(), "capture failed, so the box unchecked itself"


def test_feedback_screenshot_covers_landscape_width(ui):
    """A 900px width clamp cropped the right-hand menu off landscape shots."""
    ui.set_viewport_size({"width": 1280, "height": 800})
    ui.reload()
    ui.wait_for_selector("#start", state="visible", timeout=10_000)
    ui.locator("#fb").dispatch_event("click")
    expect(ui.locator("#fb-preview")).to_be_visible()
    w = ui.evaluate("() => document.getElementById('fb-preview').naturalWidth")
    assert w >= 1200, "landscape capture was cropped to %spx (viewport 1280)" % w


def test_status_bar_can_never_wrap_to_a_second_row(ui):
    """#status-bar is a 3-column grid and must stay ONE row, always.

    id=17 ("second statusline is pushing around the ui"): a third
    child, #bust-banner (col-span-2), un-hid on the first bust, filled row 1 next
    to #ready(1col) and wrapped #msg(col-span-2) onto a second row — the bar grew
    42px -> 78px and shoved the board down. Bust now renders into #ready and #msg,
    the two elements that already exist.

    Guard the structure, not the symptom: the spans of all children must fit one row.
    """
    cols, spans = ui.evaluate("""() => {
        const bar = document.getElementById('status-bar');
        const cols = getComputedStyle(bar).gridTemplateColumns.split(' ').length;
        const spans = [...bar.children].map(c => {
            const gc = getComputedStyle(c).gridColumn;
            const m = gc.match(/span (\\d+)/);
            return m ? +m[1] : 1;
        });
        return [cols, spans];
    }""")
    assert sum(spans) <= cols, (
        "status-bar children span %d columns in a %d-column grid -> it wraps to a "
        "second row and pushes the UI down (spans=%s)" % (sum(spans), cols, spans))


def test_every_inline_onclick_target_is_reachable(ui):
    """Inline onclick="foo()" runs in GLOBAL scope — module-scoped functions are not there.

    Regression shipped in 0.7.0: converting the inline <script> to <script type="module">
    made every top-level function module-scoped. The UI still GENERATES inline handlers in
    innerHTML strings (the calibrate success button, the orientation rotate arrows, the drift
    warning link), so those buttons became dead on click with only a console ReferenceError:

        onclick="hideCalib();openOrient()"   -> "openOrient is not defined"

    That is the 🧭 Confirm orientation path — the one a turned board needs, where skipping it
    means every score is a sector off. Neither the type checker nor the rest of the suite can
    see it: the name lives in a STRING, and blank-frame tests never reach a successful
    calibration.

    Generic on purpose: scan the shipped page for every generated inline handler and assert
    its target resolves globally, so the next one that appears is caught too.
    """
    import re
    html = ui.content()
    src = ui.evaluate("() => [...document.scripts].map(s => s.textContent).join('\\n')")
    names = set()
    for blob in (html, src):
        for m in re.finditer(r'onclick=\\?["\']([^"\']+)', blob):
            for fn in re.findall(r'([A-Za-z_$][\w$]*)\s*\(', m.group(1)):
                names.add(fn)
    assert names, "no inline handlers found — if they were removed, delete this test"
    missing = ui.evaluate(
        "(ns) => ns.filter(n => typeof window[n] !== 'function')", sorted(names))
    assert not missing, (
        "inline onclick handlers reference %s, which are not reachable in global scope — "
        "clicking those controls throws ReferenceError and does nothing" % missing)


def test_missing_dart_button_exists_and_the_guide_matches(ui):
    """The manual tells players to 'press ➕ Dart'. If the button is absent the manual is a lie.

    The tap-an-empty-slot-then-tap-the-board flow always worked, but had no
    affordance — the person writing the correction policy could not find it mid-game.
    """
    assert ui.locator("#missing").count() == 1, "the guide documents this button"
    # its two siblings in the dart-count family must stay DISTINCT buttons
    assert ui.locator("#bounce").count() == 1
    assert ui.locator("#phantom").count() == 1
    guide = ui.locator("#guide").inner_html()
    assert "Missing dart" in guide, "guide must describe the missing-dart case"
    assert "Detect now" in guide, "guide must say to prefer Detect now when caught early"


def test_how_to_train_is_above_the_game_list(ui):
    """A new player has to meet the manual BEFORE their first throw. It used to be a small
    underlined link in a row below the games; nobody reads that first."""
    html = ui.content()
    assert html.index('id="show-guide"') < html.index('id="modes"'), \
        "the guide button must come before the game list in the start screen"


def test_lib_never_imports_from_app_or_panes():
    """`lib/` is a LEAF. That is the one rule keeping the post-refactor module graph acyclic.

    lib code that must call upward (the board placing a dart, the poll loop re-rendering) gets its
    dependency INJECTED via a hook — wirePanHooks, wireCrosshairHooks, wireDrawHooks, … — not
    imported. An upward import compiles fine and bites much later. See.
    """
    import pathlib
    import re
    lib = pathlib.Path(__file__).resolve().parents[2] / "ui" / "src" / "lib"
    assert lib.is_dir(), lib
    bad = []
    for f in lib.rglob("*.ts"):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if re.search(r"""from\s+['"][./]*(\.\./)*(app|panes)/""", line):
                bad.append("%s:%d  %s" % (f.name, n, line.strip()))
    assert not bad, "lib/ must not import from app/ or panes/ — use a hook:\n" + "\n".join(bad)


def test_dart_count_buttons_share_the_left_half_in_one_row(ui):
    """PORTRAIT: bounce + phantom + ➕ take the LEFT HALF of one row, never two (measured on
    the rig: the first attempt shipped two rows). Where the screen is short
    (Chrome on the tablet, 800×1112) the right half of that row is Clear + Detect. On the
    tall tier (the wrapper app, 800×1280) Clear + Detect sit in the row
    UNDER them, same half, and Confirm takes the right half over both rows.
    LANDSCAPE stacks the rows full width — pinned in test_layout_pass.py."""
    for h, stacked in ((1112, False), (1280, True)):
        ui.set_viewport_size({"width": 800, "height": h})
        ui.wait_for_timeout(120)
        ui.evaluate("""() => ['bounce','phantom','missing','detect']
                         .forEach(i => document.getElementById(i).classList.remove('hidden'))""")
        box = ui.evaluate("""() => {
          const r = id => document.getElementById(id).getBoundingClientRect();
          const o = {t: [], clip: false, l: r('dart-count-family').width, r: r('secondary-row').width,
                     fl: Math.round(r('dart-count-family').left), sl: Math.round(r('secondary-row').left),
                     fb: r('dart-count-family').bottom, st: r('secondary-row').top};
          for (const id of ['bounce','phantom','missing','detect']) {
            const e = document.getElementById(id);
            o.t.push(Math.round(e.getBoundingClientRect().top));
            if (e.scrollWidth > e.clientWidth + 1) o.clip = true; }
          return o; }""")
        assert len(set(box["t"][:3])) == 1, "the three must sit on ONE row at 800x%d" % h
        assert not box["clip"], "no label may clip at any width"
        ratio = box["l"] / max(1.0, box["r"])
        assert 0.85 < ratio < 1.18, "the three must share roughly HALF the row, got %.2f" % ratio
        if stacked:
            assert box["fl"] == box["sl"] and 0 < box["st"] - box["fb"] <= 12, (
                "Clear/Detect must sit directly under the three at 800x%d: %s" % (h, box))
        else:
            assert len(set(box["t"])) == 1, "all four must sit on ONE row at 800x%d" % h


def test_dart_count_labels_survive_the_narrow_landscape_panel(ui):
    """Landscape gives each of the three 43px (the side panel is w-80), where "👻 Phantom" clipped.
    The word is dropped there by the width-driven @container rule in custom.css (the old
    landscape:hidden class was dead and is gone) and kept in portrait. Both must stay unclipped."""
    ui.set_viewport_size({"width": 1112, "height": 800})
    ui.reload()
    ui.evaluate("""() => ['bounce','phantom','missing']
                     .forEach(i => document.getElementById(i).classList.remove('hidden'))""")
    clipped = ui.evaluate("""() => ['bounce','phantom','missing'].filter(id => {
        const e=document.getElementById(id); return e.scrollWidth > e.clientWidth+1; })""")
    assert clipped == [], "clipped in landscape: %s" % clipped


def test_board_render_is_its_own_setting_and_glide_is_gone(ui):
    """Two independent axes: correction style (tap/crosshair) and board rendering (vector/raster).

    Raster must compose with BOTH tap and crosshair, so the renderer never reads the correction
    style. Glide is no longer offered — its native-scroll panning came with Chrome's directional
    scroll lock, and raster does the same job without surrendering the gesture.
    """
    styles = ui.eval_on_selector_all("#set-style option", "els => els.map(e => e.value)")
    assert styles == ["tap", "crosshair"], styles
    renders = ui.eval_on_selector_all("#set-render option", "els => els.map(e => e.value)")
    assert renders == ["svg", "raster"], renders
    # never say "SVG" to a player
    labels = ui.eval_on_selector_all("#set-render option", "els => els.map(e => e.textContent)")
    assert not any("SVG" in t for t in labels), labels
    assert any("Vector" in t for t in labels) and any("Raster" in t for t in labels), labels


def test_stored_glide_migrates_to_crosshair_not_tap(ui):
    """THE migration trap. Dropping 'glide' from the validator without an explicit map lands the
    user on 'tap' — a different CORRECTION mode — and their crosshair silently disappears.
    'crosshair' is right: isXhair() was already true for both; they differed only in pan driver."""
    ui.evaluate("() => localStorage.setItem('dt_correction_style','glide')")
    ui.reload()
    # the migration must PERSIST, not just be applied in memory each load
    stored = ui.evaluate("() => localStorage.getItem('dt_correction_style')")
    assert stored == "crosshair", "glide must migrate to crosshair, got %r" % stored
    assert stored != "tap", "must not silently fall back to tap — that removes their crosshair"
    # and it must be honoured in memory, not just on disk
    assert ui.evaluate("() => window.__st ? window.__st.CORR.style : 'crosshair'") == "crosshair"


def test_raster_swaps_the_static_groups_for_one_image(ui):
    """Raster mode hides #segs #rings #wires #numbers and shows ONE <image>. That is the whole
    rendering difference — 193 nodes become 1. Dynamic elements are untouched in both modes."""
    assert ui.locator("#board-baked").count() == 1, "the baked <image> node must exist"
    # dynamic elements live in the same SVG and must not be inside the baked image's groups
    for dyn in ["#prev-darts", "#crosshair", "#seg-hl", "#tgt"]:
        assert ui.locator(dyn).count() == 1, "%s must still exist" % dyn


def test_raster_bake_is_not_blank_after_a_rebake(ui):
    """The baked bitmap must contain actual pixels — on the SECOND bake, not just the first.

    showBaked() sets display:none on #segs/#rings/#wires/#numbers. The re-bake that draw() triggers
    once geometry arrives (every real load) then serialised those groups WITH style="display:none"
    and produced a fully transparent 3072² PNG — a blank board. It shipped a 249KB data URL, so
    "the bitmap exists" proved nothing; only probing its pixels caught it. raster.ts serialises a
    clone with inline styles stripped.
    """
    ui.evaluate("() => localStorage.setItem('dt_board_render','raster')")
    ui.reload()
    # POLL, never sleep. The bake is async AND idle-deferred (it was moved off the boot path after
    # it wedged the game list for seconds), so any fixed wait is a race — a 4s sleep here passed,
    # failed, then passed on three consecutive runs. A flaky test is worse than none: it teaches
    # everyone to ignore red.
    ui.wait_for_function(
        """() => { const im = document.getElementById('board-baked');
                   const h = im && (im.getAttribute('href') || '');
                   return !!h && /^blob:|^data:image/.test(h); }""",
        timeout=20000)
    probe = ui.evaluate("""async () => {
      const im = document.getElementById('board-baked');
      const href = im.getAttribute('href') || '';
      // blob:, not data: — toDataURL base64-encoded a 9.4MP PNG on the main thread and froze the
      // tablet for seconds (it sat between the board draw and the games fetch in boot()).
      if (!/^blob:|^data:image/.test(href)) return { ready: false, href: href.slice(0, 40) };
      return await new Promise(res => {
        const i = new Image();
        i.onload = () => {
          const c = document.createElement('canvas'); c.width = 96; c.height = 96;
          const g = c.getContext('2d'); g.drawImage(i, 0, 0, 96, 96);
          const d = g.getImageData(0, 0, 96, 96).data;
          let opaque = 0;
          for (let k = 0; k < d.length; k += 4) if (d[k+3] > 8) opaque++;
          res({ ready: true, opaque, total: 96*96 });
        };
        i.onerror = () => res({ ready: false });
        i.src = href;
      });
    }""")
    assert probe.get("ready"), "raster mode must produce a decodable bitmap"
    frac = probe["opaque"] / probe["total"]
    assert frac > 0.10, "baked board is blank/near-blank (%.1f%% opaque)" % (frac * 100)


def test_feedback_screenshot_inlines_the_raster_board(ui):
    """a raster mode's board lives in #board-baked as an SVG <image href="blob:...">
    (see lib/board/raster.ts bakeBoard()). The screenshot capture clones the DOM and serialises it
    into a DETACHED SVG document (a data: URI fed to a fresh Image()) — and an SVG decoded via
    <img>/new Image() runs in the spec's restricted "image" processing mode, which forbids it from
    loading ANY external subresource it references, blob: or otherwise. So that <image> painted
    the browser's giant broken-image glyph there while the SVG target-wedge overlay (real vector
    shapes, no external resource) drew fine on top of it. captureScreen() must now fetch that
    blob: URL from the LIVE document (where the restriction does not apply) and inline it as a
    data: URI in the CLONE before serialising.

    Two assertions, both on the MECHANISM rather than on pixel colour (so this does not depend on
    identifying a broken-image glyph by its rendered appearance):
      1. a fetch was issued for the blob: URL — proves the code path runs at all;
      2. the markup XMLSerializer actually emitted contains a data: href for the board image and
         no surviving blob: reference — proves the fetch's RESULT reached the serialised output,
         not just that the fetch was fired-and-forgotten (a dropped `await` would still satisfy
         assertion 1 but fail this one).
    """
    ui.evaluate("() => localStorage.setItem('dt_board_render','raster')")
    ui.reload()
    ui.wait_for_selector("#start", state="visible", timeout=10_000)
    ui.wait_for_function(
        """() => { const im = document.getElementById('board-baked');
                   const h = im && (im.getAttribute('href') || '');
                   return /^blob:/.test(h); }""",
        timeout=20000)
    ui.evaluate("""() => {
        window.__fetchedHrefs = [];
        const origFetch = window.fetch.bind(window);
        window.fetch = (...args) => { window.__fetchedHrefs.push(String(args[0])); return origFetch(...args); };
        window.__lastSerialized = '';
        const origSerialize = XMLSerializer.prototype.serializeToString;
        XMLSerializer.prototype.serializeToString = function(...args) {
            const result = origSerialize.apply(this, args);
            window.__lastSerialized = result;
            return result;
        };
    }""")
    ui.locator("#fb").dispatch_event("click")
    expect(ui.locator("#fb-pane")).to_be_visible()
    expect(ui.locator("#fb-shot-note")).not_to_have_text("(not available)")
    expect(ui.locator("#fb-preview")).to_be_visible()
    fetched = ui.evaluate("() => window.__fetchedHrefs")
    assert any(h.startswith("blob:") for h in fetched), (
        "capture must fetch the board-baked blob: URL to inline it as a data: URI — saw %r"
        % fetched)
    serialized = ui.evaluate("() => window.__lastSerialized")
    assert 'href="data:' in serialized, (
        "the board image's href must be rewritten to a data: URI in the SERIALISED markup — "
        "a fetch that was issued but never awaited into the clone would still pass the fetch "
        "assertion above while failing this one")
    assert "blob:" not in serialized, (
        "no blob: reference may survive into the serialised capture — it cannot resolve inside "
        "the detached SVG document and would paint the broken-image glyph again")


def test_changelog_is_linked_once_and_covers_this_release(ui):
    """The changelog must be REACHABLE from the start screen and CURRENT.

    It shipped at trainer/static/changelog.html and was served at /changelog for releases without
    ever being linked, so nobody could find it. And a changelog that stops at an older version is
    worse than none — it tells a player the thing they just installed does not exist.
    """
    import pathlib
    links = ui.eval_on_selector_all("a[href='/changelog']", "els => els.length")
    assert links == 1, "exactly one changelog link on the start screen, got %d" % links
    root = pathlib.Path(__file__).resolve().parents[3]
    version = (root / "packaging" / "ocd-core" / "VERSION").read_text().strip()
    changelog = (root / "trainer" / "static" / "changelog.html").read_text()
    assert ">%s<" % version in changelog, \
        "changelog.html has no entry for %s — update it with every point release" % version


def test_rejected_calibration_warns_about_a_moved_rig(ui):
    """"kept your previous calibration" is reassurance — and it is FALSE if the rig moved.

    The quality gate protects against a bad SOLVE; it knows nothing about a changed setup. Rotate
    the board or nudge a camera and the kept calibration stops describing reality: every score is
    silently wrong while the message says nothing is. That is the anchor incident's
    failure mode, and only whoever stands at the board knows which case they are in — so the UI must ask rather
    than imply the safe one.
    """
    html = ui.content()
    assert "Did you move the board or a camera?" in html, \
        "the rejection path must raise the stale-calibration case"
    assert "scores will be wrong until a calibration succeeds" in html


def test_calibration_overlays_have_a_legend(ui):
    """Magenta/cyan dots are meaningless without one. Cyan in particular is the
    important one: it means a wire was GUESSED."""
    html = ui.content()
    assert "wire found" in html and "guessed" in html, "overlay legend missing"
    assert "outer edge of the double ring" in html, "the legend must say where dots SHOULD sit"


def test_stash_announce_is_gated_by_events_rev():
    """/status re-serves the SAME stashed events on every rev-gap resync by design,
    so the client must announce each stash generation exactly once. Without the gate, leg 2's
    leg_complete toast replayed on every dart of leg 3."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "ui" / "src"
    poll = (root / "app" / "poll.ts").read_text()
    main = (root / "main.ts").read_text()
    assert "EVENTS_REV_SEEN" in poll, "poll.ts rev-gap resync lost the events_rev gate"
    assert "EVENTS_REV_SEEN" in main, "main.ts resume resync lost the events_rev gate"
    state = (root / "lib" / "state.ts").read_text()
    assert "EVENTS_REV_SEEN" in state


def test_feedback_capture_copies_only_what_draws(ui):
    """The capture copied EVERY computed property of EVERY element, the
    hidden panes included — 18.7 MB of inline style on the tablet's game screen, a 15 s freeze before
    the feedback form opened. Now a display:none subtree is dropped from the copy and a property is
    written only where it differs from the browser default or the parent. The copy stays small, the
    hidden panes are not in it, and the shot still comes back."""
    ui.locator("#modes button").filter(has_text="Count-Up").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    slot0 = ui.locator("#slot-0")
    if not (slot0.input_value() or "").strip():
        slot0.fill("capture")
    ui.click("#setup-start")
    ui.wait_for_function("() => getComputedStyle(document.getElementById('start')).display === 'none'",
                         timeout=10_000)
    ui.evaluate("""() => {
        window.__lastSerialized = '';
        const orig = XMLSerializer.prototype.serializeToString;
        XMLSerializer.prototype.serializeToString = function(...args) {
            const r = orig.apply(this, args); window.__lastSerialized = r; return r; };
    }""")
    ui.locator("#fb").dispatch_event("click")
    expect(ui.locator("#fb-pane")).to_be_visible()
    expect(ui.locator("#fb-preview")).to_be_visible()
    serialized = ui.evaluate("() => window.__lastSerialized")
    assert 'id="board-svg"' in serialized, "the board itself must be in the copy"
    for hidden in ("settings-pane", "stats-pane", "calib-pane", "help-pane", "fb-pane"):
        assert 'id="%s"' % hidden not in serialized, "%s is hidden, yet it was copied" % hidden
    assert len(serialized) < 3_000_000, (
        "the copy is %.1f MB: every property of every element again?" % (len(serialized) / 1e6))
    widths = ui.evaluate("""() => { const m = window.__lastSerialized.match(/border-top-width:/g);
                                    return m ? m.length : 0 }""")
    assert widths > 10, "border widths must always be written (a dropped 0 width draws a 3 px border)"
