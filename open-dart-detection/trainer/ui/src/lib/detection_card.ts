// The Stats page's "Detection" card: how often the board got a dart right by itself.
// The numbers are the board's own GET /stats/rigs (computed on the board from stats.db, the same
// rule central counts with: trainer/stats/detection.py), so the card reads the same with or
// without an internet connection. Pure: takes the payload, returns markup.
import { correctionRows, formatCount, WITHHELD } from './correction_streak.ts'
import type { CorrectionStreak } from './correction_streak.ts'
import { esc } from './dom.ts'

/** The `detection` block of one rig in GET /stats/rigs.*/
export type Detection = {
  detection_acceptance: number | null
  numerator: number
  denominator: number
  detected: number
  detected_ok: number
  detected_corrected: number
  bounced_by_player: number
  auto_bounce: number
  auto_bounce_ok: number
  auto_bounce_overturned: number
  added_by_player: number
  bounce_by_player: number
  unknown: number
  unstamped: number
  phantoms: number
  missed_board_by_player: number
  [k: string]: number | null
}
export type RigStats = { rig_id: string | null; throws: number; detection: Detection }
export type RigsPayload = {
  rigs: RigStats[]
  source?: string
  own_rig_id?: string | null
  correction_streak?: CorrectionStreak | null
}

/** The count grid: one label column, one value column. The value column grows to the day
 *  ("12 days ago") and stays at least as wide as a count. The correction rows use it too.*/
const DET_ROW = 'grid grid-cols-[minmax(0,1fr)_minmax(4.5rem,max-content)] gap-x-2 px-3 py-2 items-start border-b border-line/60 last:border-0'

function detRow(label: string, value: string, extra = '', detail = ''): string {
  const sub = detail
    ? '<span class="block text-xs text-ink-muted" data-det-detail>' + esc(detail) + '</span>'
    : ''
  return '<div class="' + DET_ROW + '" data-det-row' + extra + '>'
    + '<span class="text-left min-w-0" data-det-label>' + esc(label) + sub + '</span>'
    + '<span class="text-right tabular-nums font-bold whitespace-nowrap" data-det-value>' + esc(value) + '</span></div>'
}

/** A value that is not known is a dash, never a 0. The correction rows use this same mark.*/
export const DASH = WITHHELD

/** This board's row: the one the board itself names (`own_rig_id`). A stats.db carried over from
 *  another card holds that board's row too; it is never shown as this board's. No name, or no row
 *  under it: null, and the page shows no card rather than somebody else's number.*/
export function ownRig(p: RigsPayload | null | undefined): RigStats | null {
  if (!p || !p.own_rig_id) return null
  return (p.rigs || []).find(r => r.rig_id === p.own_rig_id) || null
}

function n(v: number | null | undefined): number {
  return typeof v === 'number' && isFinite(v) ? v : 0
}

function darts(count: number): string {
  return count + (count === 1 ? ' dart' : ' darts')
}

/** A detection share with two decimals ("87.50%"), or the dash when the figure is missing. */
export function detectionPct(v: number | null | undefined): string {
  if (v == null || !isFinite(v)) return DASH
  return (100 * v).toFixed(2) + '%'
}

/** A detection millimetre figure with two decimals ("15.70 mm"), or the dash. */
export function detectionMm(v: number | null | undefined): string {
  if (v == null || !isFinite(v)) return DASH
  return Number(v).toFixed(2) + ' mm'
}

/** "87.50%", or the dash when nothing was judged. */
export function detectionShare(d: Detection | null | undefined): string {
  if (!d || !n(d.denominator) || d.detection_acceptance == null || !isFinite(d.detection_acceptance)) return DASH
  return detectionPct(d.detection_acceptance)
}

/** [label, count] for every count behind the share; a row with nothing in it is left out, except
 *  the first, so the card always says what it counted.*/
export function detectionRows(d: Detection): [string, number][] {
  const rows: [string, number][] = [
    ['Detected and left as scored', n(d.detected_ok)],
    ['Detected, then moved by you', n(d.detected_corrected)],
    ['Detected, then marked as a bounce-out', n(d.bounced_by_player)],
    ['Bounce-outs the board called', n(d.auto_bounce_ok)],
    ['Called a bounce-out, but the dart was in the board', n(d.auto_bounce_overturned)],
    ['Darts you had to add', n(d.added_by_player)],
    ['Bounce-outs you had to add', n(d.bounce_by_player)],
    ['Taken off as never thrown (👻)', n(d.phantoms)],
  ]
  return rows.filter((r, i) => i === 0 || r[1] > 0)
}

/** The notes under the counts: what is left out, and why a dash is a dash.*/
export function detectionNotes(d: Detection): string[] {
  const out: string[] = []
  if (!n(d.denominator)) out.push('No darts counted yet.')
  if (n(d.unstamped) > 0) {
    out.push(darts(n(d.unstamped)) + ' from before the board recorded this '
      + (n(d.unstamped) === 1 ? 'is' : 'are') + ' not counted.')
  }
  if (n(d.missed_board_by_player) > 0) {
    out.push(darts(n(d.missed_board_by_player)) + ' that missed the board '
      + (n(d.missed_board_by_player) === 1 ? 'is' : 'are') + ' not counted.')
  }
  if (n(d.unknown) > 0) out.push(darts(n(d.unknown)) + ' of unknown origin not counted.')
  return out
}

/** The card, or '' when the board has nothing to say (no payload, no rig): the page then shows
 *  no Detection card at all rather than an empty one.*/
export function detectionCard(p: RigsPayload | null | undefined): string {
  const rig = ownRig(p)
  if (!rig || !rig.detection) return ''
  const d = rig.detection
  let s = '<section class="su-card" id="stats-detection"><h3 class="su-h">Detection</h3>'
  s += '<div class="grid grid-cols-2 gap-2">'
  s += '<div class="rounded-theme bg-surface-2 px-3 py-2 text-center">'
    + '<div id="stats-detection-share" class="fig text-2xl font-bold text-ok-text tabular-nums">' + esc(detectionShare(d)) + '</div>'
    + '<div class="text-xs text-ink-muted">Right by itself</div></div>'
  s += '<div class="rounded-theme bg-surface-2 px-3 py-2 text-center">'
    + '<div id="stats-detection-n" class="fig text-2xl font-bold text-ok-text tabular-nums">'
    + esc(n(d.denominator) ? formatCount(n(d.denominator)) : DASH) + '</div>'
    + '<div class="text-xs text-ink-muted">Darts counted</div></div>'
  s += '</div>'
  const streak = correctionRows(p && p.correction_streak)
  if (n(d.denominator) || streak.length) {
    s += '<div class="rounded-theme bg-surface-2 overflow-hidden text-sm mt-2">'
    if (n(d.denominator)) {
      for (const [label, count] of detectionRows(d)) s += detRow(label, formatCount(count))
    }
    streak.forEach((row, i) => {
      const id = i === 0 ? ' id="stats-correction-streak"' : ''
      const mark = row.last ? ' data-last-correction' : ''
      s += detRow(row.label, row.value, ' data-streak-row' + mark + id, row.detail)
    })
    s += '</div>'
  }
  for (const note of detectionNotes(d)) s += '<p class="su-note">' + esc(note) + '</p>'
  s += '<p class="su-note">Right by itself = the board saw the dart and you left it as scored. '
    + 'A dart you moved, had to add or took off as never thrown counts against it. '
    + 'Counted on this board itself, no internet needed.</p>'
  s += '</section>'
  return s
}
