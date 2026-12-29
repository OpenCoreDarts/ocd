/**
 * How long a tournament takes on one board: matches × (legs × minutes a leg + the walk between two
 * matches). The minutes come from the board's own matches (GET /tournament/pace); how much shorter
 * 301, 170 and single out are was measured once and is fixed here. Pure: no page, no fetch.
 */
export interface Pace {
  leg_501_do_avg_min: number
  leg_501_do_slow_min: number
  gap_avg_min: number
  gap_max_min: number
}
export interface SeatRules { start?: number; out?: string }
export interface Plan {
  format: string
  players: number
  legs_to_win: number
  final_legs_to_win?: number | null
  start: number
  out: string
  starter_mode: string
  /** Open pool: games each; null = everybody against everybody. */
  target_games?: number | null
  handicap?: boolean
  /** Who is in so far, with their own rules; used only with `handicap`. */
  seats?: SeatRules[]
}
export interface Playoffs { size: number; legs_to_win: number; final_legs_to_win?: number | null; bronze?: boolean }
export interface Estimate { matches: number; avgMin: number; maxMin: number }

const START: Record<number, number> = { 501: 1, 301: 0.72, 170: 0.52 }
const STRAIGHT_OUT = 0.75
const HANDICAP_GUESS = 0.85
const BULLOFF_MIN = 0.5
const LONG_EVENING_MIN = 210
/** Legs a first-to-N match usually takes. */
const USUAL_LEGS: Record<number, number> = { 1: 1, 2: 2.4, 3: 4, 4: 5.6 }

const usualLegs = (first: number) => USUAL_LEGS[first] ?? first * 1.4
const allLegs = (first: number) => 2 * first - 1
const factor = (start: number, out: string) => (START[start] ?? 1) * (out === 'straight' ? STRAIGHT_OUT : 1)

/** [usually, at most] matches, or [0, 0] for a format this page does not run. */
export function matchCount(format: string, players: number, targetGames: number | null): [number, number] {
  const pairs = (players * (players - 1)) / 2
  switch (format) {
    case 'single_elim': return [players - 1, players - 1]
    case 'double_elim': return [2 * players - 2, 2 * players - 1]
    case 'round_robin': return [pairs, pairs]
    case 'open_pool': {
      const n = targetGames ? Math.min(pairs, Math.ceil((players * targetGames) / 2)) : pairs
      return [n, n]
    }
    default: return [0, 0]
  }
}

function legFactor(p: Plan): number {
  if (!p.handicap) return factor(p.start, p.out)
  if (!p.seats || !p.seats.length) return HANDICAP_GUESS
  return p.seats.reduce((sum, s) => sum + factor(s.start ?? p.start, s.out ?? p.out), 0) / p.seats.length
}

function total(p: Plan, pace: Pace, usual: number, most: number, finals: number): Estimate {
  const f = legFactor(p)
  const bull = p.starter_mode.startsWith('bulloff') ? BULLOFF_MIN : 0
  const last = p.final_legs_to_win || p.legs_to_win
  const sum = (n: number, legs: (first: number) => number, leg: number, gap: number) =>
    ((n - finals) * legs(p.legs_to_win) + finals * legs(last)) * leg * f + n * (gap + bull)
  return {
    matches: usual,
    avgMin: sum(usual, usualLegs, pace.leg_501_do_avg_min, pace.gap_avg_min),
    maxMin: sum(most, allLegs, pace.leg_501_do_slow_min, pace.gap_max_min),
  }
}

export function estimateTournament(p: Plan, pace: Pace | null): Estimate | null {
  if (!pace || p.players < 2) return null
  const [usual, most] = matchCount(p.format, p.players, p.target_games ?? null)
  if (!usual) return null
  return total(p, pace, usual, most, p.format.endsWith('_elim') ? 1 : 0)
}

export function estimatePlayoffs(p: Plan, o: Playoffs, pace: Pace | null): Estimate | null {
  if (!pace || o.size < 2) return null
  const n = o.size - 1 + (o.bronze && o.size > 2 ? 1 : 0)
  return total({ ...p, legs_to_win: o.legs_to_win, final_legs_to_win: o.final_legs_to_win }, pace, n, n, 1)
}

function span(min: number): string {
  const m = Math.max(5, Math.round(min / 5) * 5)
  const h = Math.floor(m / 60)
  return [h ? h + ' h' : '', m % 60 ? (m % 60) + ' min' : ''].filter(Boolean).join(' ')
}

export function estimateText(e: Estimate): string {
  return `${e.matches} match${e.matches === 1 ? '' : 'es'} · about ${span(e.avgMin)}, up to ${span(e.maxMin)}`
}

export function longNote(format: string, e: Estimate | null): string {
  if (!e || e.avgMin <= LONG_EVENING_MIN) return ''
  const first = format === 'open_pool' ? 'Fewer games each' : 'An open pool'
  return `That is a long evening on one board. ${first}, best of 1, or 301 or 170 make it shorter.`
}
