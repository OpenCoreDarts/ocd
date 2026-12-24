/**
 * "Your way" in the three dart fields: while the opponent throws, the route
 * THIS board's player would throw at the opponent's score with the darts they have left, in
 * this player's own checkout style — the same suggestion slots as my own visit, not a line on
 * their card, and not the opponent's plan.
 *
 * The board computes it (`online.your_way`, the same finish rules as the thrower's own slots);
 * this module decides whether the slots show it. Never the opponent's route, never in the
 * bull-off, not once their visit is full or busted (the board sends none). Their camera does
 * not hide it: the slots sit under the board. The card row stays in the markup and is collapsed.
 * Pure state — no DOM: `app/render.ts` paints the slots, `online.ts` leaves the card row empty.
*/

export type YourWayWire = {
  seat?: number | null
  route?: unknown[] | null
  kind?: string | null
} | null | undefined

export type YourWaySlots = { route: string[], kind: 'checkout' | 'setup' }

/** The suggestion slots while they throw, or null (bull-off, no route, not two seats).*/
export function yourWaySlots(w: YourWayWire, inBull: boolean): YourWaySlots | null {
  if (inBull || !w || typeof w.seat !== 'number' || !Array.isArray(w.route) || !w.route.length) return null
  return { route: w.route.map(String), kind: w.kind === 'setup' ? 'setup' : 'checkout' }
}

/** The card row is no longer painted. Kept so a caller still gets "nothing".*/
export function yourWayLine(_w: YourWayWire, _o: { inBull: boolean, covered: boolean }):
    { seat: number, text: string } | null {
  return null
}

// The newest envelope's line and the cover state, held so the cover (which the page's host flips
// between polls) can repaint the cards without an envelope.
let lastWire: YourWayWire = null
let lastInBull = false
let covered = false
let painter: (() => void) | null = null

/** online.ts, on every full online envelope.*/
export function noteYourWay(w: YourWayWire, inBull: boolean): void {
  lastWire = w ?? null
  lastInBull = inBull
}

/** app/opp_cam.ts: whether the opponent's camera covers the board right now.*/
export function setYourWayCovered(on: boolean): void {
  if (on === covered) return
  covered = on
  painter?.()
}

/** online.ts registers the card painter once.*/
export function onYourWayRepaint(fn: () => void): void { painter = fn }

/** The card row stays empty.*/
export function currentYourWay(): { seat: number, text: string } | null {
  return null
}

/** The slots to paint now. Their camera (`covered`) does not change them.*/
export function currentYourWaySlots(): YourWaySlots | null {
  return yourWaySlots(lastWire, lastInBull)
}

export function resetYourWayForTest(): void {
  lastWire = null; lastInBull = false; covered = false; painter = null
}
