/** The Targets block on the result of a target drill. Pure, no DOM.
 *
 * The board picks the rows, their order and every figure (trainer/stats/result_targets.py); this
 * lays them out and decides whether this page may show them. Not on the hosted page: it has no
 * per-mode Stats to open (the board's /stats/player is not relayed). Not while an online
 * match holds the board.
*/
import { esc } from './dom.ts'
import { cellHtml, type RichCell } from './statblocks.ts'

type Row = { target: string; hit: RichCell; miss: RichCell; go: RichCell }
export type ResultTargets = { key: string; html: string }

export function resultTargets(block: unknown, bound: boolean, hosted: boolean): ResultTargets | null {
  const b = block as { key?: unknown; caption?: unknown; rows?: unknown } | null | undefined
  if (!b || bound || hosted) return null
  if (typeof b.key !== 'string' || !b.key || !Array.isArray(b.rows) || !b.rows.length) return null
  // The room goes by what each column holds: "16/60", "40 measured", the three shares.
  const col = ['w-10 shrink-0 text-left font-bold', 'flex-[5] min-w-0 text-right',
    'flex-[7] min-w-0 text-right', 'flex-[13] min-w-0 text-right']
  let s = '<div class="rounded-theme bg-surface-1 overflow-hidden text-sm">'
  s += '<div class="flex gap-2 px-3 py-1.5 text-xs text-ink-muted border-b border-line">'
  ;['Target', 'Hit %', 'Miss', 'Misses go'].forEach((h, i) => { s += '<span class="' + col[i] + '">' + h + '</span>' })
  s += '</div>'
  for (const r of b.rows as Row[]) {
    s += '<div class="flex gap-2 px-3 py-2 border-b border-line/60 last:border-0 tabular-nums" data-target="'
      + esc(r.target) + '">'
    s += '<span class="' + col[0] + '">' + esc(r.target) + '</span>'
    ;[r.hit, r.miss, r.go].forEach((c, i) => { s += '<span class="' + col[i + 1] + '">' + cellHtml(c) + '</span>' })
    s += '</div>'
  }
  s += '</div>'
  if (typeof b.caption === 'string' && b.caption) {
    s += '<p class="text-xs text-ink-faint mt-1">' + esc(b.caption) + '</p>'
  }
  return { key: b.key, html: s }
}
