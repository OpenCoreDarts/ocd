// The Detection card's correction rows. The server returns fields; the words are here.
// A kind this board cannot name stays unnamed. A count it cannot stand behind is the dash.

export type CorrectionDetail =
  | 'segment' | 'bed' | 'cosmetic' | 'missed_dart' | 'bounce_not_seen'
  | 'false_bounce' | 'phantom' | 'pull_too_soon'

export type CorrectionStreak = {
  state: 'clean_run' | 'none' | 'unreadable' | 'unknown_kind' | 'empty'
  darts: number | null
  last_ts: number | null
  kind: 'wrong_placement' | 'motion' | null
  detail: CorrectionDetail | null
}

/** The digits on the Detection card's count column. No thousands separator.*/
export function formatCount(n: number): string {
  return String(Math.trunc(n))
}

/** A value this board will not invent. The Detection card's empty value is this same mark.*/
export const WITHHELD = '—'

const STREAK = 'Darts since the last correction'
const LAST = 'Last correction'
const CANNOT = 'This board cannot say how long it has been since a correction.'

const DETAIL: Record<CorrectionDetail, string> = {
  segment: 'Wrong placement — the score was wrong.',
  bed: 'Wrong placement — the score was right, it was the inner or the outer single.',
  cosmetic: 'Wrong placement — the score was right, the marker was off.',
  missed_dart: 'Missed dart — the board did not see it.',
  bounce_not_seen: 'Bounce the board did not see — a dart bounced out.',
  false_bounce: 'False bounce call — the dart was in the board.',
  phantom: 'Phantom — the board showed a dart that was never thrown.',
  pull_too_soon: 'Pull too soon — the board took a dart off.',
}

const UNKNOWN = 'Kind unknown — this board cannot tell.'

/** Calendar days on the clock that is showing the page. Same day is "today".*/
export function ageWords(lastTs: number | null, nowMs: number): string | null {
  if (lastTs == null || !Number.isFinite(lastTs)) return null
  const then = new Date(lastTs * 1000)
  const now = new Date(nowMs)
  const a = Date.UTC(then.getFullYear(), then.getMonth(), then.getDate())
  const b = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())
  const days = Math.round((b - a) / 86400000)
  if (days <= 0) return 'today'
  if (days === 1) return 'yesterday'
  return days + ' days ago'
}

export type StreakRow = { label: string; value: string; detail: string; last: boolean }

function streakRow(value: string, detail = ''): StreakRow {
  return { label: STREAK, value, detail, last: false }
}

function lastRow(age: string, detail: string): StreakRow {
  return { label: LAST, value: age, detail, last: true }
}

function countOrDash(darts: number | null): string {
  if (darts == null || !Number.isFinite(darts)) return WITHHELD
  return formatCount(darts)
}

/** The streak row, and the last-correction row when a correction is on record.
 *  No rows when the board has no darts yet or the payload is missing.*/
export function correctionRows(
  s: CorrectionStreak | null | undefined,
  nowMs: number = Date.now(),
): StreakRow[] {
  if (!s || s.state === 'empty') return []
  if (s.state === 'unreadable') return [streakRow(WITHHELD, CANNOT)]
  if (s.state === 'unknown_kind') {
    return [streakRow(WITHHELD), lastRow(ageWords(s.last_ts, nowMs) ?? WITHHELD, UNKNOWN)]
  }
  if (s.state === 'none') return [streakRow(countOrDash(s.darts))]
  if (s.state !== 'clean_run') return []
  const detail = s.detail ? DETAIL[s.detail] : ''
  const age = ageWords(s.last_ts, nowMs)
  if (!detail || !age || s.darts == null) return [streakRow(WITHHELD, CANNOT)]
  return [streakRow(formatCount(s.darts)), lastRow(age, detail)]
}
