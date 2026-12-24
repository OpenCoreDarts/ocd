/**
 * Board-owned mutable state. App-shared fields live on st (lib/state.ts).
 * Nothing outside lib/board may write these during a drag.
*/
import type { ContactMm } from '../types'

/** The crosshair correction session (lib/board/crosshair.ts). bd.XH is null when inactive.*/
export type CrosshairEdit = {
  /** Held-dart slot being edited; 'auto' = the last committed dart, routed to /correct.*/
  idx: number | 'auto'
  /** No dart under the reticle yet (placing a missed dart) — always dirty once dragged.*/
  empty: boolean
  /** Where the dart was when the edit began; null for an empty slot. /correct's identity guard.*/
  original: ContactMm | null
  /** Board-mm under the fixed screen anchor — the value a commit saves.*/
  pending: ContactMm
  /** FIXED screen point the reticle sits on; the board slides under it.*/
  anchorClient: { x: number; y: number }
  /** Latched true by the first drag event — drives the dirty rule.*/
  dragged: boolean
  /** st.REV when the edit began, for race checks.*/
  revAtStart: number
  /** Idle timer handle (confirm === 'timeout'), null when unarmed.*/
  timer: ReturnType<typeof setTimeout> | null
}

export const bd: {
  svg: SVGSVGElement | null
  XH: CrosshairEdit | null
  XH_GEN: number
  _xhSlotSig: any
  _xhRaf: number
  _xhHl: boolean     // #seg-hl currently shows the crosshair's bed (hideCrosshair clears only that)
  _vb: number[]
  _vbAnim: number
  _vbTarget: number[] | null   // where an in-flight zoom is heading; null when settled
  _drag: any
  _panRaf: number
  _fm: any
  _fmRaf: number
  _lastDrag: string
  _zoomOutT: any
  _zoomOutHandler: any
} = {
  svg: null,
  XH: null,
  XH_GEN: 0,
  _xhSlotSig: null,
  _xhRaf: 0,
  _xhHl: false,
  _vb: [-200, -200, 400, 400],
  _vbAnim: 0,
  _vbTarget: null,
  _drag: null,
  _panRaf: 0,
  _fm: null,
  _fmRaf: 0,
  _lastDrag: '',
  _zoomOutT: null,
  _zoomOutHandler: null,
}

export const NS = 'http://www.w3.org/2000/svg'
export const ZOOM_HOLD_MS = 2000

/** A finger is moving the board (a drag that moved). The poller holds its board writes
 *  while this is true.*/
export function isDragBlocking(): boolean {
  return !!(bd._drag && bd._drag.moved)
}

/** Count a /poll that landed during a metered drag (the jank meter's polls column).*/
export function noteFmPoll(): void {
  if (bd._fm) bd._fm.polls++
}
