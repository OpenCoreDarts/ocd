/**
 * The visits sheet a tapped score card opens: ONE player's visits of the running
 * leg, in small type — read by whoever tapped, at the device. Pure: data in, HTML string out.
 *
 * Two sources, one sheet:
 *   - the board: its status envelope's `chalk` column (trainer/stats/chalk.py), x01 or Cricket;
 *   - the hosted match page: the match view's `legsHistory`, the same visits its "Throws" card lists,
 *     narrowed to one player and the leg in play.
 * The board's own cards, its online cards and the site's match and watch pages all paint with
 * `sheetHtml` and lay it on the card with `placeSheet`, so the sheet reads the same everywhere.
 * `placeSheet` is the one DOM helper here; the rest is pure.
*/
import { dartLabel } from "./dom_render.js";
import { visitScore } from "./match_stats.js";
import type { MatchView, VisitRow } from "./types.js";

/** Double-out: the numbers under 171 no three darts can finish (they end on a double or the bull).*/
const BOGEY_DOUBLE = new Set([169, 168, 166, 165, 163, 162, 159]);
/** Straight-out: the numbers under 181 no three darts can make.*/
const BOGEY_STRAIGHT = new Set([179, 178, 176, 175, 173, 172, 169, 166, 163]);

/** A checkout exists from `left` in one visit: the scorer's finish range, where a
 *  chalker strikes the last score so the number left stands alone. One derivation for the board's
 *  chalk, its visits sheet and a hosted match page's sheet.*/
export function hasCheckout(left: number, doubleOut = true): boolean {
  if (!Number.isInteger(left)) return false;
  return doubleOut ? left >= 2 && left <= 170 && !BOGEY_DOUBLE.has(left)
    : left >= 1 && left <= 180 && !BOGEY_STRAIGHT.has(left);
}

export type SheetRow = { n: number; darts: string[]; cells: string[]; bust?: boolean };

export type SheetData = {
  name: string;
  /** "Leg 2", "Cricket".*/
  title: string;
  /** The leg's numbers the card does not show (darts · at a double; Cricket: marks a round, closed,
   *  points, darts), written after the title.*/
  line: string;
  /** The two value columns' heads ("scored", "left" / "marks", "pts").*/
  head: [string, string];
  /** The number the leg started on, written above the first row while it is in view.*/
  start: number | null;
  rows: SheetRow[];
  /** Visits of the leg not in `rows` (the board sends the newest ones).*/
  earlier: number;
  /** Other legs, one line each ("Leg 1 · 15 darts · at a double 1/3"). On the match page
   *  `pick` is a control that opens that leg (the current leg is in the list, so it can be
   *  returned to); on the board the lines are text. Absent when this is the only leg.*/
  legs?: SheetLeg[];
  /** x01: the number left has a checkout, so the last score and the remainder before it are
   *  struck through and only the number left stands.*/
  fin?: boolean;
};

export type SheetLeg = { leg: number; text: string; pick: boolean; open: boolean;
  /** A finished leg this player did not win: set apart, quieter.*/
  lost?: boolean };

function esc(s: unknown): string {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] as string);
}

/** A dart as a scorer writes it: a single is its number, the rest as stored ("T20", "BULL", BO).*/
export function sheetDart(label: string): string {
  return /^S\d{1,2}$/.test(label) ? label.slice(1) : label;
}

function num(v: unknown): string {
  return typeof v === "number" && Number.isFinite(v) ? String(v) : "—";
}

/** An earlier leg on the board's column. `won` / `left` / `avg` are sent by a current board;
 *  an older board sends only the count, and its line stays as it was.*/
type ChalkPrior = { leg?: number; darts?: number; dbl?: [number, number]; won?: boolean; left?: number;
  avg?: number | null };

type ChalkColLike = {
  name?: string; start?: number; n?: number; rows?: unknown[]; darts?: number;
  avg?: number | null; first9?: number | null; dbl?: [number, number];
  mpr?: number | null; closed?: unknown[]; points?: number | null;
  prior?: ChalkPrior[];
};

/** How a FINISHED leg ended for this player.*/
type LegEnd = { won: boolean; left: number; avg: number | null };

/** One leg's line. The leg in play is its running count. A finished leg:
 *  the winner "won in N darts" — only a won leg has darts to
 *  finish — and anyone else "lost · N left" with no dart count, since 23 darts thrown beside a
 *  24-dart finish read as the better leg. N left is where the leg ENDED for them, not a live
 *  remainder. Then the leg's Ø and its darts at a double (none when there were none).*/
function legText(leg: number, darts: number, hit: number, thrown: number, end: LegEnd | null = null): string {
  if (!end) return `Leg ${leg} · ${darts} darts · at a double ${hit}/${thrown}`;
  const bits = [`Leg ${leg}`, end.won ? `won in ${darts} darts` : `lost · ${end.left} left`];
  if (end.avg != null && Number.isFinite(end.avg)) bits.push(`Ø ${end.avg}`);
  if (thrown > 0) bits.push(`at a double ${hit}/${thrown}`);
  return bits.join(" · ");
}

const norm = (s: unknown) => String(s ?? "").trim().toLowerCase();

/** The board's chalk column (x01 or Cricket) as a sheet.*/
export function sheetFromChalk(col: ChalkColLike, kind: "x01" | "cricket", leg: number | null,
                               doubleOut = true): SheetData {
  const rows = Array.isArray(col.rows) ? col.rows : [];
  const n = typeof col.n === "number" ? col.n : rows.length;
  const earlier = Math.max(0, n - rows.length);
  const first = n - rows.length + 1;
  if (kind === "cricket") {
    const closed = Array.isArray(col.closed) && col.closed.length ? col.closed.join(" ") : "none";
    const pts = typeof col.points === "number";
    return {
      name: String(col.name ?? ""), title: "Cricket",
      line: [col.mpr != null ? `${col.mpr} marks a round` : null, `closed ${closed}`,
        pts ? `${col.points} points` : null, `${col.darts ?? 0} darts`].filter(Boolean).join(" · "),
      head: ["marks", pts ? "pts" : ""], start: null, earlier,
      rows: rows.map((r, i) => {
        const a = Array.isArray(r) ? r : [];
        const darts = (Array.isArray(a[0]) ? a[0] : []).map((d) => sheetDart(String(d)));
        return { n: first + i, darts, cells: [String(a[1] || "—"), pts && a[2] != null ? String(a[2]) : ""] };
      }),
    };
  }
  const dbl = Array.isArray(col.dbl) ? col.dbl : [0, 0];
  const lastRow = rows.length ? rows[rows.length - 1] : null;
  const left = Array.isArray(lastRow) ? Number(lastRow[1]) : Number(col.start);
  const prior = (Array.isArray(col.prior) ? col.prior : [])
    .filter((p) => p && typeof p.leg === "number")
    .map((p): SheetLeg => {
      const d = Array.isArray(p.dbl) ? p.dbl : [0, 0];
      const end = typeof p.won === "boolean"
        ? { won: p.won, left: typeof p.left === "number" ? p.left : 0, avg: typeof p.avg === "number" ? p.avg : null }
        : null;
      return { leg: Number(p.leg), text: legText(Number(p.leg), p.darts ?? 0, d[0] ?? 0, d[1] ?? 0, end),
        pick: false, open: false, ...(end && !end.won ? { lost: true } : {}) };
    });
  // The running leg is a line too, as on the match page: a narrow card drops the head's line,
  // and with only the earlier legs listed "Leg 1 · at a double 0/0" read as the leg in play
  //.
  if (prior.length) {
    const cur = leg ?? prior[prior.length - 1].leg + 1;
    prior.push({ leg: cur, pick: false, open: true,
      text: legText(cur, col.darts ?? 0, dbl[0] ?? 0, dbl[1] ?? 0) });
  }
  return {
    fin: rows.length > 0 && hasCheckout(left, doubleOut),
    name: String(col.name ?? ""), title: leg ? `Leg ${leg}` : "This leg",
    line: [`${col.darts ?? 0} darts`, `at a double ${dbl[0]}/${dbl[1]}`].join(" · "),
    head: ["scored", "left"], start: earlier === 0 && typeof col.start === "number" ? col.start : null, earlier,
    ...(prior.length ? { legs: prior } : {}),
    rows: rows.map((r, i) => {
      const a = Array.isArray(r) ? r : [];
      const darts = (Array.isArray(a[3]) ? a[3] : []).map((d) => sheetDart(String(d)));
      const bust = !!a[2];
      return { n: first + i, darts, cells: [bust ? "bust" : num(a[0]), num(a[1])], bust };
    }),
  };
}

/** A dart at a double, as the game stamps it (trainer/games/intent.py `at_double`, x01.py
 *  `throw_context`): double-out, a live visit, and the number left before THIS dart is one double
 *  (2–40 even, or the bull's 50). The board sends the stamped count; the match page has only the
 *  darts, so it walks them by the same rule — never a second definition.*/
const AT_DOUBLE = (left: number) => left === 50 || (left >= 2 && left <= 40 && left % 2 === 0);
const IS_DOUBLE = (d: { score: string }) => d.score === "BULL" || /^D\d{1,2}$/.test(d.score);

function legBits(visits: VisitRow[], seat: number, start: number, doubleOut = true):
    { darts: number; hit: number; thrown: number; rows: SheetRow[]; left: number; points: number } {
  const mine = visits.filter((v) => v.seat === seat && !v.open);
  let darts = 0, hit = 0, thrown = 0, points = 0;
  const rows: SheetRow[] = [];
  let left = start;
  mine.forEach((v, i) => {
    const sc = visitScore(v);
    let run = left;
    let dead = false;                                    // a bust ends the visit's attempts
    for (const d of v.darts) {
      if (dead) break;
      const pts = visitScore({ darts: [d], busted: false });
      const after = run - pts;
      if (doubleOut && AT_DOUBLE(run)) {
        thrown += 1;
        if (after === 0 && IS_DOUBLE(d)) hit += 1;
      }
      if (after <= 0 || (doubleOut && after === 1)) dead = true;   // checked out, or bust
      run = after;
    }
    darts += v.darts.length;
    if (!v.busted) points += sc;
    left = typeof v.afterRemaining === "number" ? v.afterRemaining : left - sc;
    rows.push({ n: i + 1, darts: v.darts.map((d) => sheetDart(dartLabel(d))),
      cells: [v.busted ? "bust" : String(sc), String(left)], bust: !!v.busted });
  });
  return { darts, hit, thrown, rows, left, points };
}

/** One seat's visits of one leg, from the match view (the hosted match page, x01). The last leg
 *  unless `leg` names an earlier one. Every leg is a line when there is more than one, and the
 *  named leg's visits are the rows. Null when the view has no leg.*/
export function sheetFromHistory(view: MatchView, seat: number, start = 501,
                                 leg: number | null = null): SheetData | null {
  const legs = view.legsHistory || [];
  if (!legs.length) return null;
  const built = legs.map((L) => ({ L, bits: legBits(L.visits, seat, start, view.doubleOut !== false) }));
  const shown = (leg != null && built.find((b) => b.L.leg === leg)) || built[built.length - 1];
  const { darts, hit, thrown, rows, left } = shown.bits;
  const me = norm(view.players[seat]);
  const lastLeg = built[built.length - 1]!.L.leg;
  const endOf = (b: (typeof built)[number]): LegEnd | null => {
    // finished: the hub named its winner, or a later leg exists (a leg ends on a checkout)
    const over = b.L.winnerName != null || b.L.leg !== lastLeg;
    if (!over) return null;
    const won = b.bits.left === 0 || (b.L.winnerName != null && norm(b.L.winnerName) === me);
    return { won, left: b.bits.left, avg: b.bits.darts ? Math.round(b.bits.points / b.bits.darts * 30) / 10 : null };
  };
  const lines = built.length > 1
    ? built.map((b): SheetLeg => {
      const end = endOf(b);
      const won = !!end?.won;
      return {
        leg: b.L.leg, pick: true, open: b.L.leg === shown.L.leg,
        text: legText(b.L.leg, b.bits.darts, b.bits.hit, b.bits.thrown, end),
        ...(end && !won ? { lost: true } : {}),
      };
    })
    : undefined;
  return {
    fin: rows.length > 0 && hasCheckout(left, view.doubleOut !== false),
    name: view.players[seat] || "", title: `Leg ${shown.L.leg}`,
    // a finished leg this player lost: never its thrown darts where a finish would be
    line: [(() => { const e = endOf(shown); return !e ? `${darts} darts` : e.won ? `won in ${darts} darts` : `lost · ${e.left} left`; })(),
      `at a double ${hit}/${thrown}`].join(" · "),
    head: ["scored", "left"], start, rows, earlier: 0,
    ...(lines ? { legs: lines } : {}),
  };
}

/** The sheet's markup. `closeId` names the ✕ for the host's handler and for tests. `foot`: keys of
 *  the host's own, under the visits.*/
export function sheetHtml(d: SheetData, opts: { closeId?: string; closeAsLink?: boolean;
                                                foot?: { id: string; text: string }[] } = {}): string {
  const close = opts.closeId ? ` id="${esc(opts.closeId)}"` : "";
  let h = `<div class="vs-sheet" role="dialog" aria-label="${esc(d.name)}'s visits">`;
  // the watch page has no button at all: there the ✕ is a read-only link, like its table strip
  const x = opts.closeAsLink
    ? `<a class="vs-close" data-vs-close${close} tabindex="0" role="link" aria-label="Close">✕</a>`
    : `<button type="button" class="vs-close" data-vs-close${close} aria-label="Close">✕</button>`;
  h += `<div class="vs-head"><span class="vs-name">${esc(d.title)}<span class="vs-line"> · ${esc(d.line)}</span></span>` + x + `</div>`;
  if (d.legs && d.legs.length) {
    h += `<div class="vs-legs">`;
    for (const L of d.legs) {
      const cls = "vs-leg" + (L.open ? " is-open" : "") + (L.lost ? " is-lost" : "");
      if (!L.pick) h += `<p class="${cls}">${esc(L.text)}</p>`;
      else if (opts.closeAsLink) {
        h += `<a class="${cls}" data-vs-leg="${L.leg}" tabindex="0" role="link">${esc(L.text)}</a>`;
      } else {
        h += `<button type="button" class="${cls}" data-vs-leg="${L.leg}">${esc(L.text)}</button>`;
      }
    }
    h += `</div>`;
  }
  h += `<div class="vs-rows"><div class="vs-grid">`;
  h += `<span></span><span class="vs-h">darts</span><span class="vs-h vs-r">${esc(d.head[0])}</span>`
    + `<span class="vs-h vs-r">${esc(d.head[1])}</span>`;
  if (d.earlier > 0) {
    h += `<span class="vs-earlier">${d.earlier} earlier visit${d.earlier === 1 ? "" : "s"} not shown</span>`;
  }
  if (d.start != null) h += `<span class="vs-sp"></span><span class="vs-sp"></span><span class="vs-sp"></span><span class="vs-r vs-start">${esc(d.start)}</span>`;
  const last = d.rows.length - 1;
  d.rows.forEach((r, i) => {
    const cls = (i === last ? " is-new" : "") + (r.bust ? " is-bust" : "");
    // the finish range: the last score and the remainder before it struck, the number left alone
    const s1 = d.fin && i === last ? " is-struck" : "";
    const s2 = d.fin && i === last - 1 ? " is-struck" : "";
    h += `<div class="vs-row"><span class="vs-n${cls}">${r.n}</span><span class="vs-d${cls}">${esc(r.darts.join(" · ") || "—")}</span>`
      + `<span class="vs-r vs-c1${cls}${s1}">${esc(r.cells[0])}</span><span class="vs-r vs-c2${cls}${s2}">${esc(r.cells[1])}</span></div>`;
  });
  if (!d.rows.length) h += `<span class="vs-empty">No visits pulled in this leg yet.</span>`;
  h += `</div></div>`;
  if (opts.foot?.length) {
    h += `<div class="vs-feet">` + opts.foot.map((k) =>
      `<button type="button" class="vs-foot" id="${esc(k.id)}">${esc(k.text)}</button>`).join("") + `</div>`;
  }
  h += `</div>`;
  return h;
}

/** Less room than this above the card and the sheet opens below it instead.*/
const MIN_UP = 160;
const EDGE = 8;

/** Undo what `placeSheet` did to a card (its seam corners, its ring, its undimming).*/
export function unjoinCard(card: Element): void {
  card.classList.remove("vs-up", "vs-down");
  card.removeAttribute("data-vs-ring");
}

/**
 * Lay the sheet on the tapped card: the one placement every host uses — the
 * board, its hosted page, a hosted match or watch page. Fixed, as wide as the card, its
 * edge on the card's edge (above; below when there is no room), as tall as its rows need and never
 * more than half the screen. It reads as the card grown open: the card's fill, ink and corners, no
 * frame and no shadow; the card gives up its corners at the seam and is never dimmed while open,
 * and a turn ring (an outline inside the card, or a ring around it) goes round both as one shape.
*/
export function placeSheet(sheet: HTMLElement, card: HTMLElement, win: Window = window): void {
  unjoinCard(card);                                        // read the card's own corners and ring
  const c = card.getBoundingClientRect();
  const cs = win.getComputedStyle(card);
  const half = Math.floor(win.innerHeight / 2);
  sheet.classList.add("vs-joined");
  sheet.style.left = Math.max(0, c.left) + "px";
  sheet.style.width = Math.min(win.innerWidth, c.width) + "px";
  const fill = cs.backgroundColor;
  if (fill && fill !== "rgba(0, 0, 0, 0)") sheet.style.backgroundColor = fill;
  if (cs.backgroundImage && cs.backgroundImage !== "none") sheet.style.backgroundImage = cs.backgroundImage;
  sheet.style.color = cs.color;
  sheet.classList.toggle("vs-narrow", c.width < 300);
  sheet.classList.toggle("vs-tiny", c.width < 200);
  const r = cs.borderTopLeftRadius || "12px";
  const up = c.top - EDGE >= MIN_UP;
  if (up) {
    sheet.style.bottom = (win.innerHeight - c.top) + "px";
    sheet.style.maxHeight = Math.min(c.top - EDGE, half) + "px";
    sheet.style.borderRadius = `${r} ${r} 0 0`;
  } else {
    sheet.style.top = c.bottom + "px";
    sheet.style.maxHeight = Math.min(half, Math.max(MIN_UP, win.innerHeight - c.bottom - EDGE)) + "px";
    sheet.style.borderRadius = `0 0 ${r} ${r}`;
  }
  sheet.dataset.dir = up ? "up" : "down";
  card.classList.add(up ? "vs-up" : "vs-down");
  // the turn ring: an outline drawn inside the card, or a ring around it (three or more cards)
  const ow = parseFloat(cs.outlineWidth) || 0;
  const ring = /^(rgba?\([^)]*\)) 0px 0px 0px (\d+(?:\.\d+)?)px$/.exec((cs.boxShadow || "").trim());
  sheet.dataset.turn = "";
  if (ring) {
    sheet.dataset.turn = "outer";
    sheet.style.setProperty("--vs-ring", ring[2] + "px");
    sheet.style.setProperty("--vs-ring-c", ring[1]);
    card.setAttribute("data-vs-ring", "outer");
  } else if (ow > 0 && cs.outlineStyle !== "none") {
    sheet.dataset.turn = "inner";
    for (const el of [sheet, card]) {
      el.style.setProperty("--vs-ring", ow + "px");
      el.style.setProperty("--vs-ring-c", cs.outlineColor);
    }
    card.setAttribute("data-vs-ring", "inner");
  }
}
