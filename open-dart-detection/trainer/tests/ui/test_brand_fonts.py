"""The built board page: wordmark on the start screen, sign face on every score, stable score box.

Standing rule: HTTP, DOM ids and user-visible text only.
"""
import json
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect


def _post(page, path, body):
    u = urlparse(page.url)
    r = page.request.post(
        "%s://%s%s" % (u.scheme, u.netloc, path),
        headers={"Content-Type": "application/json"},
        data=json.dumps(body),
    )
    assert r.ok, (path, r.status, r.text())
    return r


def _in_game(page):
    _post(page, "/game/new", {"mode": "x01", "player": "Ann", "config": {"start": 501}})
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#gscore", timeout=10_000)


def test_the_start_heading_reads_ocd_trainer_and_shows_the_drawing(ui):
    heading = ui.get_by_role("heading", name="OCD Trainer")
    expect(heading).to_be_visible()
    mark = ui.locator("#start h1 .home-mark")
    bull = ui.locator("#start h1 .home-bull")
    assert mark.count() == 1
    assert bull.count() == 1
    shown = ui.evaluate("""() => {
      const mark = document.querySelector('#start h1 .home-mark');
      const bull = document.querySelector('#start h1 .home-bull');
      const vis = (e) => e && getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().width > 1;
      return {mark: vis(mark), bull: vis(bull), word: document.querySelector('#start h1 .home-view')?.textContent};
    }""")
    assert shown["word"] == "Trainer"
    assert shown["mark"] or shown["bull"], shown
    ui.set_viewport_size({"width": 360, "height": 740})
    narrow = ui.evaluate("""() => {
      const h1 = document.querySelector('#start h1');
      const mark = document.querySelector('#start h1 .home-mark');
      const bull = document.querySelector('#start h1 .home-bull');
      const vis = (e) => e && getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().width > 1;
      return {w: h1.getBoundingClientRect().width, mark: vis(mark), bull: vis(bull),
              row: h1.getBoundingClientRect().height};
    }""")
    assert narrow["w"] <= 360, narrow
    assert narrow["bull"] and not narrow["mark"], narrow
    assert narrow["row"] <= 48, narrow


def test_every_score_display_uses_the_sign_face(ui):
    _in_game(ui)
    ui.evaluate("() => document.fonts && document.fonts.ready")
    faces = ui.evaluate("""() => {
      const sels = ['#gscore', '.pcard-score', '.sc-score', '.bull-score', '#darts .slot-val'];
      const out = {};
      for (const sel of sels) {
        const el = document.querySelector(sel);
        out[sel] = el ? getComputedStyle(el).fontFamily : null;
      }
      return out;
    }""")
    sign = faces["#gscore"]
    assert sign and "Bungee" in sign, faces
    for sel in (".pcard-score", ".sc-score", ".bull-score", "#darts .slot-val"):
        if faces[sel]:
            assert "Bungee" in faces[sel], (sel, faces)


def test_the_score_box_keeps_its_width_between_501_180_111_and_1(ui):
    _in_game(ui)
    widths = ui.evaluate("""() => {
      const el = document.querySelector('#gscore');
      const keep = el.textContent;
      const out = {};
      for (const n of ['501', '180', '111', '1']) {
        el.textContent = n;
        out[n] = Math.round(el.getBoundingClientRect().width);
      }
      el.textContent = keep;
      return out;
    }""")
    assert len(set(widths.values())) == 1, widths


_BOUND = {
    "rev": 1, "mode": "match501", "player": "Ann", "is_over": False, "batch": True, "held": [],
    "state": {
        "game": "match501", "players": ["Ann", "Bob"], "remaining": [288, 486], "legs": [1, 2],
        "current": 0, "current_player": "Ann", "display_current": 0, "display_current_player": "Ann",
        "legs_to_win": 3, "score": 288, "darts": [6, 3], "three_dart_avg": [180.0, 115.5], "is_over": False,
    },
    "online": {
        "bound": True, "match_id": "m-fit", "hub_status": "live", "is_my_turn": True, "name": "Ann",
        "play_url": "https://ocdarts.com/match/m-fit", "headless_game_ui": True,
    },
    "calibration": {"id": None, "drift": None, "orientation_confirmed": True, "orientation_unconfirmed_cams": []},
}
_SIZES = [(1280, 800), (800, 1280), (390, 844), (360, 740)]


@pytest.mark.parametrize("size", _SIZES, ids=lambda s: "%dx%d" % s)
def test_an_online_card_shows_its_average_whole_beside_the_wider_score(ui, size):
    body = json.dumps(_BOUND)
    for path in ("**/status", "**/poll*"):
        ui.route(path, lambda route: route.fulfill(status=200, content_type="application/json", body=body))
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#match-ui-root [data-mu-seat='0'] [data-mu='avg']")).to_have_text("\u00d8 180.0", timeout=10_000)
    ui.evaluate("() => document.fonts.ready")
    seen = ui.evaluate("""() => {
      const card = document.querySelector("#match-ui-root [data-mu-seat='0']");
      const ink = (e) => { const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect(); };
      const metas = [...card.querySelectorAll('.sc-meta')].filter(e => e.textContent.trim());
      const score = ink(card.querySelector('.sc-score'));
      const legs = card.querySelector('.sc-legs');
      const left = legs && legs.textContent.trim() ? ink(legs).left : score.left;
      return {cut: metas.filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent),
              under: metas.filter(e => ink(e).right > left + 1).map(e => e.textContent),
              right: score.right - card.getBoundingClientRect().right};
    }""")
    assert seen["cut"] == [] and seen["under"] == [] and seen["right"] <= 0, seen


@pytest.mark.parametrize("size", _SIZES[1:], ids=lambda s: "%dx%d" % s)
def test_four_scores_stand_in_the_middle_of_their_cards(ui, size):
    _post(ui, "/game/new", {"mode": "match501", "config": {"start": 501, "players": ["Ann", "Bob", "Max", "Cat"]}})
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector(".pcard-score", timeout=10_000)
    ui.evaluate("() => document.fonts.ready")
    off = ui.evaluate("""() => [...document.querySelectorAll('.pcard')].map(card => {
      const r = document.createRange(); r.selectNodeContents(card.querySelector('.pcard-score'));
      const ink = r.getBoundingClientRect(), box = card.getBoundingClientRect();
      return Math.round((ink.left + ink.right) / 2 - (box.left + box.right) / 2);
    })""")
    assert len(off) == 4 and all(abs(d) <= 1 for d in off), off


def test_the_line_under_a_sign_is_text(ui):
    face = "e => getComputedStyle(e).fontFamily"
    assert "Bungee" in ui.locator("#show-guide").evaluate(face)
    assert "Bungee" not in ui.locator("#show-guide > span").evaluate(face)


def _rim(page):
    page.wait_for_function("() => document.querySelectorAll('#numbers text').length === 20", timeout=10_000)
    return page.evaluate("""() => [...document.querySelectorAll('#numbers text')].map(t => ({
      n: t.textContent, face: getComputedStyle(t).fontFamily, weight: getComputedStyle(t).fontWeight,
      box: (({x, y, width, height}) => ({x, y, width, height}))(t.getBBox())}))""")


def test_the_numbers_around_the_board_are_signs_and_the_labels_in_the_beds_are_text(ui):
    _in_game(ui)
    ui.evaluate("() => document.fonts.ready")
    rim = _rim(ui)
    assert len(rim) == 20
    for num in rim:
        assert num["face"].startswith("Bungee"), num
        assert num["weight"] == "400", num
        # Inside the drawing (-200..200) and clear of the double ring (170).
        b = num["box"]
        assert b["x"] >= -200 and b["x"] + b["width"] <= 200, num
        cx, cy = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        assert (cx * cx + cy * cy) ** 0.5 - b["width"] / 2 > 170 or abs(cy) > abs(cx), num
    beds = ui.evaluate("() => getComputedStyle(document.querySelector('#segs text')).fontFamily")
    assert "Bungee" not in beds, beds


def test_the_board_as_a_picture_shows_the_same_numbers(ui):
    """The picture is drawn once from the board; it must carry the page's faces, not a system font."""
    _in_game(ui)
    ui.evaluate("() => localStorage.setItem('dt_board_render', 'raster')")
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_function("""() => {
      const im = document.querySelector('#board-baked');
      return im && im.style.display !== 'none' && im.getAttribute('href');
    }""", timeout=15_000)
    ink = ui.evaluate("""async () => {
      const im = new Image();
      im.src = document.querySelector('#board-baked').getAttribute('href');
      await im.decode();
      const px = im.naturalWidth, k = px / 400, w = Math.round(30 * k), h = Math.round(20 * k);
      const count = (paint) => {
        const c = document.createElement('canvas'); c.width = w; c.height = h;
        const g = c.getContext('2d'); paint(g);
        const d = g.getImageData(0, 0, w, h).data;
        let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i] > 128) n++;
        return n;
      };
      const face = (family) => count(g => {
        g.font = '400 ' + 13 * k + 'px ' + family; g.textAlign = 'center';
        g.fillText('20', w / 2, h - 4 * k);
      });
      const family = getComputedStyle(document.querySelector('#numbers text')).fontFamily;
      return {shown: count(g => g.drawImage(im, -(200 - 15) * k, -(200 - 188 - 16) * k)),
              sign: face(family), system: face('sans-serif')};
    }""")
    assert abs(ink["shown"] - ink["sign"]) < 0.05 * ink["sign"], ink
    assert ink["sign"] > 1.3 * ink["system"], ink
