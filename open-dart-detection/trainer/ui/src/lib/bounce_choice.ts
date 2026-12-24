/**
 * 💥 Bounce on an empty slot: "Hit the board, fell out" or "Missed the board".
 * DOM-free so node --test drives it; app/actions wires it and app/visit paints it.
 *
 * Only ADDING a dart gets the choice. 💥 on a dart that is on the card turns that dart into a
 * bounce-out in one tap, as before. A board that cannot take a missed dart (older than 0.11.43,
 * the bull-off, no batch review, or a bridge that does not relay the route) keeps the one-tap
 * bounce-out: never a key that does nothing.
*/

export type BounceTap =
  | 'pick'         // nothing selected: ask which slot
  | 'bounce-dart'  // a dart on the card: it bounced out (one tap)
  | 'choose'       // an empty slot, the board takes both: offer the two
  | 'add-bounce'   // an empty slot, only the bounce-out exists here (one tap)

export interface BounceInput {
  sel: number | null
  heldN: number
  missedOk: boolean
}

export function bounceTap(i: BounceInput): BounceTap {
  if (i.sel == null) return 'pick'
  if (i.sel < i.heldN) return 'bounce-dart'
  return i.missedOk ? 'choose' : 'add-bounce'
}

/** The board says POST /review/missed would take a dart now (GameView.review_missed), and this
 *  tab has not seen the route refused.*/
export function missedOffered(view: { review_missed?: boolean } | null | undefined,
                              refused: boolean): boolean {
  return !!(view && view.review_missed === true) && !refused
}

/** Open only for the slot it was opened on, while that slot is still empty and still offered.
 *  Any out-of-band change (a dart landed, the slot was deselected) closes it by itself.*/
export function choiceOpen(openAt: number | null, i: BounceInput): boolean {
  return openAt != null && openAt === i.sel && bounceTap(i) === 'choose'
}

/** The board does not have the route (404/405), or the hosted lane does not relay it (403).*/
export function missedRefused(status: number): boolean {
  return status === 403 || status === 404 || status === 405
}

export const MISSED_REFUSED_MSG =
  'this board cannot record “Missed the board” yet — nothing was added. Update the board; 💥 here now adds a bounce-out'

export function choicePrompt(n: number): string {
  return 'dart ' + n + ': hit the board and fell out, or missed the board?'
}
