/**
 * ✓ Confirm with darts missing, where it ends the visit: the turn goes to the next player at once, so
 * a third dart thrown after it counts for them. The key row asks first.
 */

export type VisitSoFar = {
  state?: { game?: string; legs_to_win?: number | null; current?: number; players?: string[]; opening_phase?: boolean } | null
  held?: unknown[] | null
  preview_state?: { current?: number } | null
  preview_busted?: boolean
  preview_visit_closed?: boolean
  preview_over?: boolean
} | null | undefined

/** The games in which Confirm ends a short visit, beside every match with legs. In all others the
 *  visit goes on until the pull. test_short_visit_games.py holds this list against the games.*/
export const ENDS_AT_CONFIRM = ['beat_score', 'cricket', 'gotcha', 'killer', 'scram', 'tictactoe']

/** How many darts were thrown when Confirm would end the visit early; 0 = nothing to ask. A bust or
 *  a won leg has ended the visit already, and so has a dart that moved the turn on by itself (in
 *  Killer, taking one's own last life). An opening throw is one dart and no visit.*/
export function shortVisit(v: VisitSoFar): number {
  const n = v?.held?.length || 0, s = v?.state
  if (!n || n > 2 || !s || s.opening_phase) return 0
  if (typeof s.legs_to_win !== 'number' && !ENDS_AT_CONFIRM.includes(s.game || '')) return 0
  if (v.preview_busted || v.preview_visit_closed || v.preview_over) return 0
  return v.preview_state && v.preview_state.current !== s.current ? 0 : n
}

/** The question and the key that says yes to it. Alone at the board there is no turn to pass.*/
export function shortVisitAsk(n: number, v: VisitSoFar): { ask: string; yes: string } {
  const alone = v?.state?.players?.length === 1
  return { ask: 'Only ' + (n === 1 ? 'one dart' : 'two darts') + (alone ? '. End this visit?' : '. Pass the turn?'),
    yes: alone ? 'End the visit' : 'Pass the turn' }
}
