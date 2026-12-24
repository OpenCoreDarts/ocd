"""Visits sheet + chalk probe against a RUNNING design harness.

Start it on the second-harness ports first:
  DESIGN_RELOAD=0 DESIGN_PORT=8010 TRAINER_API=http://127.0.0.1:8010 VITE_PORT=5174 ./design/dev.sh
then: python3 -m design.visit_sheet_probe [OUT] (default design/out/visit-sheet, gitignored)
Screenshots + measurements.json (sheet vs card rects/radii/borders, chalk row visibility,
every struck element, whether the sheet survives another seat's darts)."""
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

API = "http://127.0.0.1:8010"
UI = "http://127.0.0.1:5174/"
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent / "out" / "visit-sheet")
OUT.mkdir(parents=True, exist_ok=True)
VIEWS = {"portrait": (800, 1280), "landscape": (1280, 800), "phone": (412, 915), "land701": (1280, 701)}
RESULTS = {}


def post(path):
    req = urllib.request.Request(API + path, method="POST")
    try:
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"error": e.code, "body": e.read().decode()}


MEASURE_SHEET = r"""
(seat) => {
  const card = document.querySelector('#match-board [data-vs-seat="'+seat+'"], #match-ui-root [data-vs-seat="'+seat+'"]');
  const sheet = document.querySelector('#vs-host .vs-sheet');
  const r = (el) => { if(!el) return null; const b = el.getBoundingClientRect(); return {l:b.left,t:b.top,r:b.right,b:b.bottom,w:b.width,h:b.height}; };
  const cs = (el) => { if(!el) return null; const c = getComputedStyle(el);
    return {radius:[c.borderTopLeftRadius,c.borderTopRightRadius,c.borderBottomRightRadius,c.borderBottomLeftRadius],
            border:[c.borderTopWidth+' '+c.borderTopStyle+' '+c.borderTopColor, c.borderRightWidth+' '+c.borderRightColor,
                    c.borderBottomWidth+' '+c.borderBottomColor, c.borderLeftWidth+' '+c.borderLeftColor],
            bg:c.backgroundColor, shadow:c.boxShadow, outline:c.outlineWidth+' '+c.outlineStyle}; };
  const line = sheet && sheet.querySelector('.vs-line');
  const out = {card:r(card), cardStyle:cs(card), sheet:r(sheet), sheetStyle:cs(sheet),
    dir: sheet ? sheet.dataset.dir : null, cardClass: card ? card.className : null,
    cardText: card ? card.innerText.replace(/\s+/g,' ').trim() : null,
    vsLine: line ? line.textContent : null, vsHead: sheet && sheet.querySelector('.vs-head') ? sheet.querySelector('.vs-head').textContent : null,
    rows: sheet ? sheet.querySelectorAll('.vs-d').length : 0};
  if (card && sheet) {
    const c = card.getBoundingClientRect(), s = sheet.getBoundingClientRect();
    out.dl = s.left - c.left; out.dr = s.right - c.right;
    out.gap = out.dir === 'up' ? c.top - s.bottom : s.top - c.bottom;
  }
  return out;
}
"""

MEASURE_CHALK = r"""
() => {
  const ch = document.getElementById('chalk');
  const r = (el) => { const b = el.getBoundingClientRect(); return {t:+b.top.toFixed(1), b:+b.bottom.toFixed(1), h:+b.height.toFixed(1)}; };
  const out = {chalkVisible: !!ch && getComputedStyle(ch).display !== 'none' && !ch.classList.contains('hidden'),
               chalk: ch ? r(ch) : null, cols: []};
  for (const id of ['objective','darts','status-bar','match-board']) { const e = document.getElementById(id); if (e) out[id] = r(e); }
  out.plan = Array.from(document.querySelectorAll('#darts *')).filter(e => e.children.length===0 && e.textContent.trim()).map(e => e.textContent.trim()).slice(0,8);
  if (ch) for (const col of ch.querySelectorAll('.ch-col')) {
    const rows = col.querySelector('.ch-rows'); const rb = rows.getBoundingClientRect();
    const rs = Array.from(rows.querySelectorAll('.ch-row')).map(x => { const b = x.getBoundingClientRect();
      const vis = Math.max(0, Math.min(b.bottom, rb.bottom) - Math.max(b.top, rb.top));
      return {cls: x.className, text: x.innerText.replace(/\s+/g,' ').trim(), t:+b.top.toFixed(1), b:+b.bottom.toFixed(1),
              visible: +(vis / b.height).toFixed(2),
              deco: getComputedStyle(x.lastElementChild).textDecorationLine}; });
    out.cols.push({head: col.querySelector('.ch-head').innerText.replace(/\s+/g,' '), rows: r(rows),
      scrollTop: rows.scrollTop, clientHeight: rows.clientHeight, scrollHeight: rows.scrollHeight, row: rs});
  }
  // hypothesis-free: every visible element (not only leaves: decoration is not inherited, a
  // struck parent draws over children that report none) with a line-through on the page
  out.struck = Array.from(document.querySelectorAll('body *')).filter(e => {
    const c = getComputedStyle(e);
    if (!c.textDecorationLine.includes('line-through')) return false;
    const b = e.getBoundingClientRect(); return b.width > 0 && b.height > 0 && c.visibility !== 'hidden';
  }).map(e => { const b = e.getBoundingClientRect(); return {id: e.id, cls: e.className, text: e.textContent.trim(), parent: e.parentElement.className, t:+b.top.toFixed(1), b:+b.bottom.toFixed(1)}; });
  return out;
}
"""


def wait_repaint(page, pred_js, timeout=5000):
    try:
        page.wait_for_function(pred_js, timeout=timeout)
        return True
    except Exception:
        return False


def open_page(br, view, scale=1):
    w, h = VIEWS[view]
    ctx = br.new_context(viewport={"width": w, "height": h}, device_scale_factor=scale, has_touch=True)
    page = ctx.new_page()
    page.goto(UI, wait_until="domcontentloaded")
    page.wait_for_selector("[data-vs-seat]", timeout=15000)
    page.wait_for_timeout(1200)
    return ctx, page


def shot_sheet(br, scen, view, seat, tag):
    ctx, page = open_page(br, view, scale=2)
    page.click('[data-vs-seat="%d"]' % seat)
    page.wait_for_selector("#vs-host .vs-sheet", timeout=5000)
    page.wait_for_timeout(300)
    m = page.evaluate(MEASURE_SHEET, seat)
    f = OUT / ("%s-%s-seat%d.png" % (tag, view, seat))
    page.screenshot(path=str(f))
    # the seam, zoomed: 120 px either side of the card's top (or bottom) edge across the card
    c = m["card"]
    if c:
        y = c["t"] if m["dir"] == "up" else c["b"]
        clip = {"x": max(0, c["l"] - 16), "y": max(0, y - 60), "width": min(c["w"] + 32, VIEWS[view][0]), "height": 120}
        page.screenshot(path=str(OUT / ("%s-%s-seat%d-seam.png" % (tag, view, seat))), clip=clip)
    ctx.close()
    m["file"] = f.name
    return m


def main():
    with sync_playwright() as p:
        br = p.chromium.launch()
        # 1 + 2: sheet on each card
        for scen, tag, seats in (("match501-sheet", "a-match501", (0, 1)), ("x01-3p-sheet", "c-race3", (0, 1, 2))):
            post("/__design/scenario/" + scen)
            for view in ("portrait", "landscape", "phone"):
                for seat in seats:
                    RESULTS["sheet/%s/%s/%d" % (tag, view, seat)] = shot_sheet(br, scen, view, seat, tag)
        # 4: the chalk before / mid-visit / at the checkout
        for view in ("landscape", "land701", "portrait", "phone"):
            post("/__design/scenario/match501-sheet")
            ctx, page = open_page(br, view)
            RESULTS["chalk/%s/0-before-205" % view] = page.evaluate(MEASURE_CHALK)
            page.screenshot(path=str(OUT / ("b-chalk-%s-0-before.png" % view)))
            post("/__design/add-dart?seat=0&darts=T20")
            wait_repaint(page, "() => document.querySelectorAll('#darts .dart-slot, #darts [data-slot]').length >= 0")
            page.wait_for_timeout(1500)
            RESULTS["chalk/%s/1-held-T20-145" % view] = page.evaluate(MEASURE_CHALK)
            page.screenshot(path=str(OUT / ("b-chalk-%s-1-held-T20.png" % view)))
            ctx.close()
            post("/__design/scenario/match501-sheet-finish")
            ctx, page = open_page(br, view)
            RESULTS["chalk/%s/2-up-on-120" % view] = page.evaluate(MEASURE_CHALK)
            page.screenshot(path=str(OUT / ("b-chalk-%s-2-on-120.png" % view)))
            ctx.close()
        # solo chalk (tall portrait merges it onto the score box)
        for view in ("portrait", "landscape"):
            post("/__design/scenario/x01-solo-sheet")
            ctx, page = open_page_solo(br, view)
            RESULTS["solo/%s/0-205" % view] = page.evaluate(MEASURE_CHALK)
            page.screenshot(path=str(OUT / ("b-solo-%s-0-205.png" % view)))
            post("/__design/add-dart?seat=0&darts=T20")
            page.wait_for_timeout(1500)
            RESULTS["solo/%s/1-held-T20-145" % view] = page.evaluate(MEASURE_CHALK)
            page.screenshot(path=str(OUT / ("b-solo-%s-1-held-T20.png" % view)))
            post("/__design/add-visit?seat=0&darts=T20,S20")   # + the held T20: 140, 65 left
            page.wait_for_timeout(1500)
            RESULTS["solo/%s/2-pulled-65" % view] = page.evaluate(MEASURE_CHALK)
            page.screenshot(path=str(OUT / ("b-solo-%s-2-pulled-65.png" % view)))
            ctx.close()
        # 3: does the sheet survive the other player's visit? local and online
        for scen, tag, open_seat, other in (("match501-sheet", "local", 1, 0), ("online-sheet", "online", 0, 1)):
            for view in ("portrait", "landscape", "phone"):
                post("/__design/scenario/" + scen)
                ctx, page = open_page(br, view)
                page.click('[data-vs-seat="%d"]' % open_seat)
                page.wait_for_selector("#vs-host .vs-sheet", timeout=5000)
                page.screenshot(path=str(OUT / ("d-%s-%s-0-open.png" % (tag, view))))
                rec = {"open_before": True, "card_other_before": page.inner_text('[data-vs-seat="%d"]' % other)}
                if tag == "online":
                    post("/__design/add-dart?seat=%d&darts=S20" % other)
                    page.wait_for_timeout(1500)
                    rec["after_other_dart_open"] = page.locator("#vs-host .vs-sheet").count() == 1
                    page.screenshot(path=str(OUT / ("d-%s-%s-1-other-dart.png" % (tag, view))))
                post("/__design/add-visit?seat=%d&darts=S20,S5,S1" % other)
                page.wait_for_timeout(1800)
                rec["card_other_after"] = page.inner_text('[data-vs-seat="%d"]' % other)
                rec["repainted"] = rec["card_other_after"] != rec["card_other_before"]
                rec["after_other_visit_open"] = page.locator("#vs-host .vs-sheet").count() == 1
                page.screenshot(path=str(OUT / ("d-%s-%s-2-other-visit.png" % (tag, view))))
                RESULTS["stay/%s/%s" % (tag, view)] = rec
                ctx.close()
        br.close()
    (OUT / "measurements.json").write_text(json.dumps(RESULTS, indent=1))


def open_page_solo(br, view):
    w, h = VIEWS[view]
    ctx = br.new_context(viewport={"width": w, "height": h}, has_touch=True)
    page = ctx.new_page()
    page.goto(UI, wait_until="domcontentloaded")
    page.wait_for_selector("#chalk", state="attached", timeout=15000)
    page.wait_for_timeout(1500)
    return ctx, page


if __name__ == "__main__":
    main()
