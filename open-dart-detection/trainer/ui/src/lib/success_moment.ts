import { pairCards } from './pair_cards.ts'

/** The success moment. The board derives it once, from the game's own verdict
 *  (trainer/pipeline/hold.is_success): in batch review as the view's `preview_success`, after an
 *  auto-commit as `success: true` stamped on the committed event. The UI never re-derives it per
 *  mode. This only turns that verdict into ONE pulse per event: it fires when the flag goes on,
 *  not again while the same darts are held, and is ready again once the pull clears them. A view
 *  without the field (a lean tick, an older board) changes nothing.*/
export type SuccessView = { preview_success?: boolean | null } | null | undefined

export function successTracker(): (v: SuccessView) => boolean {
  let on = false
  return (v) => {
    if (!v || v.preview_success === undefined || v.preview_success === null) return false
    const now = v.preview_success === true
    const fire = now && !on
    on = now
    return fire
  }
}

/** How long the pulse runs; the stylesheet's animation lasts as long (custom.css `.success-moment`).*/
export const SUCCESS_MS = 800

/** The fields of a game state the card choice reads — every card game's state() has them.*/
export type SeatState = {
  players?: unknown[] | null
  teams?: unknown[] | null
  is_over?: boolean | null
  winner?: unknown
  winners?: unknown[] | null
  winner_team?: unknown
  current?: number | null
  display_current?: number | null
  current_team?: number | null
  display_current_team?: number | null
  playing_for?: unknown
} | null | undefined

const isInt = (x: unknown): x is number => typeof x === 'number' && Number.isInteger(x) && x >= 0

/** Which scorecard the moment lights, by the game's own fields (one rule for every card view):
 *  a finished game → the WINNER's card (`winner_team` for a 2v2 side card, else `winner`'s seat; of
 *  a shared win the thrower's, if they are in it) — no card is on turn any more; otherwise (a leg won, a checkout made) → the THROWER's card, read
 *  from the state BEFORE the darts, because the state after a leg is already the next leg's.
 *  null when the game names nobody (a draw) — then no card glows.*/
export function successCard(was: SeatState, now: SeatState): number | null {
  const before = pairCards(was), after = pairCards(now)
  const pick = (a: unknown, b: unknown) => (isInt(a) ? a : isInt(b) ? b : null)
  const sideCards = (s: SeatState) => !!s && Array.isArray(s.teams) && s.teams.length === 2
  if (after && after.is_over) {
    if (sideCards(after)) {
      const t = after.winner_team
      const n = (t === null || t === undefined || t === '') ? NaN : Number(t)
      return isInt(n) ? n : null
    }
    const seats = Array.isArray(after.players) ? after.players : []
    const thrower = before ? pick(before.display_current, before.current) : null
    // the winner had their moment: this one is for whoever has just taken a place
    if (thrower !== null && before && before.playing_for) return thrower
    if (thrower !== null && Array.isArray(after.winners) && after.winners.indexOf(seats[thrower]) >= 0) return thrower
    const i = seats.indexOf(after.winner)
    return (after.winner !== null && after.winner !== undefined && i >= 0) ? i : null
  }
  if (!before) return null
  return sideCards(before)
    ? pick(before.display_current_team, before.current_team)
    : pick(before.display_current, before.current)
}

export type SuccessMomentView = (NonNullable<SuccessView> & {
  batch?: boolean | null
  throws_in_session?: number | null
  state?: SeatState
  preview_state?: SeatState
}) | null | undefined

export type StampedEvent = { type?: string; success?: boolean | null }

/** The whole moment, clock injected: `arm` takes committed events (announce()), `onView` fires at
 *  most once per event, `active` says which card is lit and how far into the pulse it is — so a
 *  card the next repaint RE-CREATES joins the running pulse instead of starting a new one.
 *
 *  A stamped event fires only for an auto-commit seen live:
 *  - not in batch review (the view's own `batch`): the preview pulsed for those darts already,
 *    and the commit's events at the pull must not pulse again — a reloaded tablet included;
 *  - not on the page's first view: a reload or resume re-serves the board's last events;
 *  - not twice for one committed dart: the board re-serves its last events on a later catch-up,
 *    so the fire is keyed to `throws_in_session` until a dart is committed or undone.*/
export function successMoment() {
  const edge = successTracker()
  let armed = false
  let seen = false
  let firedKey: number | null = null
  let firedAt: number | null = null
  let card: number | null = null
  return {
    arm(events: readonly StampedEvent[] | null | undefined): void {
      if (Array.isArray(events) && events.some(e => !!e && e.success === true)) armed = true
    },
    onView(v: SuccessMomentView, before: SeatState, now: number): boolean {
      let fire = edge(v)
      if (v) {
        const key = typeof v.throws_in_session === 'number' ? v.throws_in_session : null
        if (firedKey !== null && key !== null && key !== firedKey) firedKey = null
        if (armed && seen && v.batch !== true && (key === null || key !== firedKey)) {
          fire = true
          firedKey = key
        }
        seen = true
      }
      armed = false
      if (!fire || !v) return false
      const preview = !!v.preview_success && v.preview_state
      card = preview ? successCard(v.state, v.preview_state) : successCard(before, v.state)
      firedAt = now
      return true
    },
    active(now: number): { card: number | null; elapsed: number } | null {
      if (firedAt === null) return null
      const elapsed = now - firedAt
      return elapsed >= 0 && elapsed < SUCCESS_MS ? { card, elapsed } : null
    },
  }
}

