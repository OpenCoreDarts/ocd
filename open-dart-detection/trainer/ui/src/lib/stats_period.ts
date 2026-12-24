// The Stats page by time range: Week / Month / Year beside the count windows. A period
// is the leaderboards' own — this week from Monday, this calendar month, this year, in the tablet's time
// zone — and it is compared with the full period before. Pure; panes/stats_player.ts paints with it.

export type PeriodKey = 'week' | 'month' | 'year'
export type StatsWindow = number | PeriodKey

export const PERIODS: readonly { key: PeriodKey; label: string }[] = [
  { key: 'week', label: 'Week' }, { key: 'month', label: 'Month' }, { key: 'year', label: 'Year' },
]

export function isPeriod(w: unknown): w is PeriodKey {
  return w === 'week' || w === 'month' || w === 'year'
}

/** Where the period and the one before it start, in epoch seconds (local midnight).*/
export function periodBounds(kind: PeriodKey, now: Date): { since: number; prevSince: number } {
  const y = now.getFullYear(), m = now.getMonth()
  let cur: Date, prev: Date
  if (kind === 'week') {
    cur = new Date(y, m, now.getDate() - ((now.getDay() + 6) % 7))
    prev = new Date(cur.getFullYear(), cur.getMonth(), cur.getDate() - 7)
  } else if (kind === 'month') {
    cur = new Date(y, m, 1)
    prev = new Date(y, m - 1, 1)
  } else {
    cur = new Date(y, 0, 1)
    prev = new Date(y - 1, 0, 1)
  }
  return { since: cur.getTime() / 1000, prevSince: prev.getTime() / 1000 }
}

/** The window part of the /stats/player request: a count, or a time range.*/
export function windowQuery(w: StatsWindow, now: Date): string {
  if (!isPeriod(w)) return '&window=' + w
  const b = periodBounds(w, now)
  return '&since=' + b.since + '&prev_since=' + b.prevSince
}

type WindowCounts = { unit: string; current: number; previous: number; trend_ok: boolean; excluded_incomplete: number }

function count(n: number, unit: string): string {
  return n + ' ' + (n === 1 ? unit.replace(/s$/, '') : unit)
}

/** The line under the switch in period mode: both sides named.*/
export function periodNote(kind: PeriodKey, w: WindowCounts): string {
  const bits = ['this ' + kind + ': ' + count(w.current, w.unit), 'last ' + kind + ': ' + count(w.previous, w.unit)]
  if (!w.trend_ok) bits.push('too few to compare — no trend shown')
  if (w.excluded_incomplete > 0) {
    bits.push(count(w.excluded_incomplete, 'unfinished ' + w.unit) + ' left out, so these will not match the board totals')
  }
  return bits.join(' · ')
}
