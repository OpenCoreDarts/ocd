// The result screen's one line about a ranked match's rating (a rating that is not
// counted yet says so). Central counts a ranked match once its darts are on record, unless the board
// was taken off the ratings; the board asks again while it is pending, and a match
// with a guest is ranked on this board only.

export type RatingView = {
  ranked?: boolean
  elo?: Record<string, { before: number; after: number }> | null
  elo_status?: string | null
  elo_reason?: string | null
}

const REASONS: Record<string, string> = {
  untrusted_rig: 'this board is not trusted for ratings yet',
  no_run_id: "this board's software is too old to rate",
  no_rig: "this board's software is too old to rate",
  unproven_rig: "a player's ID is not proven on this board",
  ambiguous_name: 'two Player IDs share a name here',
  same_player: 'both sides are the same Player ID',
  shared_name: 'two Player IDs share a name here',
  run_id_taken: 'another board already sent this match',
}

/** The line to show, or null when the before → after numbers say it all.*/
export function ratingLine(m: RatingView, stuck: boolean): string | null {
  if (m.elo && Object.keys(m.elo).length) return null
  switch (m.elo_status) {
    case 'local': return 'Ranked on this board'
    case 'pending': return 'Rating: waiting for confirmation'
    case 'unconfirmed': return 'Rating: not confirmed by the server'
    case 'rejected': {
      const why = REASONS[m.elo_reason || '']
      return why ? 'Rating: not counted — ' + why : 'Rating: not counted'
    }
    case 'counted': return null
    default:
      return stuck ? 'Elo: not synced yet — it lands once this board reaches the server' : 'Elo: syncing…'
  }
}

/** Whether to stop asking: the rating arrived, or will not change any more.*/
export function ratingSettled(m: RatingView): boolean {
  if (m.elo && Object.keys(m.elo).length) return true
  return ['counted', 'rejected', 'local', 'unconfirmed'].includes(m.elo_status || '')
}
