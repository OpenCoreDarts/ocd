/**
 * An open pool as its page reads it: which open matches fit the players standing at the board, and
 * the sentences around them. Pure — no page, no fetch.
 */
import { formatLabel, legsLabel, rulesText } from './tournament_setup.ts'

export interface Slot { slot_id: string; a: string | null; b: string | null; legs_to_win: number; friendly?: string }
export interface Entrant { name: string; retired?: boolean; npub?: string; start?: number; out?: string }
export interface Row {
  entrant: string; rank?: number; wins?: number; losses?: number; played?: number; win_pct?: number
  leg_diff?: number; qualified?: boolean; left?: boolean; note?: string
}
/** What this file reads of GET /tournament/{tid}. */
export interface Pool {
  format: string
  cfg: { start?: number; out?: string; legs_to_win?: number; target_games?: number | null; handicap?: boolean
    starter_mode?: string; ranked?: boolean; final_legs_to_win?: number | null }
  entrants: Record<string, Entrant>
  engine: { phase?: string; results?: Record<string, unknown> } | null
  standings: Row[] | null
}

export function entrantName(t: Pick<Pool, 'entrants'> | null, id: string | null | undefined): string {
  if (!id || !t) return 'TBD'
  const e = t.entrants && t.entrants[id]
  if (!e) return '?'                       // never an internal id
  return e.retired ? e.name + ' (retired)' : e.name
}

export const pairsLine = (t: Pool, s: Slot): string => entrantName(t, s.a) + ' vs ' + entrantName(t, s.b)

/** One tapped = that player's open matches; two or more = the open matches among them. */
export function openPairs<S extends Slot>(slots: S[], picked: string[]): S[] {
  if (!picked.length) return slots
  const hits = (s: S) => [s.a, s.b].filter((id) => id !== null && picked.includes(id)).length
  return slots.filter((s) => hits(s) === Math.min(2, picked.length))
}

export function noPairsText(t: Pool, picked: string[]): string {
  if (picked.length > 1) return 'They have already played each other. Tap another player, or clear.'
  return picked.length ? entrantName(t, picked[0]) + ' has played everybody here.' : 'Everybody has played everybody.'
}

export function poolMeta(t: Pool): string {
  const n = Object.keys(t.engine?.results || {}).length
  return [formatLabel(t.format), rulesText(t.cfg.start, t.cfg.out), legsLabel(t.cfg.legs_to_win),
    t.cfg.handicap ? 'handicap' : '', n + ' played'].filter(Boolean).join(' · ')
}

export function gamesPlayed(t: Pool): Record<string, number> {
  return Object.fromEntries((t.standings || []).map((r) => [r.entrant, r.played || 0]))
}

/** Said once everybody who is still here has the games they set out to play. */
export function poolDoneText(t: Pool): string {
  const goal = t.cfg.target_games
  const here = (t.standings || []).filter((r) => !r.left)
  if (!goal || !here.length || here.some((r) => (r.played || 0) < goal)) return ''
  return `Everybody has played ${goal} games. Play on, or start the playoffs.`
}

/** Why a match of a ranked tournament can not be ranked, whoever plays it. */
export function friendlyWhy(why: string | undefined): string {
  return why ? ({ start: 'ranked is 501', out: 'ranked is double out', handicap: 'handicap',
    legs: 'one leg is never ranked' } as Record<string, string>)[why] || '' : ''
}
