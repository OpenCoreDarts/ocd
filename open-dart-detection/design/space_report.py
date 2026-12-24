"""Space report: how much of the in-game control panel is NEEDED, and how much is air.

Why: the panel stretches every block until it is full, so "no empty"
space" is always true on the outside while the emptiness sits INSIDE the boxes — a 171 px
status box around one line of text. This script puts a number on it, for every scenario in
every orientation, so a layout proposal is judged by arithmetic and not by description.

The method, per block of the panel:
  has    the height the layout gives it today
  need   its FLOOR: the height its largest content takes at today's font, or the tap floor
         for a button — whichever is larger
  slack  has - need. The sum over the panel's rows is the BUDGET: what a new element (the
         scorer's chalkboard) could have without anything getting smaller than its floor.

Run (starts its own throwaway harness backend; never a rig):
    python3 -m design.space_report                 # every scenario, three screens
    python3 -m design.space_report --only x01-3p   # one scenario
    python3 -m design.space_report --ui http://127.0.0.1:5173 --api http://127.0.0.1:8000
The last form measures the WORKING TREE through a running ./design/dev.sh. Without --ui the
page is trainer/static/index.html, i.e. the last `npm run build`.

Output: design/out/space/index.html (+ report.json, shots/). A running harness serves it at
/__design/space/.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out" / "space"

# ── The floors that are RULES, not measurements. Change them here, re-run, compare. ─────────
# Tap floors, CSS px. 46 is the half-height row accepted on the
# SM-T510 (7.8 mm there); a primary action is twice a small row.
TAP_SMALL = 46
TAP_PRIMARY = 92
# Padding a text block keeps around its content, CSS px (top + bottom together).
TEXT_PAD = 16
# The longest fixed message the status box ever shows (render.ts PROMPT_STALE). The status
# floor is this text, unclamped, at the font the box uses today.
LONGEST_STATUS = ("⚠ board looks changed — camera nudged? pull ALL darts, then tap "
                  "🖐 Pulled — re-sync (or check 📷 Cameras)")

# Legibility from the oche. ASSUMPTIONS, stated so they can be argued with: the throw line is
# 2.37 m from the board; a capital letter is about 0.7 of the font size; signage practice puts
# "comfortable" at a letter height of distance/200 and "just readable" at distance/400.
OCHE_MM = 2370
CAP_RATIO = 0.7
COMFORT_DIV, READABLE_DIV = 200, 400

# name -> (width, height, CSS px per mm). px/mm: SM-T510 is 217.5 mm across 1280 CSS px.
# The phone figure is a typical 6.1" screen and is an assumption.
# ⚠ 1280x800 is the tablet's whole screen: the fullscreen OCD Board app. In the BROWSER the
# Android chrome eats about 168 px, leaving 1280x632 / 800x1112 — a layout
# that fits only the first is not done.
SCREENS = {
    "tablet-landscape": (1280, 800, 5.88),
    "tablet-landscape-browser": (1280, 632, 5.88),
    "tablet-portrait-browser": (800, 1112, 5.88),
    "tablet-portrait": (800, 1280, 5.88),
    "phone-portrait": (390, 844, 6.0),
}

MEASURE_JS = r"""
(cfg) => {
  const panel = document.getElementById('controls');
  if (!panel || panel.getBoundingClientRect().height < 10) return null;
  const vis = e => { if (!e) return false; const s = getComputedStyle(e);
    if (s.display === 'none' || s.visibility === 'hidden') return false;
    const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2; };
  const R = e => { const r = e.getBoundingClientRect();
    return {x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height)}; };
  // Vertical extent of the TEXT inside an element (not of its stretched box). A range rect is
  // the font's full content area (about 1.36 em), taller than the line the text is set on —
  // so each line counts as its own line-height, centred on the glyphs.
  const lineH = e => { const s = getComputedStyle(e), f = parseFloat(s.fontSize);
    const l = parseFloat(s.lineHeight); return isNaN(l) ? f * 1.2 : l; };
  const textSpan = (root) => { let top = Infinity, bot = -Infinity;
    const tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = tw.nextNode(); n; n = tw.nextNode()) {
      if (!n.textContent.trim() || !vis(n.parentElement)) continue;
      const lh = lineH(n.parentElement);
      const rg = document.createRange(); rg.selectNodeContents(n);
      for (const r of rg.getClientRects()) { if (r.height < 1) continue;
        const mid = (r.top + r.bottom) / 2;
        top = Math.min(top, mid - lh / 2); bot = Math.max(bot, mid + lh / 2); } }
    return bot > top ? Math.round(bot - top) : 0; };
  const fs = e => parseFloat(getComputedStyle(e).fontSize);
  const blocks = [];
  const add = (el, label, kind, need, extra) => blocks.push(Object.assign(
    {id: el.id || label, label, kind, need: Math.round(need)}, R(el), extra || {}));
  const q = id => document.getElementById(id);

  for (const [id, label] of [['match-board', 'player cards'], ['online-banner', 'online cards']])
    if (vis(q(id))) add(q(id), label, 'content', textSpan(q(id)) + cfg.pad);

  // a harness variant's chalkboard: it is what SPENDS the free height, so it needs all it has
  if (vis(q('design-chalk'))) add(q('design-chalk'), 'chalkboard', 'new', R(q('design-chalk')).h);

  const darts = q('darts');
  if (vis(darts)) { let h = 0, font = 0;
    for (const b of darts.querySelectorAll('button')) { const v = b.querySelector('.slot-val');
      if (v) { h = Math.max(h, textSpan(v)); font = Math.max(font, fs(v)); } }
    add(darts, 'dart slots', 'oche', h + cfg.pad, {font}); }
  const obj = q('objective');
  if (vis(obj)) add(obj, 'score', 'oche', textSpan(obj) + cfg.pad, {font: fs(q('gscore'))});

  const bar = q('status-bar'), msg = q('msg'), ready = q('ready');
  if (vis(bar)) {
    const now = msg.textContent, css = msg.style.cssText;
    const nowClipped = msg.scrollHeight > msg.clientHeight + 1;
    const nowNeed = (() => { msg.style.cssText = css + ';display:block;max-height:none;-webkit-line-clamp:unset;overflow:visible';
      const h = msg.scrollHeight; msg.style.cssText = css; return h; })();
    const font = fs(msg);
    msg.textContent = cfg.longest;
    msg.style.cssText = css + ';display:block;max-height:none;-webkit-line-clamp:unset;overflow:visible;font-size:' + font + 'px';
    const longest = msg.scrollHeight;
    msg.textContent = now; msg.style.cssText = css;
    add(bar, 'status box', 'status', Math.max(longest, textSpan(ready)) + cfg.pad,
        {font, now_need: nowNeed + cfg.pad, now_clipped: nowClipped, now_text: now.trim().slice(0, 60)});
  }
  for (const id of ['results', 'save', 'visit']) { const b = q(id);
    if (vis(b)) add(b, b.textContent.trim().slice(0, 24), 'primary', Math.max(cfg.tapPrimary, textSpan(b) + cfg.pad)); }
  const aux = q('action-aux');
  if (aux) for (const b of aux.querySelectorAll('button')) if (vis(b))
    add(b, (b.textContent.trim() || b.id).slice(0, 14), 'small', Math.max(cfg.tapSmall, textSpan(b) + 12));

  // anything in the panel whose text is cut off today
  const clipped = [];
  for (const e of panel.querySelectorAll('*')) {
    if (!vis(e) || ![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    const s = getComputedStyle(e); if (s.overflow === 'visible') continue;
    // Sideways by any amount; downwards only by half a line or more — a tight line-height
    // lets glyphs overhang their box by a few px without anything being cut off.
    if (e.scrollWidth > e.clientWidth + 1 || e.scrollHeight - e.clientHeight > lineH(e) / 2)
      clipped.push({id: e.id || e.className.toString().split(' ')[0] || e.tagName.toLowerCase(),
                    text: e.textContent.trim().slice(0, 50)}); }
  return {panel: R(panel), blocks, clipped};
}
"""

OVERLAY_JS = r"""
(blocks) => { for (const b of blocks) { const slack = b.h - b.need; if (slack < 6) continue;
  const d = document.createElement('div');
  d.style.cssText = `position:fixed;left:${b.x}px;top:${b.y + b.need}px;width:${b.w}px;height:${slack}px;` +
    'background:repeating-linear-gradient(45deg,rgba(255,59,212,.38) 0 6px,rgba(255,59,212,.12) 6px 12px);' +
    'outline:1px solid #ff3bd4;z-index:99999;pointer-events:none;color:#fff;font:bold 11px sans-serif;' +
    'display:flex;align-items:flex-end;justify-content:flex-end;padding:1px 3px;box-sizing:border-box;text-shadow:0 0 3px #000';
  d.textContent = b.w > 70 ? slack + ' px air' : '';
  document.body.appendChild(d); } }
"""


# ── arithmetic (pure — tested in design/tests/test_space_report.py) ─────────────────────────
def rows_from_blocks(blocks: list[dict]) -> list[dict]:
    """Group blocks that sit side by side into rows. A block joins a row when its vertical
    centre lies inside the row. A row HAS the tallest box in it and NEEDS the largest need:
    blocks in one row cannot be shrunk independently."""
    rows: list[dict] = []
    for b in sorted(blocks, key=lambda b: (b["y"], b["x"])):
        mid = b["y"] + b["h"] / 2
        for r in rows:
            if r["top"] <= mid <= r["bottom"]:
                r["blocks"].append(b)
                r["top"], r["bottom"] = min(r["top"], b["y"]), max(r["bottom"], b["y"] + b["h"])
                break
        else:
            rows.append({"top": b["y"], "bottom": b["y"] + b["h"], "blocks": [b]})
    for r in rows:
        r["has"] = r["bottom"] - r["top"]
        r["need"] = max(b["need"] for b in r["blocks"])
        r["slack"] = r["has"] - r["need"]
        r["label"] = " · ".join(dict.fromkeys(b["label"] for b in r["blocks"]))
    return rows


def budget(rows: list[dict]) -> dict:
    """Free height = what the rows hold beyond their floors. A row below its floor (negative
    slack: content is cut off today) is a DEBT and is reported apart — it must be paid out of
    the free height before anything new moves in."""
    free = sum(r["slack"] for r in rows if r["slack"] > 0)
    debt = -sum(r["slack"] for r in rows if r["slack"] < 0)
    return {"free": free, "debt": debt, "net": free - debt}


def legibility(font_px: float, px_per_mm: float) -> dict:
    """Capital-letter height in mm and how it reads from the oche (see the assumptions above)."""
    cap = font_px * CAP_RATIO / px_per_mm
    if cap >= OCHE_MM / COMFORT_DIV:
        word = "comfortable"
    elif cap >= OCHE_MM / READABLE_DIV:
        word = "readable"
    else:
        word = "too small"
    return {"cap_mm": round(cap, 1), "from_oche": word}


# ── running it ──────────────────────────────────────────────────────────────────────────────
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_backend() -> tuple[subprocess.Popen, str]:
    port = _free_port()
    env = dict(os.environ, DESIGN_PORT=str(port), DESIGN_RELOAD="0")
    proc = subprocess.Popen([sys.executable, "-m", "design.design_server"], cwd=str(HERE.parent),
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = "http://127.0.0.1:%d" % port
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/__design", timeout=0.5).read()
            return proc, base
        except OSError:
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError("design backend did not start")


def measure(api: str, ui: str, names: list[str], screens: dict, out: Path = OUT, variant: str = "") -> dict:
    from playwright.sync_api import sync_playwright
    cfg = {"pad": TEXT_PAD, "tapSmall": TAP_SMALL, "tapPrimary": TAP_PRIMARY, "longest": LONGEST_STATUS}
    shots = out / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    cases = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for name in names:
            urllib.request.urlopen(urllib.request.Request(
                api + "/__design/scenario/" + name, method="POST")).read()
            for screen, (w, h, ppm) in screens.items():
                page = browser.new_page(viewport={"width": w, "height": h})
                page.goto(ui + ("/?variant=" + variant if variant else ""), wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                data = page.evaluate(MEASURE_JS, cfg)
                if data:
                    for b in data["blocks"]:
                        if b["kind"] == "oche" and b.get("font"):
                            b.update(legibility(b["font"], ppm))
                    rows = rows_from_blocks(data["blocks"])
                    page.evaluate("document.getElementById('design-pick')?.remove()")
                    page.evaluate(OVERLAY_JS, data["blocks"])
                    shot = "%s--%s.png" % (name, screen)
                    page.screenshot(path=str(shots / shot))
                    cases.append({"scenario": name, "screen": screen, "panel": data["panel"],
                                  "rows": rows, "budget": budget(rows), "clipped": data["clipped"],
                                  "shot": "shots/" + shot})
                page.close()
        browser.close()
    return {"cases": cases, "floors": {"tap_small": TAP_SMALL, "tap_primary": TAP_PRIMARY,
                                       "text_pad": TEXT_PAD, "longest_status": LONGEST_STATUS}}


def render(report: dict, labels: dict[str, str], source: str) -> str:
    e = html.escape
    out = ["""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Panel space report</title>
<style>
 body{font:14px/1.45 system-ui,sans-serif;background:#12141f;color:#e6e8ee;margin:16px;max-width:1100px}
 h1{font-size:20px;margin:0 0 4px} h2{font-size:16px;margin:28px 0 6px;color:#00d4aa}
 p,li{color:#aab2c0;max-width:46rem} code{color:#e6e8ee}
 .tbl{overflow-x:auto} table{border-collapse:collapse;margin:8px 0;font-variant-numeric:tabular-nums}
 th,td{padding:4px 10px;border-bottom:1px solid #2a3046;text-align:right;white-space:nowrap}
 th:first-child,td:first-child{text-align:left} th{color:#aab2c0;font-weight:600}
 .bad{color:#ff7b7b;font-weight:700} .good{color:#5fe0a0;font-weight:700} .dim{color:#7d8698}
 img{max-width:100%;max-height:70vh;border:1px solid #2a3046;border-radius:8px;display:block;margin:8px 0}
 a{color:#7cc4ff}
</style></head><body>
<h1>Panel space report</h1>"""]
    out.append("<p>Measured on <code>%s</code>. For each block of the in-game panel: what the layout "
               "gives it (<b>has</b>), the least it can do with (<b>need</b>), and the difference "
               "(<b>air</b>). The pink hatching in each picture is that air. <b>Free</b> is the air of "
               "all rows together: the room a new element could take with nothing going below its "
               "floor. <b>Debt</b> is content that is cut off today.</p>" % e(source))
    f = report["floors"]
    out.append("<ul><li>Small button floor %d px, main button floor %d px (rules, set at the top of "
               "<code>design/space_report.py</code>).</li><li>Text floor: the text's own height at today's "
               "font plus %d px.</li><li>Status box floor: its longest message in full (%d characters).</li>"
               "<li>“From the oche” assumes 2.37 m, comfortable at a letter height of 1/%d of that, "
               "readable at 1/%d.</li></ul>"
               % (f["tap_small"], f["tap_primary"], f["text_pad"], len(f["longest_status"]),
                  COMFORT_DIV, READABLE_DIV))
    out.append("<h2>Every scenario</h2><div class='tbl'><table><tr><th>Scenario</th><th>Screen</th>"
               "<th>Panel</th><th>Free</th><th>Debt</th><th>Free share</th><th>Emptiest row</th>"
               "<th>Cut-off texts</th></tr>")
    for c in report["cases"]:
        b, ph = c["budget"], c["panel"]["h"]
        worst = max(c["rows"], key=lambda r: r["slack"])
        out.append("<tr><td><a href='#%s'>%s</a></td><td>%s</td><td>%d px</td><td class='good'>%d px</td>"
                   "<td class='%s'>%d px</td><td>%d %%</td><td>%s (%d px air)</td><td class='%s'>%d</td></tr>"
                   % (e(c["scenario"] + "--" + c["screen"]), e(labels.get(c["scenario"], c["scenario"])),
                      e(c["screen"]), ph, b["free"], "bad" if b["debt"] else "dim", b["debt"],
                      round(100 * b["free"] / ph) if ph else 0, e(worst["label"][:40]), worst["slack"],
                      "bad" if c["clipped"] else "dim", len(c["clipped"])))
    out.append("</table></div>")
    for c in report["cases"]:
        out.append("<h2 id='%s'>%s — %s</h2>" % (e(c["scenario"] + "--" + c["screen"]),
                                                 e(labels.get(c["scenario"], c["scenario"])), e(c["screen"])))
        b = c["budget"]
        out.append("<p>Panel %d × %d px. Free <b class='good'>%d px</b>, debt <b class='%s'>%d px</b>.</p>"
                   % (c["panel"]["w"], c["panel"]["h"], b["free"], "bad" if b["debt"] else "dim", b["debt"]))
        out.append("<img loading='lazy' src='%s' alt='%s on %s, air hatched in pink'>"
                   % (e(c["shot"]), e(c["scenario"]), e(c["screen"])))
        out.append("<div class='tbl'><table><tr><th>Row</th><th>Has</th><th>Need</th><th>Air</th>"
                   "<th>Filled</th><th>Note</th></tr>")
        for r in c["rows"]:
            notes = []
            for blk in r["blocks"]:
                if blk.get("from_oche"):
                    notes.append("%s: letters %.1f mm, %s from the oche" % (blk["label"], blk["cap_mm"], blk["from_oche"]))
                if blk["kind"] == "status":
                    notes.append("today's message needs %d px%s" % (blk["now_need"], ", and is cut off" if blk["now_clipped"] else ""))
            out.append("<tr><td>%s</td><td>%d</td><td>%d</td><td class='%s'>%d</td><td>%d %%</td><td>%s</td></tr>"
                       % (e(r["label"][:60]), r["has"], r["need"], "bad" if r["slack"] < 0 else "", r["slack"],
                          round(100 * r["need"] / r["has"]) if r["has"] else 0,
                          e("; ".join(notes)) if notes else "<span class='dim'>—</span>"))
        out.append("</table></div>")
        if c["clipped"]:
            out.append("<p class='bad'>Cut off today: %s</p>" % e("; ".join(
                "%s “%s”" % (x["id"], x["text"]) for x in c["clipped"])))
    out.append("</body></html>")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", action="append", help="scenario name (repeatable); default: all with a game")
    ap.add_argument("--screen", action="append", choices=sorted(SCREENS), help="default: all three")
    ap.add_argument("--api", help="a running harness backend, e.g. http://127.0.0.1:8000")
    ap.add_argument("--ui", help="page to measure (default: the backend's built page)")
    ap.add_argument("--variant", help="a layout variant from design/variants.js; needs --ui on the "
                                      "vite page (variants are dev-serve only). Written to out/space/v/<name>/")
    args = ap.parse_args(argv)

    from design.scenarios import SCENARIOS
    names = args.only or [n for n, sc in SCENARIOS.items() if sc.mode]
    unknown = [n for n in names if n not in SCENARIOS]
    if unknown:
        ap.error("unknown scenario: %s" % ", ".join(unknown))
    screens = {k: SCREENS[k] for k in (args.screen or SCREENS)}

    proc = None
    api = args.api
    if not api:
        proc, api = _start_backend()
    ui = (args.ui or api).rstrip("/")
    if args.variant and not args.ui:
        ap.error("--variant needs --ui (the vite page of a running ./design/dev.sh)")
    out = OUT / "v" / args.variant if args.variant else OUT
    try:
        report = measure(api, ui, names, screens, out, args.variant or "")
    finally:
        if proc:
            proc.terminate()
            proc.wait(timeout=10)
    source = "the working tree (%s)" % ui if args.ui else "the last build (trainer/static/index.html)"
    if args.variant:
        source += ", layout variant “%s”" % args.variant
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=1))
    (out / "index.html").write_text(render(report, {n: sc.label for n, sc in SCENARIOS.items()}, source))
    for c in report["cases"]:
        b = c["budget"]
        print("%-26s %-17s panel %4d  free %4d  debt %3d  cut-off %d"
              % (c["scenario"], c["screen"], c["panel"]["h"], b["free"], b["debt"], len(c["clipped"])))
    print("report: %s" % (out / "index.html"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
