/**
 * Party 501 Skip player visibility.
 *
 * Shown only between visits: the current player has not started a visit, nothing is
 * held, the board is not disputed, and the game is not over. The pull restores the
 * button even while ↩ Revert pull is still offered (`resumable`) — that window is
 * exactly when the next player is waiting, and hiding Skip there made the button
 * unreachable after every auto-pull.
 */

export type SkipPlayerView = {
  state?: { can_skip?: boolean | null } | null
  is_over?: boolean | null
  throw_in_visit?: number | null
  held?: unknown[] | null
  disputed?: boolean | null
  /** Revert-pull window after an auto-pull. Skip is restored on the pull, so this is not a hide. */
  resumable?: boolean | null
}

export function skipPlayerShown(v: SkipPlayerView | null | undefined,
                                onlineBound: boolean,
                                state: { can_skip?: boolean | null } | null | undefined = v?.state,
                                ): boolean {
  return !!state && state.can_skip === true && !onlineBound && !v?.is_over
    && !(v?.throw_in_visit || 0) && !((v?.held || []).length) && !v?.disputed
}
