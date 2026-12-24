/** The X01 leaderboards' average columns: Ø over the leg, Ø of its first nine
 *  darts, Ø until 170 is left. The numbers ride in a row's `details`
 *  (trainer.boards.x01_averages); a row posted before the board sent them shows a dash, never a 0.*/
export const X01_AVG_HEAD = ['Ø', 'first 9', 'to 170']
const KEYS = ['avg', 'first9', 'avg_to_170']

/** The darts-to-finish boards of the X01 family — not Highest Finish, not the Elo ladder.*/
export function isX01DartsBoard(mode?: string | null): boolean {
  const m = String(mode || '')
  // x01_finish ranks a checkout and x01_180 counts visits: neither is a list of legs with averages.
  return m === 'x01' || (m.startsWith('x01_') && m !== 'x01_finish' && m !== 'x01_180')
}

export function x01AvgCells(details?: Record<string, unknown> | null): string[] {
  const d = details || {}
  return KEYS.map(k => {
    const v = d[k]
    return (typeof v === 'number' && isFinite(v) && v > 0) ? v.toFixed(1) : '—'
  })
}

/** A leaderboard row's time in ms — THE reader for it (the page's "when", the time window and "your recent"
 *  all use it). Central sends ISO text, a local board epoch seconds (as a number or as digits in a string).
 *  ISO without an offset is UTC: an old central sent it bare, and Date.parse would read it as local time.
 *  Anything else is 0, so it sorts last and falls out of every window, never NaN.*/
export function tsMs(ts: unknown): number {
  if (typeof ts === 'number') return isFinite(ts) && ts > 0 ? (ts > 1e12 ? ts : ts * 1000) : 0
  if (typeof ts !== 'string' || !ts.trim()) return 0
  let s = ts.trim()
  if (/^\d+(\.\d+)?$/.test(s)) { const n = Number(s); return n > 1e12 ? n : n * 1000 }
  if (/^\d{4}-\d{2}-\d{2}T/.test(s) && !/(Z|[+-]\d{2}:?\d{2})$/i.test(s)) s += 'Z'
  const p = Date.parse(s)
  return isFinite(p) ? p : 0
}

/** The rows set at or after `cutS` (epoch SECONDS; 0 = no window), ranked again from 1. *  the page compared central's ISO text with a number, so Week / Month / Year were empty on Group and Global.*/
export function inWindow<T extends { ts?: unknown }>(entries: T[], cutS: number): (T & { rank: number })[] | T[] {
  if (!cutS) return entries
  const cut = cutS * 1000
  return entries.filter(e => tsMs(e.ts) >= cut).map((e, i) => ({ ...e, rank: i + 1 }))
}

/** The newest `n` rows (showed the best runs, not today's).*/
export function recentFirst<T extends { ts?: unknown }>(rows: T[], n: number): T[] {
  return [...rows].sort((a, b) => tsMs(b.ts) - tsMs(a.ts)).slice(0, n)
}
