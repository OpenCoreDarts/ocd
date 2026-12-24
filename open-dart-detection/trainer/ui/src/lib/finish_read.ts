/** The darts a finish took, under the 3-dart average. The board writes the
 * words (`finish_read` on the hero, `legs_read` on each match player). This only places them:
 * bold, under the big number, and once — the faint "· N darts" goes when the sentence is there.
 * A match's legs sit under the match head, which is the first thing that result shows.
 * A match's legs come as rows (`leg_rows`): won and lost set apart.
 * The match block is one table: each leg is two rows (the words, then the average and the
 * darts at a double), and every player of that leg sits in the same rows — a won leg beside
 * the lost one, not in a column of its own. */

const esc = (s: unknown): string => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
  .replace(/>/g, '&gt;').replace(/"/g, '&quot;')

function linesOf(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((l): l is string => typeof l === 'string' && l !== '') : []
}

/** One leg of a match as the board sends it (`recap.leg_rows`). */
export type LegRow = {
  leg: number
  result: 'won' | 'lost' | 'open'
  /** Darts the finish took — a WON leg only. */
  darts?: number
  /** What this player had left when the leg ended — a leg they did not win. */
  left?: number
  avg?: number | null
  hit?: number
  at?: number
  /** The leg's words: "Leg 1 · won in 24 darts" or "Leg 2 · lost · 32 left". */
  read: string
}

function rowsOf(v: unknown): LegRow[] {
  return Array.isArray(v) ? v.filter((r): r is LegRow =>
    !!r && typeof r === 'object' && typeof (r as LegRow).read === 'string'
    && ['won', 'lost', 'open'].includes(String((r as LegRow).result))) : []
}

/** The quieter tail: the leg's 3-dart average and its darts at a double. Nothing when the
 *  leg had no dart at a double — never "checkout 0 of 0". */
export function legMetaText(r: LegRow): string {
  const tail: string[] = []
  if (typeof r.avg === 'number') tail.push('Ø\u00a0' + r.avg)
  if (typeof r.at === 'number' && r.at > 0) tail.push('checkout\u00a0' + (r.hit || 0) + '\u00a0of\u00a0' + r.at)
  return tail.join(' · ')
}

/** A leg row, for one player's own list (the hero). A won leg is bold, in the ink:
 *  the darts its finish took. A lost (or unfinished) leg is muted and plain, says so in words
 *  and what was left, and has no dart count — 23 darts thrown beside a 24-dart finish read as
 *  the better leg. Under the words, on their own line: the average and
 *  the darts at a double. */
export function legRowHtml(r: LegRow): string {
  const won = r.result === 'won'
  const meta = legMetaText(r)
  return '<div class="leg-row ' + (won ? 'text-sm font-bold text-ink' : 'text-sm text-ink-muted')
    + '" data-leg="' + esc(r.leg) + '" data-leg-result="' + r.result + '">'
    + '<span class="leg-read">' + esc(r.read) + '</span>'
    + (meta ? '<span class="leg-meta font-normal text-ink-muted">' + esc(meta) + '</span>' : '')
    + '</div>'
}

/** The match recap shows its own leg table when it has both players and at least one
 *  leg line. That table is the one listing of each leg. */
export function matchLegTableShown(recap: { match?: { players?: unknown } | null } | null): boolean {
  const players = recap && recap.match && recap.match.players
  if (!Array.isArray(players) || players.length < 2) return false
  return matchFinishHtml(players as Array<{ legs_read?: unknown; leg_rows?: unknown }>) !== ''
}

/** The block under the big number: the sentence(s), then the faint label. A match's legs come
 *  as rows; an older board's words as they are. With the match table shown, the
 *  card keeps only the caption — each leg is listed once, in that table. */
export function heroUnderHtml(
  hero: { finish_read?: unknown; leg_rows?: unknown; label?: unknown; darts?: unknown } | null,
  opts?: { matchTable?: boolean },
): string {
  const h = hero || {}
  if (opts && opts.matchTable) {
    return '<div class="text-xs text-ink-faint">' + esc(h.label || '') + '</div>'
  }
  const rows = rowsOf(h.leg_rows)
  const lines = linesOf(h.finish_read)
  const suffix = rows.length || lines.length || !h.darts ? '' : ' · ' + esc(h.darts) + ' darts'
  const body = rows.length ? rows.map(legRowHtml).join('')
    : lines.map(l => '<div class="text-sm font-bold">' + esc(l) + '</div>').join('')
  return body + '<div class="text-xs text-ink-faint">' + esc(h.label || '') + suffix + '</div>'
}

type LegCell = { read: string; result?: LegRow['result']; meta: string; leg: number }

function legNoOf(line: string, index: number): number {
  const m = /^Leg (\d+)\b/.exec(line)
  return m ? Number(m[1]) : index + 1
}

/** One player's legs, keyed by leg number. Structured rows win; an older board's lines are
 *  the sentence only, still keyed by the leg the line names. */
function cellsOf(p: { legs_read?: unknown; leg_rows?: unknown } | null | undefined): Map<number, LegCell> {
  const out = new Map<number, LegCell>()
  const rows = rowsOf(p && p.leg_rows)
  if (rows.length) {
    for (const r of rows) {
      const leg = typeof r.leg === 'number' ? r.leg : out.size + 1
      out.set(leg, { read: r.read, result: r.result, meta: legMetaText(r), leg })
    }
    return out
  }
  linesOf(p && p.legs_read).forEach((line, i) => {
    const leg = legNoOf(line, i)
    out.set(leg, { read: line, meta: '', leg })
  })
  return out
}

export type MatchLegsOpts = {
  /** The stats table's columns, so this block lines up with the rows under it. */
  columns?: string
  /** Two players: the leg name in the middle. Three or more: the leg name first. */
  label?: 'center' | 'first'
}

function placed(cls: string, col: number, row: string, inner: string, attrs: string): string {
  return '<div class="' + cls + '" style="grid-column:' + col + ';grid-row:' + row + '"' + attrs + '>'
    + inner + '</div>'
}

/** One table for the match, under the match head. Nothing when no player has a line.
 *  Each leg is two rows that every player shares: the words, then the average and the
 *  checkout. A player who did not throw that leg has an empty cell, so the next leg
 *  still starts on the same row for everyone. */
export function matchFinishHtml(
  players: Array<{ legs_read?: unknown; leg_rows?: unknown }> | null | undefined,
  opts?: MatchLegsOpts,
): string {
  const list = players || []
  const maps = list.map(cellsOf)
  if (!maps.some(m => m.size)) return ''
  const legs = [...new Set(maps.flatMap(m => [...m.keys()]))].sort((a, b) => a - b)
  const face = (opts?.label ?? (list.length === 2 ? 'center' : 'first')) === 'center' && list.length === 2
  const columns = opts?.columns || (face
    ? 'grid-template-columns:minmax(0,1fr) minmax(6.5rem,auto) minmax(0,1fr)'
    : 'grid-template-columns:minmax(6.5rem,auto) repeat(' + Math.max(list.length, 1) + ',minmax(0,1fr))')
  const colOf = (player: number) => face ? (player === 0 ? 1 : 3) : player + 2
  const labelCol = face ? 2 : 1
  let html = ''
  legs.forEach((leg, band) => {
    const row = band * 2 + 1
    const alt = band % 2 === 1 ? ' is-alt' : ''
    html += placed('leg-cell mr-legs-n' + alt, labelCol, row + ' / span 2', 'Leg ' + leg,
      ' data-leg="' + leg + '" data-band="' + band + '"')
    maps.forEach((m, p) => {
      const c = m.get(leg)
      const tone = !c ? ' text-sm'
        : (c.result === 'lost' || c.result === 'open') ? ' text-sm text-ink-muted'
        : ' text-sm font-bold text-ink'
      const side = face ? (p === 0 ? ' leg-a' : ' leg-b') : ' leg-p'
      const res = c?.result ? ' data-leg-result="' + c.result + '"' : ''
      html += placed('leg-cell leg-read' + side + alt + tone, colOf(p), String(row), c ? esc(c.read) : '',
        ' data-leg="' + leg + '" data-band="' + band + '"' + res)
      html += placed('leg-cell leg-meta' + side + ' text-ink-muted' + alt, colOf(p), String(row + 1), c ? esc(c.meta) : '',
        ' data-leg="' + leg + '"')
    })
  })
  return '<div class="mr-legs mb-2" data-seats="' + list.length + '" data-legs="' + legs.length
    + '" data-label="' + (face ? 'center' : 'first') + '" style="' + columns + '">' + html + '</div>'
}
