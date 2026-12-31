/**
 * A tournament followed on a phone (`?viewer=1&follow=<tournament>`): what its page says. The page
 * is app/follow.ts, the code to scan is panes/follow_code.ts. Pure: no page, no fetch.
 */
import { fmtScore } from './score.ts'
import { pairName } from './tournament_formats.ts'
import { visitForSlots } from './visit_slots.ts'
import type { Pool, Slot } from './tournament_pool.ts'
import type { PollResponse } from './types.ts'

/** The tournament a viewer's link names, or null: then it follows the board. */
export function followAsked(search: string): string | null {
  const id = new URLSearchParams(search).get('follow') || ''
  return /^[0-9a-f]{8,64}$/.test(id) ? id : null
}

export interface Side { name: string; left: number | null; legs: number; turn: boolean; won: boolean }
/** The match on the board. `darts`: what stands in it now; `thrower`: in doubles, who throws. */
export interface LiveMatch { slot: string; sides: Side[]; darts: string[]; thrower: string; legs: boolean; opening: boolean }

/** This tournament's match on the board, or null. The scores count the darts still in the board, as
 *  the board's own screen does. */
export function liveMatch(v: PollResponse | null, tid: string): LiveMatch | null {
  const t = v?.tournament as { tid?: string; slot_id?: string } | null | undefined
  if (!v?.state || !t || t.tid !== tid) return null
  const s: Record<string, any> = { ...v.state, ...(v.preview_state || {}) }
  const teams: string[][] | null = Array.isArray(s.teams) ? s.teams : null
  const names: string[] = teams ? teams.map((p) => pairName(p[0], p[1])) : (s.players || []).map(String)
  const turn = teams ? s.current_team : s.current
  const winner = teams ? (typeof s.winner_team === 'number' ? names[s.winner_team] : null) : s.winner
  const number = (x: unknown): number | null => typeof x === 'number' ? x : null
  return {
    slot: String(t.slot_id || ''),
    sides: names.map((name, i) => ({
      name, left: number(s.remaining?.[i]), legs: number(s.legs?.[i]) ?? 0,
      turn: !v.is_over && turn === i, won: !!v.is_over && winner === name,
    })),
    darts: visitForSlots(v).map((d) => fmtScore(d)),
    thrower: teams && !v.is_over ? String(s.current_player || '') : '',
    legs: (number(s.legs_to_win) ?? 1) > 1,
    opening: !!s.opening_phase,
  }
}

/** The match after the one on the board: the next with nobody in it who is playing now. In a pool the
 *  board suggests it anew after every result, so without such a match nothing is promised. */
export function nextUp(t: Pick<Pool, 'format'> & { live_match?: { slot_id?: string; entrants?: string[] } | null; playable_slots?: Slot[] | null }): Slot | null {
  const slots = t.playable_slots || [], live = t.live_match
  if (!live) return slots[0] || null
  const busy = new Set(live.entrants || [])
  return slots.find((s) => s.slot_id !== live.slot_id && ![s.a, s.b, s.a2, s.b2].some((id) => id && busy.has(id))) || null
}
