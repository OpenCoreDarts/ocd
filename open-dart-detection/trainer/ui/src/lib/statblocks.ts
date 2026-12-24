/** The five stat block kinds, rendered blind.
 *
 *  The server composes every mode's pack from `tiles | table | histogram | board |
 *  note`, so adding a game mode never touches this file — the same contract as
 *  Game.scoreboard(). If you find yourself adding a sixth kind, check the pack
 *  can't be expressed in the five first.
 *
 *  Leaf module: no imports from panes/ or app/.
*/
import { themeColor } from './theme.ts'

export type Trend = { delta: number; magnitude: number; dir: 'up' | 'down' | 'flat'; better: string }
export type TileItem = {
  label: string
  value: number | string | null
  fmt: string
  trend: Trend | null
  career: number | null
  sub: string | null
}
export type TilesBlock = { kind: 'tiles'; items: TileItem[] }
/** A cell with the count it rests on under it. `v` null is the dash.*/
export type RichCell = { v: string | null; sub?: string | null; tone?: 'up' | 'down' | null }
export type TableCell = string | number | null | RichCell
/** `wide`: the columns share the card's width, for a table with two-line cells; `widest` is
 *  the column that gets twice the room. `grow` (one weight per column, from the third on) shares
 *  the room by what each column has to hold; a board that sends none gets the even split.*/
export type TableBlock = {
  kind: 'table'; cols: string[]; rows: TableCell[][]; wide?: boolean; widest?: number; grow?: number[]
}
/** `pct` (0 to 100, or any value on one scale, such as mm) sets the bar's height and `top` the text over it, for a rate per bin: the
 *  count then goes under the label. `hollow`: too few darts for a solid bar.*/
export type HistBin = {
  label: string; count: number; hot: boolean
  pct?: number | null; top?: string | null; hollow?: boolean
}
/** `chart` names a rate chart for the page ('miss': the bar is a distance in mm).*/
export type HistogramBlock = { kind: 'histogram'; bins: HistBin[]; caption: string | null; chart?: string }
export type BoardPoint = { x: number; y: number; ring: string }
export type BoardOverlay = {
  centroid: { x: number; y: number }
  target: { x: number; y: number }
  /** 'T14' — the scoring treble the server read from where the darts landed. Absent on old servers.*/
  target_label?: string
  offset: { dx: number; dy: number }
  distance_mm: number
  radius_mm: number
}
/** The scoring treble read from the darts (stats/scoring_aim.py). The server owns every word;
 *  the page only names the treble and draws at the server's coordinates.*/
export type AimHome = { number: number; label: string; x: number; y: number; darts: number; share: number }
export type BoardAim = {
  status: 'clear' | 'unclear'
  inferred: boolean
  of: number
  /** One or two home trebles (T20 with T19 when the 20 is blocked), biggest first.*/
  homes?: AimHome[]
  label?: string
  number?: number
  share?: number | null
  reason?: string
  needs?: string
}
/** `overlay` is the biggest home's group (what older pages draw); `overlays` has one per home.*/
export type BoardBlock = {
  kind: 'board'; points: BoardPoint[]; overlay: BoardOverlay | null
  overlays?: BoardOverlay[]; aim?: BoardAim
}
export type NoteBlock = { kind: 'note'; text: string; more?: string }
export type Block = TilesBlock | TableBlock | HistogramBlock | BoardBlock | NoteBlock
export type Section = { key: string; label: string; blocks: Block[] }

import { esc } from './dom.ts'   // one escaper for the whole UI (lib/dom.esc)
export { esc }

/** Number formatting is the server's vocabulary: num1 · num2 · pct1 · mm1 · int.*/
export function fmt(value: number | string | null, kind: string): string {
  if (value == null) return '—'
  if (typeof value === 'string') return value
  if (!isFinite(value)) return '—'
  switch (kind) {
    case 'int': return String(Math.round(value))
    case 'num2': return value.toFixed(2)
    case 'pct1': return value.toFixed(1) + '%'
    case 'mm1': return value.toFixed(1) + ' mm'
    default: return value.toFixed(1)
  }
}

/** ▲ always means BETTER. The server decides direction; we never re-derive it here
 *  (darts-per-leg falling is an improvement, and only the server knows that).*/
function trendHtml(t: Trend | null): string {
  if (!t) return ''
  if (t.dir === 'flat') return '<span class="text-xs text-ink-faint tabular-nums">—</span>'
  const cls = t.dir === 'up' ? 'text-ok-text' : 'text-danger-text'
  const arrow = t.dir === 'up' ? '▲' : '▼'
  return '<span class="text-xs font-bold tabular-nums ' + cls + '">'
    + arrow + ' ' + t.magnitude.toFixed(1) + '</span>'
}

function tilesHtml(b: TilesBlock): string {
  let s = '<div class="grid grid-cols-2 gap-2">'
  for (const i of b.items) {
    s += '<div class="rounded-theme bg-surface-1 px-3 py-2">'
    s += '<div class="text-xs text-ink-muted">' + esc(i.label) + '</div>'
    s += '<div class="flex items-baseline gap-2 flex-wrap">'
    s += '<span class="fig text-2xl font-bold text-ok-text tabular-nums">'
      + esc(fmt(i.value, i.fmt)) + '</span>' + trendHtml(i.trend)
    s += '</div>'
    const bits: string[] = []
    if (i.sub) bits.push(esc(i.sub))
    if (i.career != null) bits.push('career ' + esc(fmt(i.career, i.fmt)))
    if (bits.length) s += '<div class="text-xs text-ink-faint">' + bits.join(' · ') + '</div>'
    s += '</div>'
  }
  return s + '</div>'
}

export function cellHtml(cell: TableCell): string {
  if (cell == null || typeof cell !== 'object') {
    return esc(cell == null ? '—' : (typeof cell === 'number' ? fmt(cell, 'num1') : cell))
  }
  const tone = cell.tone === 'up' ? ' text-ok-text font-bold' : cell.tone === 'down' ? ' text-danger-text font-bold' : ''
  let s = '<span class="block' + tone + '">' + esc(cell.v == null ? '—' : cell.v) + '</span>'
  if (cell.sub) s += '<span class="block text-xs text-ink-faint">' + esc(cell.sub) + '</span>'
  return s
}

/** Seven columns with two-line cells: the name and the dart count keep a fixed width, the split
 *  gets the most room, the rest share what is left.*/
function wideTableHtml(b: TableBlock): string {
  const col = (idx: number): string => {
    if (idx === 0) return 'w-12 shrink-0 text-left font-bold'
    if (idx === 1) return 'w-10 shrink-0 text-right'
    return (idx === b.widest ? 'flex-[2]' : 'flex-1') + ' min-w-0 text-right'
  }
  const room = (idx: number): string => {
    const g = b.grow ? Number(b.grow[idx]) : 0
    if (!(idx > 1 && g > 0)) return ''
    // The short number columns never go below their own text (a wider system font in CI cut
    // "1000/1000" off, 0.11.51): only the widest column, whose words wrap, gives way.
    return ' style="flex:' + g + ' 1 0%' + (idx === b.widest ? '' : ';min-width:max-content') + '"'
  }
  let s = '<div class="rounded-theme bg-surface-1 overflow-hidden text-sm" data-table="wide">'
  s += '<div class="flex gap-2 px-3 py-1.5 text-xs text-ink-muted border-b border-line">'
  b.cols.forEach((c, idx) => { s += '<span class="' + col(idx) + '"' + room(idx) + '>' + esc(c) + '</span>' })
  s += '</div>'
  for (const r of b.rows) {
    s += '<div class="flex gap-2 px-3 py-2 border-b border-line/60 last:border-0 tabular-nums" data-row="'
      + esc(typeof r[0] === 'string' ? r[0] : '') + '">'
    r.forEach((cell, idx) => { s += '<span class="' + col(idx) + '"' + room(idx) + '>' + cellHtml(cell) + '</span>' })
    s += '</div>'
  }
  return s + '</div>'
}

function tableHtml(b: TableBlock): string {
  if (!b.rows.length) {
    return '<p class="text-xs text-ink-faint">nothing to show yet</p>'
  }
  if (b.wide) return wideTableHtml(b)
  let s = '<div class="rounded-theme bg-surface-1 overflow-hidden text-sm">'
  s += '<div class="flex px-3 py-1.5 text-xs text-ink-muted border-b border-line">'
  b.cols.forEach((c, idx) => {
    const align = idx === 0 ? 'flex-1 text-left' : 'w-16 text-right'
    s += '<span class="' + align + '">' + esc(c) + '</span>'
  })
  s += '</div>'
  for (const r of b.rows) {
    s += '<div class="flex px-3 py-2 border-b border-line/60 last:border-0 tabular-nums">'
    r.forEach((cell, idx) => {
      const align = idx === 0 ? 'flex-1 text-left font-bold' : 'w-16 text-right'
      s += '<span class="' + align + '">' + cellHtml(cell) + '</span>'
    })
    s += '</div>'
  }
  return s + '</div>'
}

/** A rate per bin (the weeks of): the bar is the rate, the count stands under the label,
 *  and a bin with too few darts is an outline, or nothing but its dash.*/
function rateBarsHtml(b: HistogramBlock): string {
  // The tallest bar fills the chart: a 15 % week against a 5 % one has to be seen. The figure
  // over each bar is the rate itself.
  const peak = Math.max(1, ...b.bins.map(x => x.pct ?? 0))
  let s = '<div class="flex items-end gap-1 h-36" data-chart="' + (b.chart === 'miss' ? 'miss' : 'rate') + '">'
  for (const bin of b.bins) {
    const fill = bin.hollow ? 'border border-ink-faint' : (bin.hot ? 'bg-accent' : 'bg-surface-3')
    s += '<div class="flex-1 min-w-0 flex flex-col justify-end items-center gap-1 h-full">'
    s += '<span class="text-xs text-ink-muted tabular-nums">' + esc(bin.top ?? '—') + '</span>'
    // The bar's height is a share of this box, which is what is left of the column between the
    // figure and the labels. As a share of the whole column the taller bars were all cut to
    // the same height.
    s += '<div class="flex-1 min-h-0 w-full flex items-end" data-bar-room="1">'
    if (bin.pct != null) {
      s += '<div class="w-full rounded-t-theme ' + fill + '" style="height:' + Math.max(2, Math.round(100 * bin.pct / peak)) + '%"'
        + (bin.hollow ? ' data-hollow="1"' : '') + '></div>'
    }
    s += '</div>'
    s += '<span class="text-xs text-ink-faint tabular-nums whitespace-nowrap">' + esc(bin.label) + '</span>'
    s += '<span class="text-xs text-ink-faint tabular-nums">' + esc(bin.count) + '</span>'
    s += '</div>'
  }
  s += '</div>'
  if (b.caption) s += '<p class="text-xs text-ink-faint mt-1">' + esc(b.caption) + '</p>'
  return s
}

function histogramHtml(b: HistogramBlock): string {
  if (b.bins.some(x => x.pct !== undefined)) return rateBarsHtml(b)
  const peak = Math.max(1, ...b.bins.map(x => x.count))
  let s = '<div class="flex items-end gap-1 h-24">'
  for (const bin of b.bins) {
    const pc = Math.round(100 * bin.count / peak)
    const fill = bin.hot ? 'bg-accent' : 'bg-surface-3'
    s += '<div class="flex-1 flex flex-col justify-end items-center gap-1 h-full">'
    s += '<span class="text-xs text-ink-muted tabular-nums">' + esc(bin.count) + '</span>'
    s += '<div class="w-full rounded-t-theme ' + fill + '" style="height:' + pc + '%"></div>'
    s += '<span class="text-xs text-ink-faint tabular-nums">' + esc(bin.label) + '</span>'
    s += '</div>'
  }
  s += '</div>'
  if (b.caption) s += '<p class="text-xs text-ink-faint mt-1">' + esc(b.caption) + '</p>'
  return s
}

/** 'T14' -> 'treble 14'; anything else (an old server) keeps the old wording.*/
export function trebleWords(label: string | undefined): string {
  const m = /^T(\d{1,2})$/.exec(label || '')
  return m ? 'treble ' + m[1] : 'treble'
}

/** "Group sits 8.5 mm low & left of the treble 14 centre" — directions in the board's own frame.
 *  With two homes each gets its own line, led by its name: "Treble 19: group sits …".*/
export function offsetSentence(o: BoardOverlay, named = false): string {
  const dirY = o.offset.dy < 0 ? 'low' : 'high'
  const dirX = o.offset.dx < 0 ? 'left' : 'right'
  const words = trebleWords(o.target_label)
  const lead = named ? esc(words.charAt(0).toUpperCase() + words.slice(1)) + ': group sits ' : 'Group sits '
  return lead + '<b class="text-ok-text">' + o.distance_mm.toFixed(1) + ' mm</b> '
    + dirY + ' &amp; ' + dirX + ' of the ' + (named ? '' : esc(words) + ' ') + 'centre'
}

function overlaysOf(b: BoardBlock): BoardOverlay[] {
  if (b.overlays && b.overlays.length) return b.overlays
  return b.overlay ? [b.overlay] : []
}

function boardHtml(b: BoardBlock): string {
  const VB = 185
  let s = '<svg viewBox="-' + VB + ' -' + VB + ' ' + (2 * VB) + ' ' + (2 * VB) + '" class="w-64 h-64">'
  s += '<circle r="170" fill="' + themeColor('board-bg') + '" stroke="' + themeColor('board-wire') + '"/>'
  for (let k = 0; k < 20; k++) {
    const a = (9 + k * 18) * Math.PI / 180
    s += '<line x1="0" y1="0" x2="' + (170 * Math.cos(a)).toFixed(1)
      + '" y2="' + (-170 * Math.sin(a)).toFixed(1)
      + '" stroke="' + themeColor('board-wire-faint') + '"/>'
  }
  for (const r of [162, 107, 99, 15.9, 6.35]) {
    s += '<circle r="' + r + '" fill="none" stroke="' + themeColor('board-wire') + '"/>'
  }
  s += '<text x="0" y="-148" fill="' + themeColor('board-num')
    + '" font-size="13" text-anchor="middle">20</text>'
  for (const p of b.points) {
    s += '<circle cx="' + esc(p.x) + '" cy="' + (-p.y) + '" r="2.5" opacity="0.75" fill="'
      + themeColor('ring-' + p.ring) + '"/>'
  }
  for (const o of overlaysOf(b)) {
    const m = /^T(\d{1,2})$/.exec(o.target_label || '')
    const r = Math.hypot(o.target.x, o.target.y)
    if (m && m[1] !== '20' && r > 0) {
      // Name the home treble's number on the rim, the way the 20 is named at the top.
      const k = 148 / r
      s += '<text x="' + (o.target.x * k).toFixed(1) + '" y="' + (-o.target.y * k + 4).toFixed(1)
        + '" fill="' + themeColor('accent-text') + '" font-size="13" text-anchor="middle">'
        + esc(m[1]) + '</text>'
    }
    s += '<circle cx="' + esc(o.centroid.x) + '" cy="' + (-o.centroid.y) + '" r="'
      + Math.max(4, o.radius_mm) + '" fill="none" stroke="' + themeColor('accent-text')
      + '" stroke-dasharray="4 4"/>'
    s += '<line x1="' + esc(o.target.x) + '" y1="' + (-o.target.y) + '" x2="' + esc(o.centroid.x)
      + '" y2="' + (-o.centroid.y) + '" stroke="' + themeColor('accent-text') + '" stroke-width="2"/>'
  }
  s += '</svg>'
  const ovs = overlaysOf(b)
  if (ovs.length) {
    for (const o of ovs) s += '<p class="text-sm text-ink mt-1">' + offsetSentence(o, ovs.length > 1) + '</p>'
  } else if (b.aim && b.aim.status === 'unclear' && b.aim.needs) {
    // Where the offset sentence would be: why there is no line, and what it needs.
    s += '<p class="text-sm text-ink mt-1">' + esc(b.aim.needs) + '</p>'
  } else if (!b.points.length) {
    s += '<p class="text-xs text-ink-faint mt-1">no placed darts in this window</p>'
  }
  return s
}

export function renderBlock(b: Block): string {
  switch (b.kind) {
    case 'tiles': return tilesHtml(b)
    case 'table': return tableHtml(b)
    case 'histogram': return histogramHtml(b)
    case 'board': return boardHtml(b)
    case 'note': {
      // `more`: the longer explanation, closed until tapped, so a card stays readable from the oche
      const line = '<p class="text-xs text-ink-faint">' + esc(b.text) + '</p>'
      if (!b.more) return line
      return line + '<details class="text-xs text-ink-faint mt-1"><summary class="cursor-pointer text-ink-muted">'
        + 'How it is counted</summary><p class="mt-1">' + esc(b.more) + '</p></details>'
    }
    default: return ''
  }
}

export function renderSection(s: Section): string {
  let out = '<section id="stats-sec-' + esc(s.key) + '" class="su-card">'
  out += '<h3 class="su-h">' + esc(s.label) + '</h3>'
  for (const b of s.blocks) out += renderBlock(b)
  return out + '</section>'
}
