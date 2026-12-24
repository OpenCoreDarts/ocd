/**
 * When the bull-off's 🖐 Pulled key may show. It is a MANUAL pull (POST /visit/new): the board
 * photographs itself as EMPTY without checking. Offered the moment the dart lands, it invites a
 * tap with the dart still in — that photo would make the dart part of the empty board.
 * So the key waits until an automatic pull would long have happened; good bull-off
 * pulls were seen ~5 s after the dart. Pure: the caller keeps
 * `since` and schedules a repaint `wakeInMs` from now.
*/
export const BULL_PULL_KEY_DELAY_MS = 8000

export function bullPullKeyDue(
  awaiting: boolean, since: number | null, now: number,
): { show: boolean; since: number | null; wakeInMs: number | null } {
  if (!awaiting) return { show: false, since: null, wakeInMs: null }
  const start = since ?? now
  const left = BULL_PULL_KEY_DELAY_MS - (now - start)
  return left <= 0 ? { show: true, since: start, wakeInMs: null }
                   : { show: false, since: start, wakeInMs: left }
}
