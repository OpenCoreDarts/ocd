// The tablet's report that a new dart is on screen (landing -> visible timing).
// Its own module, imported with .ts paths, so node:test can load it.
import { boardFetch, isRelay } from '../lib/transport.ts'

// The previous report's round trip, measured here (no clock is compared): on the hosted page the
// report itself crosses the hosting server, so the rig subtracts half of it to place the paint.
let lastRttMs: number | null = null

/** A new dart is on screen: tell the rig, after the browser has PAINTED it (two animation frames),
 *  so the decision log holds landing -> visible per dart (detection lag after
 *  the number ring, felt in online matches). The rig stamps it with its own clock: the tablet's
 *  clock never enters it. Sent from the board's own page and from the hosted page alike.
 *  Fire and forget; a lost report only loses a measurement.*/
export function reportShown(heldN: number | null, rev: number | null, relayed = false): void {
  const rendered = performance.now()
  const send = () => {
    const sent = performance.now()
    const body = {
      held_n: heldN, rev, hosted: isRelay(),
      paint_ms: Math.round(sent - rendered),
      rtt_ms: lastRttMs === null ? null : Math.round(lastRttMs),
      // the opponent's dart in an online match: it reached this screen through the hub, never
      // through this board's detection (the analysis keeps it apart)
      ...(relayed ? { relayed: true } : {}),
    }
    boardFetch('/client/shown', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }).then(() => { lastRttMs = performance.now() - sent }).catch(() => {})
  }
  if (typeof requestAnimationFrame === 'function') requestAnimationFrame(() => requestAnimationFrame(send))
  else send()
}

// Darts a person made: their "paint" is the player's own tap, it says nothing about detection.
const PLAYER_MADE = new Set(['manual-add', 'manual', 'missed-board'])

// The visit row's darts as last drawn; null until the first draw after a load, whose darts are
// not new (they landed before this page looked).
let onScreen: { own: number, relayed: number } | null = null

/** The ONE place a dart is reported painted: the visit row, which every path that
 *  draws a dart goes through (the rev-gap re-read of /status — how a real board's dart arrives,
 *  its /poll is lean under the DecisionWorker — Detect now, a takeout, the hosted page). `own` =
 *  this board's held darts, `relayed` = the opponent's open visit from the hub, `newestSource`
 *  = the newest own dart's source. Each new dart is reported once, after the browser painted it.*/
export function noteDartsOnScreen(own: number, relayed: number, rev: number | null,
                                  newestSource: string | null | undefined): void {
  const was = onScreen
  onScreen = { own, relayed }
  if (was === null) return
  if (own > was.own && !PLAYER_MADE.has(String(newestSource || ''))) reportShown(own, rev)
  if (relayed > was.relayed) reportShown(relayed, rev, true)
}

/** Forget the darts on screen (tests).*/
export function resetDartsOnScreen(): void {
  onScreen = null
}
