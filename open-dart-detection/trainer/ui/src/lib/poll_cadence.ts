/**
 * How often /poll fires when nothing has woken it.
 *
 * The floor is a FALLBACK, not the refresh rate. Both builds have a doorbell that
 * kicks an immediate poll the instant the board decides something:
 *
 *   LAN     — SSE on /events (poll.ts startEventNudge), fired by the board itself.
 *   Hosted  — board.tick over the live lane (app/relay_boot), plus a 5 s safety
 *             re-read for when no tick arrives at all.
 *
 * On the LAN a tick is a same-origin request to a Pi on the same switch: cheap,
 * and 400 ms is what the tablet has been tuned against for a year. Leave it.
 *
 * Hosted, the same tick is one ocdarts.com round trip that parks a row in the
 * hub's SQLite, wakes the board over the takeover websocket, waits for the answer
 * and deletes nothing. At 400 ms that is 9 000 hub writes an hour per tablet, for
 * a page whose actual updates all arrive on the doorbell anyway. 2 s cuts it to
 * 1 800/hour with no change to how fast a dart appears, because a dart has never
 * arrived on the floor — it arrives on the tick.
 *
 * DOM-free on purpose: node --test drives this file directly.
*/

/** LAN fallback cadence. Unchanged since 0.3.x — do not "unify" these two.*/
export const LAN_POLL_MS = 400

/**
 * Hosted fallback cadence. Kept BELOW relay_boot's 5 s safety re-read so the
 * hosted page still has a faster-than-safety floor of its own; kept at/above
 * 1.5 s so it is not a per-400-ms write against the hub.
*/
export const RELAY_POLL_MS = 2000

export function pollFloorMs(relay: boolean): number {
  return relay ? RELAY_POLL_MS : LAN_POLL_MS
}
