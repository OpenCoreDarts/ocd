/**
 * What the player is told when this board and ocdarts.com stop agreeing (/).
 *
 * Three different failures used to reach the same screen — none of it:
 *
 *  - `seat_lost`     the hub rejected our seat token (401). The bridge FREEZES the outbox,
 *                    so the darts are held, not lost; the person has to re-seat the board.
 *  - `disputed`      the hub REFUSED one of this visit's writes (a throw, a correction, a
 *                    removal). The board shows a dart the site does not have. Stays up
 *                    until the visit ends — it is a fact about this visit.
 *  - `divergence`    our replay of the hub journal and the hub disagree about the match
 *                    itself. Nothing local can fix that; the match has to be ended.
 *
 * plus `resumed_darts`, which is not a failure at all: the board restarted mid-visit, the
 * hub still holds the darts, and this board cannot re-check them.
 *
 * Ranked hardest-first: a lost seat means nothing is reaching the site AT ALL, so it wins
 * over a single refused dart. DOM-free on purpose — node --test drives this file.
*/

export type OnlineDispute = {
  /** which write the hub refused*/
  what?: string
  /** 1-based dart number in the visit, when we can name one*/
  dart?: number | null
  /** the hub's own words*/
  reason?: string | null
  /** the board's classification: not_your_turn | nothing_to_pull | match_over | …*/
  code?: string | null
  at?: number
}

export type OnlineAlertInput = {
  bound?: boolean
  seat_lost?: boolean
  disputed?: OnlineDispute | null
  divergence?: string
  resumed_darts?: number
}

export type OnlineAlert = {
  /** which of the four, or '' when there is nothing to say*/
  kind: '' | 'seat' | 'dispute' | 'divergence' | 'resumed'
  text: string
  /** true = red (something is wrong now), false = amber (a heads-up)*/
  severe: boolean
}

const NONE: OnlineAlert = { kind: '', text: '', severe: false }

function dartName(d?: number | null): string {
  return (typeof d === 'number' && d > 0) ? `dart ${d}` : 'a dart'
}

function because(reason?: string | null): string {
  const r = String(reason || '').trim()
  return r ? ` (${r})` : ''
}

/** The refusal, in a player's words — never "422", never the hub's field names.*/
export function disputeText(d: OnlineDispute): string {
  const dart = dartName(d.dart)
  const why = because(d.reason)
  // Not this board's turn: nothing for the player to repair — the board re-syncs from the
  // site by itself once the visit ends (bridge).
  if (d.code === 'not_your_turn') {
    return `⚠ ocdarts.com did not count ${dart} — it was not your turn. `
      + 'The board re-syncs itself after the pull.'
  }
  // Thrown while a pull was being taken back, and the corrected visit then ended the leg.
  // Nothing disagrees — the dart simply belongs to a leg that is over.
  if (d.code === 'stale_throw') {
    return `⚠ ${dart} came after the leg ended and does not count — pull it.`
  }
  switch (d.what) {
    case 'throw':
      return `⚠ ocdarts.com refused ${dart}${why} — the board and the site disagree. `
        + 'Pull your darts to re-sync.'
    case 'correction':
      return `⚠ ocdarts.com refused the fix to ${dart}${why} — the site still shows the `
        + 'old score. Pull your darts to re-sync.'
    case 'removal':
      return `⚠ ocdarts.com would not take ${dart} back${why} — the site still shows it. `
        + 'Pull your darts to re-sync.'
    case 'pull':
      return `⚠ ocdarts.com did not take the pull${why} — the site still thinks your darts `
        + 'are in the board.'
    default:
      return `⚠ ocdarts.com refused a change to this visit${why} — the board and the site `
        + 'disagree. Pull your darts to re-sync.'
  }
}

export function resumedText(n: number): string {
  const darts = n === 1 ? 'dart 1 is' : `darts 1–${n} are`
  // "picked this visit up" covers both ways it happens: this board restarted, or
  // ocdarts.com seated it mid-visit. Either way the frames are gone.
  // No instruction here: the turn line says whether to throw or pull, and the two
  // disagreed once the visit was full ("Throw the rest" beside "Visit full").
  return `↻ picked this visit up part-way — ${darts} already counted on ocdarts.com and `
    + 'cannot be corrected here.'
}

export const SEAT_LOST_TEXT =
  '⚠ seat lost — re-seat this board from ocdarts.com. Your darts are being held, '
  + 'nothing has been thrown away.'

export function divergenceText(msg: string): string {
  return `⚠ this board and ocdarts.com disagree about the match (${msg.trim()}). `
    + 'End the match on the site and start a fresh one.'
}

/** The ONE decision about which warning the online chrome shows.*/
export function onlineAlert(o: OnlineAlertInput | null | undefined): OnlineAlert {
  if (!o || !o.bound) return NONE
  if (o.seat_lost) return { kind: 'seat', text: SEAT_LOST_TEXT, severe: true }
  if (o.disputed) return { kind: 'dispute', text: disputeText(o.disputed), severe: true }
  const div = String(o.divergence || '').trim()
  if (div) return { kind: 'divergence', text: divergenceText(div), severe: true }
  const n = Number(o.resumed_darts || 0)
  if (n > 0) return { kind: 'resumed', text: resumedText(n), severe: false }
  return NONE
}
