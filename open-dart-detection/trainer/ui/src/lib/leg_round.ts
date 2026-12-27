/**
 * Which round a two-player leg is in, from each player's darts THIS leg (the engine counts
 * darts still in the board). A round is one visit each, so the player with fewer completed
 * visits decides: after the starter's first three darts it is still round 1.
*/
export function legRound(darts: ReadonlyArray<number | null | undefined> | null | undefined): number | null {
  if (!Array.isArray(darts) || darts.length < 2) return null
  const n = darts.slice(0, 2).map((d) => (typeof d === 'number' && isFinite(d) && d >= 0 ? d : null))
  if (n[0] === null || n[1] === null) return null
  return Math.floor(Math.min(n[0], n[1]) / 3) + 1
}

/**
 * The round under ONE player's card. The board's match state carries `seat_rounds` per player since 0.10.26 (not `rounds`: that is a game's total, as in "Rd 3/25") — visits started,
 * the next one counting for whoever is to throw. An older board has none: then both cards keep
 * the shared leg round above.
*/
export function seatRound(
  state: { seat_rounds?: ReadonlyArray<unknown> | null; darts?: ReadonlyArray<number | null | undefined> | null } | null | undefined,
  seat: number,
): number | null {
  if (!state) return null
  const r = state.seat_rounds
  if (Array.isArray(r)) {
    const v = r[seat]
    return typeof v === 'number' && Number.isInteger(v) && v >= 1 ? v : null
  }
  return legRound(state.darts)
}

type RoundState = { round?: unknown; rounds?: unknown; darts?: unknown; darts_thrown?: unknown } | null | undefined

function num(v: unknown): number | null {
  return typeof v === 'number' && isFinite(v) && v >= 0 ? v : null
}

function roundOf(s: RoundState): { rd: number | null; total: number | null; darts: number | null } {
  if (!s) return { rd: null, total: null, darts: null }
  const darts = num(s.darts) ?? num(s.darts_thrown)
  const own = num(s.round)
  const rd = own !== null && own >= 1 ? own : (darts !== null ? Math.floor(darts / 3) + 1 : null)
  const total = num(s.rounds)
  return { rd, total: total && total >= 1 ? total : null, darts }
}

/** "Rd 10" or "Rd 4/25" under ONE player's card, from that player's own state.
 * The one-player card carries its round like the two-player and online cards.*/
export function playerRoundLabel(s: RoundState): string {
  const { rd, total } = roundOf(s)
  return rd === null ? '' : 'Rd ' + rd + (total ? '/' + total : '')
}

/** The status bar's idle line: the round when no score display carries it, else nothing. Never a
 * dart counter — the status cell says what to do, and an empty slot is better than "4 darts".*/
export function statusLine(s: RoundState, cardsCarryRound: boolean): string {
  return cardsCarryRound ? '' : playerRoundLabel(s)
}

/** "F9 60.1" under Ø on every score display; '' until the engine has nine
 *  darts (it sends null before that — the number would only repeat Ø). */
export function first9Label(v: unknown): string {
  return typeof v === 'number' && isFinite(v) && v >= 0 ? 'F9 ' + v.toFixed(1) : ''
}

/** On the card of a player whose scoring has not opened yet (Double-In): it stands where the average
 *  goes, which would only say 0. '' for everyone else.*/
export function doubleInLine(waits: unknown, over?: boolean): string {
  return waits === true && !over ? 'Double in' : ''
}

/** The whole match after this leg's number, in brackets (both the leg and the match stay visible). '' while there is none (leg 1: the match is this leg).*/
export function matchPart(v: unknown): string {
  return typeof v === 'number' && isFinite(v) && v >= 0 ? ' (' + v.toFixed(1) + ')' : ''
}
