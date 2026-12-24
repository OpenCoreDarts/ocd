/**
 * The hosted page waited for its board and nothing came — say WHO or WHAT is missing.
 *
 * "Your board did not start the match" was printed whatever the reason:
 * to a player whose board WAS seated while the match waited for the OPPONENT's board, and
 * to a player whose opponent had simply ended the match. The hub's public
 * match state already says which of those it is; this turns it into one sentence, and says
 * whether to keep waiting (it will resolve on its own) or stop (it will not).
 *
 * DOM-free: node --test drives this file (hosted_stall.test.ts).
*/
import type { HubFacts } from '../turn_view.ts'

export type Stall = {
  msg: string
  /** wait = keep the "connecting" overlay and keep checking; error = stop and offer exits.*/
  kind: 'wait' | 'error'
  retry: boolean
  /** Offer End match (it only makes sense on a match that is still running).*/
  end: boolean
  /** The match is finished or ended — nothing to retry, nothing to end.*/
  over: boolean
}

function nm(s: unknown): string {
  return typeof s === 'string' ? s.trim() : ''
}

function seatHasBoard(hub: HubFacts, i: number): boolean {
  const s = Array.isArray(hub.seats) ? hub.seats[i] : null
  return !!(s && nm(s.board_identity))
}

/** Who ended it, from the viewer's side.*/
export function endedSentence(hub: HubFacts | null | undefined, mySlot: number | null): string {
  const players = (hub && hub.players) || []
  const bySeat = hub && (hub.voided_by_seat === 0 || hub.voided_by_seat === 1) ? hub.voided_by_seat : null
  if (bySeat !== null && bySeat === mySlot) return 'You ended this match'
  const who = nm(hub?.voided_by) || (bySeat !== null ? nm(players[bySeat]) : '')
  if (who) return `${who} ended the match`
  return 'This match was ended'
}

export function hostedStall(hub: HubFacts | null | undefined, mySlot: number | null): Stall {
  const stuck: Stall = {
    msg: 'Your board has not picked up the match — check it is switched on, in Trainer mode, and linked to ocdarts.com (its Settings → Outside control)',
    kind: 'error', retry: true, end: true, over: false,
  }
  if (!hub) return stuck
  const status = nm(hub.status)
  if (status === 'voided') {
    return { msg: endedSentence(hub, mySlot), kind: 'error', retry: false, end: false, over: true }
  }
  if (status === 'done') {
    const w = nm(hub.winner)
    return { msg: w ? `This match is over — ${w} won` : 'This match is over', kind: 'error', retry: false, end: false, over: true }
  }
  const players = hub.players || []
  if (mySlot === 0 || mySlot === 1) {
    const opp = 1 - mySlot
    const oppName = nm(players[opp]) || 'your opponent'
    if (!seatHasBoard(hub, mySlot)) {
      return { msg: 'Your board is not in this match yet — back in the room, pick it and press “Play on my board”', kind: 'error', retry: true, end: true, over: false }
    }
    if (!seatHasBoard(hub, opp)) {
      return {
        msg: `Waiting for ${oppName}’s board — ${oppName} has to press “Play on my board” in the room`,
        kind: 'wait', retry: false, end: true, over: false,
      }
    }
  }
  if (status === 'open') {
    return { msg: 'Waiting for both boards to join…', kind: 'wait', retry: false, end: true, over: false }
  }
  return stuck
}

/**
 * Whether the hosted overlay must take the page for this hub status.
 *
 * `revealed` is true once THIS page session has shown a live game. Reloading
 * `/board/<id>` after the match is already `done` must stall ("This match is
 * over") even when the board still holds leftover game-over state. A match that
 * finishes while the player is already watching keeps the summary / rematch
 * screen. `voided` always stalls.
 */
export function hostedHubStall(status: unknown, revealed: boolean): boolean {
  const s = typeof status === 'string' ? status.trim() : ''
  if (s === 'voided') return true
  if (s === 'done' && !revealed) return true
  return false
}
