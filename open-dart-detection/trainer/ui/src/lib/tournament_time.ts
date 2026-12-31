/**
 * How long a tournament takes on one board: matches × (legs × minutes a leg + the walk between two
 * matches). The minutes come from the board's own matches (GET /tournament/pace); how much shorter
 * 301, 170 and single out are was measured once and is fixed here. Pure: no page, no fetch.
 */
import { isDoubles, isPoolFormat, playersNeeded } from './tournament_formats.ts'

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
  /** Groups and finals: with semi-finals (default) or straight to the places. */
  semis?: boolean
  handicap?: boolean
  /** Who is in so far, with their own rules; used only with `handicap`. */
  seats?: SeatRules[]
}
export interface Playoffs { size: number; legs_to_win: number; final_legs_to_win?: number | null; bronze?: boolean }
export interface Finals { semis: boolean; legs_to_win: number; final_legs_to_win?: number | null }
export interface Estimate {
  matches: number; avgMin: number; maxMin: number
  /** Between two matches of one player, on average; 0 with four players or fewer. */
  waitMin?: number
}

const START: Record<number, number> = { 501: 1, 301: 0.72, 170: 0.52 }
const STRAIGHT_OUT = 0.75
const HANDICAP_GUESS = 0.85
const BULLOFF_MIN = 0.5
const LONG_EVENING_MIN = 210
/** With four players one match lies between two of the same player: nobody calls that a wait. */
const WAIT_FROM_PLAYERS = 5
const WAIT_SAID_MIN = 15
const LONG_WAIT_MIN = 30
/** Legs a first-to-N match usually takes. */
const USUAL_LEGS: Record<number, number> = { 1: 1, 2: 2.4, 3: 4, 4: 5.6 }

const usualLegs = (first: number) => USUAL_LEGS[first] ?? first * 1.4
const allLegs = (first: number) => 2 * first - 1
const factor = (start: number, out: string) => (START[start] ?? 1) * (out === 'straight' ? STRAIGHT_OUT : 1)

/** Groups and finals, after the groups: semi-finals and a match for each place, by players. */
const AFTER_GROUPS: Record<number, number> = { 6: 5, 7: 7, 8: 8, 9: 8, 10: 9 }

/** [usually, at most] matches, or [0, 0] for a format this page does not run. */
export function matchCount(format: string, players: number, targetGames: number | null, semis = true): [number, number] {
  const pairs = (players * (players - 1)) / 2
  switch (format) {
    case 'single_elim': return [players - 1, players - 1]
    case 'double_elim': return [2 * players - 2, 2 * players - 1]
    case 'round_robin': return [pairs, pairs]
    case 'open_pool': {
      const n = targetGames ? Math.min(pairs, Math.ceil((players * targetGames) / 2)) : pairs
      return [n, n]
    }
    case 'open_doubles': {                    // four at a time
      const n = players < 4 ? 0 : Math.ceil((players * (targetGames || 3)) / 4)
      return [n, n]
    }
    case 'groups_finals': {
      const b = Math.floor(players / 2), a = players - b
      const n = AFTER_GROUPS[players] ? (a * (a - 1) + b * (b - 1)) / 2 + (semis ? AFTER_GROUPS[players] : b) : 0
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
  const [usual, most] = matchCount(p.format, p.players, p.target_games ?? null, p.semis !== false)
  if (!usual) return null
  const e = total(p, pace, usual, most, p.format.endsWith('_elim') || p.format === 'groups_finals' ? 1 : 0)
  const atOnce = playersNeeded(p.format)
  return { ...e, waitMin: p.players < WAIT_FROM_PLAYERS ? 0 : (p.players / atOnce - 1) * e.avgMin / e.matches }
}

export function estimatePlayoffs(p: Plan, o: Playoffs, pace: Pace | null): Estimate | null {
  if (!pace || o.size < 2) return null
  const n = isDoubles(p.format) ? 1 : o.size - 1 + (o.bronze && o.size > 2 ? 1 : 0)
  return total({ ...p, legs_to_win: o.legs_to_win, final_legs_to_win: o.final_legs_to_win }, pace, n, n, 1)
}

/** `left`: the matches still to play, as the board counts them. */
export function estimateFinals(p: Plan, o: Finals, left: number, pace: Pace | null): Estimate | null {
  if (!pace || !left) return null
  return total({ ...p, legs_to_win: o.legs_to_win, final_legs_to_win: o.final_legs_to_win }, pace, left, left, 1)
}

/** Kept together: a line never breaks inside it. */
export const whole = (text: string): string => text.replace(/ /g, '\u00a0')

export function span(min: number): string {
  const m = Math.max(5, Math.round(min / 5) * 5)
  const h = Math.floor(m / 60)
  return whole([h ? h + ' h' : '', m % 60 ? (m % 60) + ' min' : ''].filter(Boolean).join(' '))
}

export const matchesText = (n: number): string => n + (n === 1 ? ' match' : ' matches')

export const waitText = (e: Estimate): string =>
  (e.waitMin || 0) < WAIT_SAID_MIN ? '' : `about\u00a0${span(e.waitMin!)}\u00a0wait between matches`

export function estimateText(e: Estimate): string {
  return [matchesText(e.matches), `about\u00a0${span(e.avgMin)}, up\u00a0to\u00a0${span(e.maxMin)}`, waitText(e)]
    .filter(Boolean).join(' · ')
}

/** What is said over a long evening or a long wait: only what is not chosen already. */
export function longNote(p: Plan, e: Estimate | null): string {
  if (!e) return ''
  if (e.avgMin <= LONG_EVENING_MIN) {
    if ((e.waitMin || 0) <= LONG_WAIT_MIN) return ''
    const ways = [p.legs_to_win > 1 ? 'best of 1' : '', p.start > 301 ? '301' : '', p.start > 170 ? '170' : '',
      p.out === 'straight' ? '' : 'straight out'].filter(Boolean)
    const last = ways.pop()
    return 'That is a long wait on one board.'
      + (last ? ' Shorter with ' + [ways.join(', '), last].filter(Boolean).join(' or ') + '.' : '')
  }
  const ways = [
    p.format === 'round_robin' || p.format === 'double_elim' ? 'an open pool' : '',
    isPoolFormat(p.format) && (p.target_games ?? 4) > 2 ? 'fewer games each' : '',
    p.legs_to_win > 1 ? 'best of 1' : '',
    p.start > 170 ? 'a lower start' : '',
    p.out === 'straight' ? '' : 'straight out',
  ].filter(Boolean)
  const last = ways.pop()
  const shorter = [p.format === 'groups_finals' && p.semis !== false ? 'without semi-finals' : '',
    last ? 'with ' + [ways.join(', '), last].filter(Boolean).join(' or ') : ''].filter(Boolean).join(' or ')
  return 'That is a long evening on one board.' + (shorter ? ' Shorter ' + shorter + '.' : '')
}
