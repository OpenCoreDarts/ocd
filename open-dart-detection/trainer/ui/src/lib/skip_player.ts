/**
 * Party 501's turn order: Skip player, Undo skip, sitting out for a while, and joining later.
 *
 * The two skip keys show only between visits: the current player has not started a visit, nothing
 * is held, the board is not disputed, and the game is not over. The pull restores them even while
 * ↩ Revert pull is still offered (`resumable`) — that window is exactly when the next player is
 * waiting, and hiding Skip there made the button unreachable after every auto-pull.
 *
 * Who sits out is asked on the player's own card, and the game says who can: somebody who waits
 * can leave while another player throws.
 */

export type TurnOrder = {
  can_skip?: boolean | null
  can_undo_skip?: boolean | null
  /** Seats out of the turn order, and seats that can leave or come back now. */
  sitting_out?: number[] | null
  can_sit_out?: number[] | null
  /** The score somebody new would start on, while they can still join. */
  join_on?: number | null
} | null | undefined

export type SkipPlayerView = {
  state?: TurnOrder
  is_over?: boolean | null
  throw_in_visit?: number | null
  held?: unknown[] | null
  disputed?: boolean | null
  /** Revert-pull window after an auto-pull. Skip is restored on the pull, so this is not a hide. */
  resumable?: boolean | null
}

function betweenVisits(v: SkipPlayerView | null | undefined, onlineBound: boolean): boolean {
  return !onlineBound && !v?.is_over
    && !(v?.throw_in_visit || 0) && !((v?.held || []).length) && !v?.disputed
}

export function skipPlayerShown(v: SkipPlayerView | null | undefined, onlineBound: boolean,
                                state: TurnOrder = v?.state): boolean {
  return state?.can_skip === true && betweenVisits(v, onlineBound)
}

export function undoSkipShown(v: SkipPlayerView | null | undefined, onlineBound: boolean,
                              state: TurnOrder = v?.state): boolean {
  return state?.can_undo_skip === true && betweenVisits(v, onlineBound)
}

/** The key to everybody in the game: beside Skip player, whether that is switched on or not. */
export function playersKeyShown(v: SkipPlayerView | null | undefined, onlineBound: boolean,
                                state: TurnOrder = v?.state): boolean {
  return Array.isArray(state?.can_sit_out) && betweenVisits(v, onlineBound)
}

export function isSittingOut(state: TurnOrder, seat: number): boolean {
  return !!state?.sitting_out?.includes(seat)
}

/** The key on a player's card, or null when this player cannot leave or come back now. */
export function sitOutKey(state: TurnOrder, seat: number,
                          onlineBound: boolean): { text: string; sitting: boolean } | null {
  if (onlineBound || !state?.can_sit_out?.includes(seat)) return null
  return isSittingOut(state, seat) ? { text: 'Back in', sitting: false } : { text: 'Sit out', sitting: true }
}

/** `next`: who throws now, when the change moved the turn. */
export function sitOutMsg(name: string, sitting: boolean, next: string | null): string {
  const said = sitting ? name + ' sits out' : name + ' is back in'
  if (next) return said + ' — ' + next + ' to throw'
  return sitting ? said + '. Tap the card to come back.' : said
}

/** Can somebody new come into this game from this page? It goes wherever a game can be started. */
export function canJoin(state: TurnOrder, onlineBound: boolean, canStart: boolean): boolean {
  return canStart && !onlineBound && typeof state?.join_on === 'number'
}

/** What joining means, before it is done. */
export function joinNote(on: number): string {
  return 'The new player starts on ' + on + ', the most anybody still has, and throws last in the round. '
    + 'This game does not count for their statistics.'
}

/** `out`: their finish, where every player has their own. */
export function joinedMsg(name: string, on: number, out?: boolean): string {
  return name + ' joins on ' + on + (out === undefined ? '' : ', ' + outWord(out) + ',') + ' and throws last in the round'
}
export const outWord = (doubleOut: boolean): string => doubleOut ? 'double out' : 'straight out'
/** How a new player finishes, true for double out: what was tapped for them, else what they had last
 *  time, else what the whole game plays. */
export function joinOut(state: { per_player?: { out?: unknown }[] } | null | undefined, own: boolean | undefined, tapped: boolean | null): boolean {
  const outs = state?.per_player || []
  return tapped ?? own ?? !(outs.length > 0 && outs.every((p) => p.out === 'straight'))
}
