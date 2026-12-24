/**
 * The thrower's camera before their first dart: whether this board page
 * WANTS it over the board. Pure state — no DOM, no transport. `app/opp_cam.ts` paints it; the
 * picture itself is put in by the page's host (the hosted page), never by this bundle.
 *
 * "The opponent" is the seat whose visit it is (three or more
 * players too): with two seats the other seat; with three or more whichever other seat is at the oche
 * now — the board's own replica says which (`display_current`, the thrower until their pull).
 *
 * Wanted (the picture) iff it is that seat's visit (`waiting_on` = 'opponent_throwing', not the
 * bull-off), their visit has no dart on the board yet — a bounce-out (BO, bounce=true) brings it
 * back, even over a close-up, while a visible MISS dart keeps its board close-up — and the viewer
 * has not tapped it away during this visit. A tap holds
 * until that seat's NEXT visit: a first dart that is voided is the same visit, and stays dismissed;
 * the next seat's visit is another one.
 *
 * Armed (the subscription, ONE stream) for the whole match outside the bull-off, including this
 * board's own visit, so the track is already playing when theirs starts: the thrower while their
 * visit stands (a miss may still bring them back), otherwise the next seat to throw that is not
 * this board's. Two seats: always the other seat. The watch page does not use this; it
 * subscribes when it wants the picture.
 *
 * The gate itself is the open MatchView's `thrower_cam.ts` — the same one a hosted watch
 * page runs for whoever throws. This file only says when the thrower is an opponent, and which.
*/
import { createThrowerCam } from '../../matchview/thrower_cam.ts'

/** Floor for a "high" checkout, even when the thrower's average is low. */
export const HIGH_FINISH_MIN = 80
/** Average multiplier: a stronger player needs a bigger finish to count as high. */
export const HIGH_FINISH_AVG_MULT = 1.4
/** Winning dart stays up this long before the Player Cam cut. */
export const HIGH_FINISH_HOLD_MS = 1000
/** How long Player Cam may cover the board after a high finish. */
export const HIGH_FINISH_CAM_MS = 6000

/** Checkout threshold: at least 80, or 1.4× the thrower's average when that is higher. */
export function highFinishThreshold(avg?: number | null): number {
  return typeof avg === 'number' && Number.isFinite(avg) && avg > 0
    ? Math.max(HIGH_FINISH_MIN, Math.round(avg * HIGH_FINISH_AVG_MULT))
    : HIGH_FINISH_MIN
}

/** True when this checkout's visit total meets the high-finish threshold. */
export function isHighFinish(visitTotal: number | null | undefined, avg?: number | null): boolean {
  return typeof visitTotal === 'number' && Number.isFinite(visitTotal)
    && visitTotal >= highFinishThreshold(avg)
}

export type OppCamView = {
  bound?: boolean | null
  slot?: number | null
  match_id?: string | null
  waiting_on?: string | null
  bull?: unknown
  last_seq?: number | null
  open_visit?: { darts?: unknown[] | null } | null
  opponent_board?: unknown
  other_boards?: unknown
}

/** The board's own replica of the match (`state` of /poll): who is at the oche, who throws next.*/
export type OppCamTurn = { display_current?: unknown; current?: unknown } | null | undefined

export type OppCam = {
  /** Every online envelope: `undefined` = a lean tick (no news), `null` = not in a match.
   *  `turn`: needed with three or more seats — without it, no seat is wanted.*/
  onOnline(o: OppCamView | null | undefined, turn?: OppCamTurn): void
  /** `cropTiles`: the opponent's close-ups this visit already shows (they beat a scoring dart).*/
  wanted(cropTiles?: number): boolean
  /** The seat whose camera is the picture now (wanted or not: a tap, a scoring dart); null = none.*/
  seat(): number | null
  /** In the match, not the bull-off: keep a camera subscribed.*/
  armed(): boolean
  /** The seat whose camera stays subscribed; null = none.*/
  armSeat(): number | null
  /** Three or more seats (`other_boards`): there is more than one opponent's camera.*/
  many(): boolean
  /** The viewer tapped it away: the board until their next visit.*/
  dismiss(): void
}

/** A bounce-out leaves no dart on the board; a visible MISS (e.g. near a double) keeps its close-up.*/
function bounceDart(d: unknown): boolean {
  if (!d || typeof d !== 'object') return false
  const o = d as { score?: unknown; bounce?: unknown }
  if (o.bounce === true || o.bounce === 1) return true
  return o.score === 'BO'
}

const seatNo = (v: unknown): number | null =>
  typeof v === 'number' && Number.isInteger(v) && v >= 0 ? v : null

export function createOppCam(): OppCam {
  let gate = createThrowerCam()
  let newestSeq = -1
  let match: string | null = null
  let arm: number | null = null
  let thrower: number | null = null
  let miss = false
  let several = false

  function reset(): void {
    gate = createThrowerCam(); newestSeq = -1; match = null; arm = null; thrower = null; miss = false
    several = false
  }

  function onOnline(o: OppCamView | null | undefined, turn?: OppCamTurn): void {
    if (o === undefined) return
    if (o === null || !o.bound) { reset(); return }
    if (o.open_visit === undefined) return                       // lean envelope
    const id = typeof o.match_id === 'string' ? o.match_id : null
    if (id !== match) { reset(); match = id }
    if (typeof o.last_seq === 'number' && Number.isFinite(o.last_seq)) {
      if (o.last_seq < newestSeq) return                         // older than what we know
      newestSeq = o.last_seq
    }
    const me = seatNo(o.slot)
    const many = Array.isArray(o.other_boards)
    several = many
    const two = !many && o.opponent_board !== undefined
    const seated = (two || many) && me !== null && !o.bull
    const n = many ? (o.other_boards as unknown[]).length + 1 : 2
    const valid = (s: number | null): s is number => s !== null && s !== me && s < n
    // Whose visit it is: two seats, the other one; more, the replica's seat at the oche.
    const holder = !seated ? null : two ? 1 - (me as number) : seatNo(turn?.display_current)
    const theirTurn = seated && o.waiting_on === 'opponent_throwing' && valid(holder)
    thrower = theirTurn ? holder : null
    // One stream: the thrower while their visit stands, else the next seat to throw but mine.
    let next: number | null = null
    if (seated && two) next = 1 - (me as number)
    else if (seated) {
      const cur = seatNo(turn?.current)
      next = valid(cur) ? cur : n > 1 ? ((me as number) + 1) % n : null
      if (!valid(next)) next = null
    }
    arm = thrower ?? next
    const list = o.open_visit && Array.isArray(o.open_visit.darts) ? o.open_visit.darts : []
    miss = theirTurn && list.length > 0 && bounceDart(list[list.length - 1])
    // One key per visit of one seat: a new key when another seat throws, or this one again.
    // A bounce-out counts as no dart on the board, so the picture comes back; a visible MISS keeps its close-up.
    gate.onVisit(thrower !== null ? `seat-${thrower}` : null, miss ? 0 : list.length)
  }

  return {
    onOnline,
    wanted: (cropTiles = 0) => gate.wanted(miss ? 0 : cropTiles),
    seat: () => thrower,
    armed: () => arm !== null,
    armSeat: () => arm,
    many: () => several,
    dismiss: () => gate.dismiss(),
  }
}
