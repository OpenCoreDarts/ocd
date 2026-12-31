"""SM-T510-geometry layout pass.

Standing rule (ui/conftest): DOM ids and user-visible layout only, never app
globals. Screenshots land next to this file so the layout can be checked by eye.
"""
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

SHOT = Path(__file__).resolve().parent / "layout-pass"


def _in_game(page):
    page.click("#user-chip")
    page.wait_for_selector("#user-pane", state="visible")
    page.fill("#user-add", "layout")
    page.click("#user-add-go")
    page.click("#user-close")
    page.locator("#modes button").filter(has_text="Count-Up").first.click()
    page.wait_for_selector("#setup-pane", state="visible")
    slot0 = page.locator("#slot-0")
    if not (slot0.input_value() or "").strip():
        slot0.fill("layout")
    page.click("#setup-start")
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'",
        timeout=10_000)


def test_landscape_menu_width_is_what_the_board_leaves(ui):
    """Board first — max height, SQUARE — side column
    gets the leftover. 1920×1200: board-col = min(100dvh, 100vw−20rem) = 1200,
    so the menu column is ~720px (not the old clamp()'s 480)."""
    _in_game(ui)
    ui.set_viewport_size({"width": 1920, "height": 1200})
    ui.wait_for_timeout(150)
    bw = ui.locator("#board-col").evaluate("e => e.getBoundingClientRect().width")
    cw = ui.locator("#controls").evaluate("e => e.getBoundingClientRect().width")
    assert abs(bw - 1200) <= 4, "board column is not square/max-height: width=%s" % bw
    assert abs(cw - (1920 - 1200)) <= 8, "menu is not the board's leftover: width=%s" % cw
    SHOT.mkdir(exist_ok=True)
    ui.screenshot(path=str(SHOT / "after-1920x1200.png"), full_page=False)


def test_landscape_actions_sit_near_the_column_bottom(ui):
    """Dead bottom third: the New game row must sit in the lower half of #controls."""
    _in_game(ui)
    ui.set_viewport_size({"width": 1920, "height": 1200})
    ui.wait_for_timeout(150)
    ctl = ui.locator("#controls").bounding_box()
    ng = ui.locator("#newgame").bounding_box()
    assert ctl and ng
    mid = ctl["y"] + ctl["height"] * 0.5
    assert ng["y"] >= mid, (
        "New game is still packed at the top (y=%.0f, column mid=%.0f, h=%.0f)"
        % (ng["y"], mid, ctl["height"]))


def test_portrait_controls_use_full_width(ui):
    """Portrait chrome is the full tablet width, not a leftover strip."""
    _in_game(ui)
    ui.set_viewport_size({"width": 1200, "height": 1920})
    ui.wait_for_timeout(150)
    w = ui.locator("#controls").evaluate("e => e.getBoundingClientRect().width")
    assert w > 1100, "portrait controls not using the width: %s" % w
    SHOT.mkdir(exist_ok=True)
    ui.screenshot(path=str(SHOT / "after-1200x1920.png"), full_page=False)


def test_utility_chrome_is_one_row_and_cameras_match_leaderboard(ui):
    """Cameras + Feedback sit with Leaderboard (same compact width), not a second half-row."""
    _in_game(ui)
    ui.set_viewport_size({"width": 1200, "height": 1920})
    ui.wait_for_timeout(120)
    box = ui.evaluate("""() => {
      const ids = ['rules','settings','lb','calib','fb','newgame','repeatgame'];
      const o = {t: {}, w: {}};
      for (const id of ids) {
        const b = document.getElementById(id).getBoundingClientRect();
        o.t[id] = Math.round(b.top);
        o.w[id] = Math.round(b.width);
      }
      return o;
    }""")
    assert len(set(box["t"].values())) == 1, "utility chrome must be ONE row: %s" % box["t"]
    lb = box["w"]["lb"]
    for name in ("calib", "fb"):
        assert abs(box["w"][name] - lb) <= 8, (
            "%s width %s should match leaderboard %s" % (name, box["w"][name], lb))


def test_landscape_action_rows_wrap_to_their_own_lines(ui):
    """Fill the space with one BIG column instead of two. In landscape every button row has
    its own line at the FULL panel width. The rows are Confirm, the dart-count trio,
    Clear + Detect, and the menu, with FIXED heights on the bottom edge; the dart slots
    take what is left, not the buttons."""
    _in_game(ui)
    ui.set_viewport_size({"width": 1920, "height": 1200})
    ui.wait_for_timeout(150)
    ui.evaluate("""() => ['bounce','phantom','missing','detect']
                     .forEach(i => document.getElementById(i).classList.remove('hidden'))""")
    box = ui.evaluate("""() => {
      const r = id => document.getElementById(id).getBoundingClientRect();
      const o = {t: {}, x: {}, w: {}};
      for (const id of ['save','bounce','phantom','missing','visit','detect','lb','rules','newgame'])
        { const b = r(id); o.t[id] = Math.round(b.top); o.x[id] = Math.round(b.x); }
      for (const id of ['action-main','dart-count-family','secondary-row','menu-row'])
        o.w[id] = Math.round(r(id).width);
      const c = document.getElementById('controls'), cs = getComputedStyle(c);
      o.avail = Math.round(c.getBoundingClientRect().width
                - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight));
      o.slotH = document.querySelector('#darts button').getBoundingClientRect().height;
      o.confirmH = r('save').height; o.rowH = r('bounce').height; o.menuH = r('lb').height;
      return o;
    }""")
    t = box["t"]
    assert len(set(t[i] for i in ('bounce', 'phantom', 'missing'))) == 1
    assert t["visit"] == t["detect"], "Clear and Detect share a row: %s" % t
    assert len(set(t[i] for i in ('lb', 'rules', 'newgame'))) == 1, "the menu is ONE row: %s" % t
    assert t["save"] < t["bounce"] < t["visit"] < t["lb"], "row order: %s" % t
    # ONE BIG column: every row starts at the same left edge and fills the panel width
    assert len(set(box["x"][i] for i in ('save', 'bounce', 'visit', 'lb'))) == 1
    for row, w in box["w"].items():
        assert w >= box["avail"] - 2, "%s does not fill the panel: %spx of %spx" % (row, w, box["avail"])
    # Confirm is the big one; the slots are the block that soaks up the height
    assert box["confirmH"] >= box["rowH"] * 1.4, box
    assert box["rowH"] >= 46 and box["menuH"] >= 46, box
    assert box["slotH"] >= box["confirmH"], "the dart slots must take the leftover: %s" % box


def test_portrait_action_cluster_keeps_two_columns(ui):
    """The wrap is landscape-only: portrait keeps a 2-col cluster. On the tall tier
    the left column is corrections over Clear/Detect, the right column is Confirm over
    both rows."""
    _in_game(ui)
    ui.set_viewport_size({"width": 1200, "height": 1920})
    ui.wait_for_timeout(150)
    ui.evaluate("""() => ['bounce','phantom','missing','detect','save']
                     .forEach(i => document.getElementById(i).classList.remove('hidden'))""")
    box = ui.evaluate("""() => {
      const r = id => document.getElementById(id).getBoundingClientRect();
      const R = id => { const b = r(id); return {t: Math.round(b.top), b: Math.round(b.bottom),
                                                 l: Math.round(b.left), r: Math.round(b.right)}; };
      return {bounce: R('bounce'), detect: R('detect'), save: R('save'), lb: R('lb'), ng: R('newgame'),
              status: R('status-bar'), darts: R('darts')};
    }""")
    assert box["lb"]["t"] == box["ng"]["t"], "the menu is one row: %s" % box
    assert box["detect"]["t"] >= box["bounce"]["b"], "Clear/Detect sit under the corrections: %s" % box
    assert box["detect"]["r"] <= box["save"]["l"], "Confirm is the right column: %s" % box
    assert abs(box["save"]["t"] - box["bounce"]["t"]) <= 1 and abs(box["save"]["b"] - box["detect"]["b"]) <= 1, (
        "Confirm spans both small rows: %s" % box)
    assert box["save"]["b"] <= box["lb"]["t"], "the button rows end on the menu row: %s" % box
    # the status sits under the slots, in Confirm's column
    assert box["status"]["t"] >= box["darts"]["b"] and abs(box["status"]["l"] - box["save"]["l"]) <= 1, box


def test_portrait_rows_grow_and_lower_rows_are_half(ui):
    """+ a portrait uses the leftover height.
    The lower two rows (Bounce… / Leaderboard…) are about half of Confirm/Clear
    so the dart slots can grow."""
    _in_game(ui)
    ui.set_viewport_size({"width": 1200, "height": 1920})
    ui.wait_for_timeout(150)
    ui.evaluate("""() => ['bounce','phantom','missing','detect']
                     .forEach(i => document.getElementById(i).classList.remove('hidden'))""")
    box = ui.evaluate("""() => {
      const r = id => document.getElementById(id).getBoundingClientRect();
      return {slotH: document.querySelector('#darts button').getBoundingClientRect().height,
              statusH: r('status-bar').height, primaryH: r('save').height,
              compactH: r('newgame').height,
              boardH: r('board-col').height, ctlH: r('controls').height};
    }""")
    assert abs(box["boardH"] - 1200) <= 4, "portrait board is not width-bound square: %s" % box
    assert box["ctlH"] >= 500, "portrait controls do not take the board's leftover: %s" % box
    half = box["compactH"] / max(1.0, box["primaryH"])
    assert 0.35 <= half <= 0.70, (
        "lower rows should be ~half of Confirm: %s (ratio %.2f)" % (box, half))
    for name in ("slotH", "statusH"):
        ratio = box[name] / max(1.0, box["compactH"])
        assert ratio >= 1.4, (
            "%s should dwarf a compact row: %.0f vs %.0f (ratio %.2f)"
            % (name, box[name], box["compactH"], ratio))


def test_dart_slots_stretch_when_the_objective_hides(ui):
    """In modes that hide the objective
    box (match501 &c.) the slots take its column — no dead 4th track. Landscape: the
    full row. Tall portrait: the row they share with the status."""
    from .test_modes import start_mode
    start_mode(ui, "match501")
    expect(ui.locator("#objective")).to_be_hidden()          # the new game is drawn, not only started
    for vp in ({"width": 1920, "height": 1200}, {"width": 1200, "height": 1920}):
        ui.set_viewport_size(vp)
        ui.wait_for_timeout(150)
        box = ui.evaluate("""() => {
          const d = document.getElementById('darts').getBoundingClientRect();
          // with no score box the slots take the panel's full width, in both orientations
          // (the score box sits beside them in portrait, above them in landscape)
          const c = document.getElementById('controls'), cs = getComputedStyle(c);
          const right = c.getBoundingClientRect().right - parseFloat(cs.paddingRight);
          const obj = document.getElementById('objective');
          const sb = document.getElementById('status-bar').getBoundingClientRect();
          const left = c.getBoundingClientRect().left + parseFloat(cs.paddingLeft);
          return {dr: Math.round(d.right), rr: Math.round(right), dl: Math.round(d.left), ll: Math.round(left),
                  sl: Math.round(sb.left), sr: Math.round(sb.right),
                  objHidden: obj.classList.contains('hidden'),
                  objDisplay: getComputedStyle(obj).display};
        }""")
        assert box["objHidden"] and box["objDisplay"] == "none", box
        if vp["height"] > vp["width"]:
            # tall portrait: slots | status share the row — together they reach both edges
            assert abs(box["sr"] - box["rr"]) <= 2 and 0 < box["sl"] - box["dr"] <= 12, (
                "slots + status do not fill the row at %s: %s" % (vp, box))
            assert abs(box["dl"] - box["ll"]) <= 2, "slots do not start at the row edge: %s" % box
        else:
            assert abs(box["dr"] - box["rr"]) <= 2, (
                "slots stop short of the row edge at %s: %s" % (vp, box))


# The tablet's *usable* CSS viewport, not the
# panel's 800×1280 / 1280×800 marketing size — Android chrome eats ~168px.
SM_T510_PORTRAIT = {"width": 800, "height": 1112}
SM_T510_LANDSCAPE = {"width": 1280, "height": 632}


def test_aux_buttons_do_not_overlap_on_the_tablet(ui):
    """Half-height rows must not paint over each other.

    0.9.60 left min-height:--ctrl-h on every stretched button and a 1.75rem
    floor on the aux tracks. On the SM-T510 leftover (501 player cards eat
    another ~64px) that overflowed the cluster and the compact rows collided.
    """
    from .test_modes import start_mode
    start_mode(ui, "match501")
    ids = ['bounce', 'phantom', 'missing', 'detect',
           'lb', 'calib', 'fb', 'rules', 'settings', 'newgame', 'repeatgame']
    for vp in (SM_T510_PORTRAIT, SM_T510_LANDSCAPE):
        ui.set_viewport_size(vp)
        ui.wait_for_timeout(150)
        ui.evaluate("""() => ['bounce','phantom','missing','detect']
                         .forEach(i => document.getElementById(i).classList.remove('hidden'))""")
        hits = ui.evaluate(
            """(ids) => {
              const boxes = ids.map(id => {
                const b = document.getElementById(id).getBoundingClientRect();
                return {id, t:b.top, b:b.bottom, l:b.left, r:b.right};
              });
              const ov = [];
              for (let i = 0; i < boxes.length; i++) {
                for (let j = i + 1; j < boxes.length; j++) {
                  const a = boxes[i], c = boxes[j];
                  if (a.l < c.r - 1 && c.l < a.r - 1 && a.t < c.b - 1 && c.t < a.b - 1)
                    ov.push(a.id + '+' + c.id);
                }
              }
              return ov;
            }""",
            ids)
        assert hits == [], "aux buttons overlap at %sx%s: %s" % (
            vp["width"], vp["height"], hits)
        min_h = ui.evaluate(
            """(ids) => Math.min(...ids.map(id =>
                document.getElementById(id).getBoundingClientRect().height))""",
            ids)
        assert min_h >= 24, (
            "compact rows collapsed at %sx%s: min height %.1f"
            % (vp["width"], vp["height"], min_h))


def test_no_cluster_button_text_overflows_at_any_size(ui):
    """a font must NEVER leave its button ("🏆Leaderboar" clipped in
    a narrow portrait window). The mechanism is width-driven: cqw-scaled fonts + the
    word hiding below the width where even the floor overflows. This sweeps viewports
    in both orientations and asserts no visible cluster button clips horizontally."""
    _in_game(ui)
    for vp in ({"width": 1920, "height": 1200}, {"width": 1280, "height": 800},
               {"width": 1280, "height": 632},
               {"width": 1200, "height": 1920}, {"width": 800, "height": 1280},
               {"width": 800, "height": 1112},
               {"width": 700, "height": 1100}, {"width": 640, "height": 1000}):
        ui.set_viewport_size(vp)
        ui.wait_for_timeout(150)
        ui.evaluate("""() => ['bounce','phantom','missing','detect']
                         .forEach(i => document.getElementById(i).classList.remove('hidden'))""")
        bad = ui.evaluate("""() => [...document.querySelectorAll('#action-cluster button')]
          .filter(b => b.offsetParent !== null && !b.classList.contains('hidden'))
          .filter(b => b.scrollWidth > b.clientWidth + 1)
          .map(b => (b.id || b.textContent.trim()) + ': ' + b.scrollWidth + '>' + b.clientWidth)""")
        assert bad == [], "text overflows its button at %sx%s: %s" % (
            vp["width"], vp["height"], bad)


def test_dart_slots_share_the_row_with_a_visible_objective(ui):
    """Count-Up keeps the score box: the slots must never cover it — it sits above them in
    landscape and beside them in portrait."""
    _in_game(ui)
    for vp in ({"width": 1280, "height": 800}, {"width": 800, "height": 1280}):
        ui.set_viewport_size(vp)
        ui.wait_for_timeout(150)
        box = ui.evaluate("""() => {
          const d = document.getElementById('darts').getBoundingClientRect();
          const o = document.getElementById('objective').getBoundingClientRect();
          const apart = o.bottom <= d.top + 1 || o.right <= d.left + 1 || d.right <= o.left + 1;
          return {visible: o.width > 0 && o.height > 0, apart, o: [o.left, o.top, o.right, o.bottom].map(Math.round),
                  d: [d.left, d.top, d.right, d.bottom].map(Math.round)};
        }""")
        assert box["visible"], "Count-Up lost its score box: %s" % box
        assert box["apart"], "slots overlap the score box: %s" % box


def test_see_results_is_hidden_mid_game(ui):
    """#results is a recap entry, not a permanent extra row. CSS must not override .hidden."""
    _in_game(ui)
    expect(ui.locator("#results")).to_be_hidden()
    expect(ui.locator("#save")).to_be_visible()
    expect(ui.locator("#detect")).to_be_hidden()


def test_see_results_replaces_confirm_when_game_is_over(ui):
    """Finished game: See results takes the Confirm/Clear slot — no extra row."""
    import json
    from urllib.parse import urlparse

    _in_game(ui)
    u = urlparse(ui.url)
    live = ui.request.get("%s://%s/status" % (u.scheme, u.netloc)).json()
    live["is_over"] = True
    live["rev"] = int(live.get("rev") or 0) + 50
    body = json.dumps(live)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    expect(ui.locator("#results")).to_be_visible(timeout=5_000)
    expect(ui.locator("#save")).to_be_hidden()
    expect(ui.locator("#visit")).to_be_hidden()


def test_status_bar_and_fixed_overlays_still_exist(ui):
    expect(ui.locator("#status-bar")).to_have_count(1)
    expect(ui.locator("#stale-tab-banner")).to_have_count(1)
    expect(ui.locator("#ocd-view-bar")).to_have_count(1)
    expect(ui.locator("#fs-toggle")).to_have_count(1)


def test_see_results_and_revert_pull_share_one_row(ui):
    """a 'see results and revert pull could go to one row'.

    Revert-pull repurposes the #save slot and unhides it, so a full-width See results pushed
    it onto its own row. When both are up they must sit side by side, on one row.
    """
    import json
    from urllib.parse import urlparse

    _in_game(ui)
    ui.set_viewport_size({"width": 1200, "height": 1920})
    u = urlparse(ui.url)
    live = ui.request.get("%s://%s/status" % (u.scheme, u.netloc)).json()
    live["is_over"] = True
    live["resumable"] = True          # what an executed takeout leaves behind
    live["disputed"] = False          # a live dispute outranks revert-pull for the slot
    live["rev"] = int(live.get("rev") or 0) + 50
    body = json.dumps(live)

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=body)

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    expect(ui.locator("#results")).to_be_visible(timeout=5_000)
    expect(ui.locator("#save")).to_be_visible(timeout=5_000)

    box = ui.evaluate(
        "() => { const r = document.getElementById('results'), s = document.getElementById('save');"
        "  const rb = r.getBoundingClientRect(), sb = s.getBoundingClientRect();"
        "  return {sameRow: Math.abs(rb.top - sb.top) < 4, saveText: s.textContent,"
        "          resultsRight: rb.right, saveLeft: sb.left}; }")
    assert box["saveText"].strip().endswith("Revert pull"), (
        "the paired slot is not revert-pull: %r" % box["saveText"])
    assert box["sameRow"], "See results and Revert pull are still on separate rows: %s" % box
    assert box["resultsRight"] <= box["saveLeft"] + 4, "the two overlap: %s" % box


def test_revert_pull_is_orange_and_gives_the_slot_back_to_confirm(ui):
    """Revert pull is orange (warn), never Confirm's fill; Confirm is the brand
    accent; it used to be green."""
    import json
    from urllib.parse import urlparse

    _in_game(ui)
    u = urlparse(ui.url)
    live = ui.request.get("%s://%s/status" % (u.scheme, u.netloc)).json()
    live.update(disputed=False, resumable=True, rev=int(live.get("rev") or 0) + 50)
    view = {"body": json.dumps(live)}

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=view["body"])

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    save = ui.locator("#save")
    expect(save).to_contain_text("Revert pull", timeout=5_000)
    expect(save).to_have_class(re.compile(r"\bbg-warn\b"))
    expect(save).not_to_have_class(re.compile(r"\bbg-(ok|accent)\b"))
    orange = save.evaluate("el => getComputedStyle(el).backgroundColor")
    assert orange not in ("rgba(0, 0, 0, 0)", ""), "bg-warn is purged from the built sheet"

    live.update(resumable=False, rev=live["rev"] + 1)
    view["body"] = json.dumps(live)
    expect(save).not_to_contain_text("Revert pull", timeout=5_000)
    expect(save).to_have_class(re.compile(r"\bbg-accent\b"))         # Confirm is the brand fill
    expect(save).to_have_class(re.compile(r"\btext-accent-contrast\b"))
    expect(save).not_to_have_class(re.compile(r"\bbg-warn\b"))
    ui.unroute_all(behavior="wait")


@pytest.mark.parametrize("vp", [(1280, 800), (1280, 632), (800, 1280), (800, 1112)])
def test_panel_rows_hold_their_floors_on_the_tablet(ui, vp):
    """The four viewports of the SM-T510 (fullscreen app and Chrome, both orientations). The
    panel grid gives every row minmax(floor, share): no button under 46 px (a Chrome's 632 / 1112 heights had 27–44 px rows before the floors), nothing overflowing the
    panel, and the button rows on its bottom edge with the notice line above them ("the button rows should always be attached to the bottom")."""
    _in_game(ui)
    ui.set_viewport_size({"width": vp[0], "height": vp[1]})
    ui.wait_for_timeout(150)
    ui.evaluate("""() => { ['bounce','phantom','missing','detect']
        .forEach(i => document.getElementById(i).classList.remove('hidden'));
        document.getElementById('drift').textContent = 'no detection model yet'; }""")
    ui.wait_for_timeout(100)
    box = ui.evaluate("""() => {
      const c = document.getElementById('controls'), cr = c.getBoundingClientRect();
      const pb = parseFloat(getComputedStyle(c).paddingBottom);
      const vis = e => getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().height > 1;
      const btns = [...c.querySelectorAll('.ctl-btn')].filter(vis);
      const rows = [...c.querySelectorAll('.ctl-row')].filter(vis);
      return {
        small: btns.filter(b => b.getBoundingClientRect().height < 45.5)
                   .map(b => b.id + ':' + Math.round(b.getBoundingClientRect().height)),
        clipped: btns.filter(b => b.scrollWidth > b.clientWidth + 1).map(b => b.id),
        over: Math.round(c.scrollHeight - c.clientHeight),
        below: Math.round(cr.bottom - pb - Math.max(...rows.map(r => r.getBoundingClientRect().bottom))),
        noteInCell: document.getElementById('status-bar').contains(document.getElementById('drift')),
        slot: Math.round(document.querySelector('#darts button').getBoundingClientRect().height),
      };
    }""")
    assert not box["small"], "buttons under the 46px floor at %sx%s: %s" % (vp[0], vp[1], box["small"])
    assert not box["clipped"], "labels leave their button: %s" % box["clipped"]
    assert box["over"] <= 0, "the panel overflows by %spx" % box["over"]
    assert abs(box["below"]) <= 1, "button rows are not on the bottom edge: %spx" % box["below"]
    # the notice is said inside the status cell, never a row of its own,
    # so it can neither sit under the buttons nor between them
    assert box["noteInCell"], "the notice left the status cell"
    assert box["slot"] >= 55, "dart slots under their floor: %spx" % box["slot"]


@pytest.mark.parametrize("vp,shown", [((1280, 800), True), ((1280, 632), False),
                                      ((800, 1280), True), ((800, 1112), False)])
def test_the_chalkboard_leads_the_panel_where_it_has_room(ui, vp, shown):
    """The chalkboard. It is the one flexible block of
    the tall landscape tier (the dart slots drop to their floor), it shows whole rows of a
    two-player leg, and it costs the button rows nothing. Chrome's 632 px and portrait have no
    room for three rows: there it is absent, not squeezed.
    tall portrait (the wrapper app, 800×1280): "an extension or even merge
    on top of the score" — there it is the upper part of the score box, one box, with the dart
    slots beside it. Chrome's 1112 px portrait stays without."""
    import json
    from urllib.parse import urlparse

    _in_game(ui)
    ui.set_viewport_size({"width": vp[0], "height": vp[1]})
    u = urlparse(ui.url)
    live = ui.request.get("%s://%s/status" % (u.scheme, u.netloc)).json()
    rows = [[60, 441, 0], [0, 441, 1], [100, 341, 0], [45, 296, 0]]
    live.update(rev=int(live.get("rev") or 0) + 50, chalk={"leg": 1, "cols": [
        {"name": "Alice", "start": 501, "n": 4, "rows": rows},
        {"name": "Owen", "start": 501, "n": 4, "rows": rows}]})

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps(live))

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.wait_for_selector("#chalk .ch-row", state="attached", timeout=5_000)
    ui.wait_for_timeout(150)
    box = ui.evaluate("""() => {
      const c = document.getElementById('controls'), cr = c.getBoundingClientRect();
      const k = document.getElementById('chalk'), kr = k.getBoundingClientRect();
      const pb = parseFloat(getComputedStyle(c).paddingBottom);
      const vis = e => getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().height > 1;
      const rows = [...c.querySelectorAll('.ctl-row')].filter(vis);
      const whole = [...k.querySelectorAll('.ch-rows')].map(q => { const b = q.getBoundingClientRect();
        return [...q.children].filter(e => e.getBoundingClientRect().top >= b.top - 0.5).length; });
      return {
        shown: vis(k), first: vis(k) && [...c.children].filter(vis)
          .every(e => e === k || e.getBoundingClientRect().top >= kr.bottom - 1),
        h: Math.round(kr.height), rowsH: Math.round(k.querySelector('.ch-rows').getBoundingClientRect().height),
        whole: Math.min(...whole), bust: (k.querySelector('.is-bust') || {}).textContent || '',
        over: Math.round(c.scrollHeight - c.clientHeight),
        below: Math.round(cr.bottom - pb - Math.max(...rows.map(r => r.getBoundingClientRect().bottom))),
        small: [...c.querySelectorAll('.ctl-btn')].filter(vis)
          .filter(b => b.getBoundingClientRect().height < 45.5).map(b => b.id),
        slot: Math.round(document.querySelector('#darts button').getBoundingClientRect().height),
        obj: (r => ({t: Math.round(r.top), l: Math.round(r.left), r: Math.round(r.right)}))(
          document.getElementById('objective').getBoundingClientRect()),
        k: {t: Math.round(kr.top), b: Math.round(kr.bottom), l: Math.round(kr.left), r: Math.round(kr.right)},
        dartsL: Math.round(document.getElementById('darts').getBoundingClientRect().left),
        dartsT: Math.round(document.getElementById('darts').getBoundingClientRect().top),
      };
    }""")
    ui.unroute_all(behavior="wait")
    assert box["shown"] is shown, "chalkboard shown=%s at %sx%s" % (box["shown"], vp[0], vp[1])
    assert box["over"] <= 0, "the panel overflows by %spx" % box["over"]
    assert abs(box["below"]) <= 1, "button rows are not on the bottom edge: %spx" % box["below"]
    assert not box["small"], "buttons under the 46px floor: %s" % box["small"]
    assert box["slot"] >= 55, "dart slots under their floor: %spx" % box["slot"]
    if shown and vp[1] > vp[0]:
        k, o = box["k"], box["obj"]
        assert o["t"] == k["b"] and o["l"] == k["l"] and o["r"] == k["r"], (
            "the chalkboard is not one box with the score: %s" % box)
        assert box["dartsL"] >= k["r"] and box["dartsT"] == k["t"], "the slots are not beside it: %s" % box
    elif shown:
        assert box["first"], "something sits above the chalkboard"
    if shown:
        assert box["whole"] >= 3, "fewer than three whole rows: %s" % box
        # the visits only: what is left is the card's
        assert "bust" in box["bust"].lower() and "441" not in box["bust"], box["bust"]


@pytest.mark.parametrize("vp", [(800, 1280), (1280, 800)])
def test_the_chalkboard_keeps_more_visits_in_view(ui, vp):
    """Shrink the font size of the whiteboard to get more previous scores on it. The past
    visits get the small size, the newest keeps the big one (the number being checked is
    still read from the oche): five whole rows of an eight-visit leg where three fitted."""
    import json
    from urllib.parse import urlparse

    _in_game(ui)
    ui.set_viewport_size({"width": vp[0], "height": vp[1]})
    u = urlparse(ui.url)
    live = ui.request.get("%s://%s/status" % (u.scheme, u.netloc)).json()
    left, rows = 501, []
    for sc in (60, 45, 100, 26, 81, 41, 60, 85):
        left -= sc
        rows.append([sc, left, 0])
    live.update(rev=int(live.get("rev") or 0) + 50, chalk={"leg": 1, "cols": [
        {"name": "Alice", "start": 501, "n": 8, "rows": rows},
        {"name": "Owen", "start": 501, "n": 8, "rows": rows}]})

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps(live))

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.wait_for_selector("#chalk .ch-row", state="attached", timeout=5_000)
    ui.wait_for_timeout(150)
    box = ui.evaluate("""() => {
      const k = document.getElementById('chalk');
      const q = k.querySelector('.ch-rows'), b = q.getBoundingClientRect();
      const kids = [...q.children];
      const fs = e => parseFloat(getComputedStyle(e).fontSize);
      return {
        whole: kids.filter(e => e.getBoundingClientRect().top >= b.top - 0.5).length,
        newest: fs(kids[kids.length - 1]), old: fs(kids[0]),
        clipped: kids.filter(e => e.scrollWidth > e.clientWidth + 1).length,
      };
    }""")
    ui.unroute_all(behavior="wait")
    assert box["whole"] >= 5, "fewer than five whole rows of an eight-visit leg: %s" % box
    assert box["newest"] > box["old"], "the newest visit is not the big one: %s" % box
    assert box["newest"] >= 24, "the newest visit shrank: %s" % box
    assert not box["clipped"], "a row's text leaves its box: %s" % box


@pytest.mark.parametrize("gone", [(), ("fam",), ("sec",), ("main",), ("fam", "sec"), ("fam", "main"),
                                  ("sec", "main")])
def test_tall_portrait_rows_leave_no_hole_and_never_overlap(ui, gone):
    """Tall portrait (800×1280): Confirm spans two rows beside the corrections and
    Clear/Detect. Which of the three rows exist changes with the state (start of a game has no
    corrections, game over has no Clear, "Darts pulled" has no Confirm) — whatever is left
    fills the block: no overlap, no empty half, nothing over the edge."""
    _in_game(ui)
    ui.set_viewport_size({"width": 800, "height": 1280})
    ui.wait_for_timeout(120)
    box = ui.evaluate("""(gone) => {
      const rows = {fam: 'dart-count-family', sec: 'secondary-row', main: 'action-main'};
      const btn = {fam: ['bounce','phantom','missing'], sec: ['detect'], main: ['save']};
      for (const k in rows) {
        const on = !gone.includes(k);
        document.querySelectorAll('#' + rows[k] + '>.ctl-btn').forEach(b => b.classList.add('hidden'));
        if (on) btn[k].forEach(i => document.getElementById(i).classList.remove('hidden'));
      }
      const c = document.getElementById('controls'), cs = getComputedStyle(c), cr = c.getBoundingClientRect();
      const vis = e => getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().height > 1;
      const kids = [...c.children].filter(vis).map(e => ({id: e.id, r: e.getBoundingClientRect()}));
      const ov = [];
      for (let i = 0; i < kids.length; i++) for (let j = i + 1; j < kids.length; j++) {
        const a = kids[i].r, b = kids[j].r;
        if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1)
          ov.push(kids[i].id + ' x ' + kids[j].id); }
      const L = cr.left + parseFloat(cs.paddingLeft), R = cr.right - parseFloat(cs.paddingRight);
      const act = kids.filter(k => Object.values(rows).includes(k.id));
      const menuTop = document.getElementById('menu-row').getBoundingClientRect().top;
      // every horizontal line through the action block is covered edge to edge
      const bottom = Math.max(...act.map(k => k.r.bottom));
      const holes = [];
      // sampled just inside each row's top and bottom edge: never in the gap between two rows
      for (const y of act.flatMap(k => [k.r.top + 10, k.r.bottom - 10])) {
        const on = act.filter(k => k.r.top <= y && k.r.bottom >= y);
        const l = Math.min(...on.map(k => k.r.left)), r = Math.max(...on.map(k => k.r.right));
        if (Math.abs(l - L) > 2 || Math.abs(r - R) > 2) holes.push(Math.round(y)); }
      return {ov, holes, over: Math.round(c.scrollHeight - c.clientHeight),
              gap: Math.round(menuTop - bottom),
              small: [...c.querySelectorAll('.ctl-btn')].filter(vis)
                .filter(b => b.getBoundingClientRect().height < 45.5).map(b => b.id)};
    }""", list(gone))
    assert not box["ov"], "blocks overlap without %s: %s" % (gone, box["ov"])
    assert not box["holes"], "an empty half beside a button row without %s: %s" % (gone, box["holes"])
    assert box["over"] <= 0, "the panel overflows by %spx without %s" % (box["over"], gone)
    assert 0 <= box["gap"] <= 12, "the button rows are not on the menu row without %s: %s" % (gone, box)
    assert not box["small"], "buttons under the 46px floor without %s: %s" % (gone, box["small"])
