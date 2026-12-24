/**
 * What a board with no stats server says.
 * Pure: the panes only paint these strings. An attached board keeps its own lines.
*/

/** The one sentence wherever a list or a number needs the server.*/
export const NO_STATS_SERVER = 'This board has no stats server.'

/** Match 501 ladder, when it has no rows. `offline` is the detached board.*/
export function ladderEmptyText(offline: boolean): string {
  return offline ? NO_STATS_SERVER : 'no matches yet — play 501 H2H!'
}

/** Stats strip for a player who has an ID. `offline` drops the central-stats half.*/
export function idLine(offline: boolean, hasCentralStats: boolean): string {
  if (offline) return '🔑 ID ✓'
  return '🔑 ID ✓ · ' + (hasCentralStats ? 'stats from all your boards' : 'no central stats yet')
}

/** Restore's failure line. A 409 carries the server's own detail; anything else stays generic.*/
export function restoreFailureText(status: number, detail: unknown): string {
  if (status === 409 && typeof detail === 'string' && detail) return detail
  return 'Restore failed — try again later'
}
