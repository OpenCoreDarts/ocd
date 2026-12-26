/**
 * Opponent dart pins on the drawn board: which dart just landed, whether that
 * landing is dramatic enough to zoom, the brief auto-zoom hold, and the throwing
 * seat's colour. Pure state — no DOM. The visit painter reads it.
 *
 * A poll re-render with the same dart count and coordinates must not look like a
 * new landing: ripples and auto-zoom fire once per dart that gains numeric mm.
 */

export const OPP_ZOOM_HOLD_MS = 1200
export const OPP_RIPPLE_MS = 400
export const WIRE_NEAR_MM = 3

const SEAT_HEX = /^#[0-9a-fA-F]{6}$/

export type OppPinMm = { x: number, y: number }

export type OppPinDart = {
  ring?: string | null
  confirmed_mm?: { x?: unknown, y?: unknown } | null
  x?: unknown
  y?: unknown
}

export type WireGeom = {
  inner_bull_mm: number
  outer_bull_mm: number
  triple_inner_mm: number
  triple_outer_mm: number
  double_inner_mm: number
  double_outer_mm: number
}

export type OppArrival = { index: number, x: number, y: number }
export type OppRipple = OppArrival & { ageMs: number }

export type OppZoomGuards = {
  localVisit: boolean
  crosshair: boolean
  coverVisible: boolean
}

export type OppZoomSched = {
  zoomToDart: (x: number, y: number) => void
  zoomReset: () => void
  setTimeout: (fn: () => void, ms: number) => unknown
  clearTimeout: (id: unknown) => void
}

function finiteMm(d: OppPinDart | null | undefined): OppPinMm | null {
  if (!d) return null
  const mm = d.confirmed_mm
  const x = mm && typeof mm.x === 'number' ? mm.x : d.x
  const y = mm && typeof mm.y === 'number' ? mm.y : d.y
  if (typeof x !== 'number' || typeof y !== 'number') return null
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null
  return { x, y }
}

/** Distance to the nearest scoring wire. Ring wires always; sector wires only where they are, from the outer
 *  bull to the outer double ring. */
export function minWireDistMm(x: number, y: number, geom: WireGeom): number {
  const r = Math.hypot(x, y)
  const rings = [
    geom.inner_bull_mm, geom.outer_bull_mm,
    geom.triple_inner_mm, geom.triple_outer_mm,
    geom.double_inner_mm, geom.double_outer_mm,
  ]
  let dist = Math.min(...rings.map((wire) => Math.abs(r - wire)))
  if (r > geom.outer_bull_mm && r <= geom.double_outer_mm) {
    for (let i = 0; i < 20; i++) {
      const ang = (81 - 18 * i) * Math.PI / 180
      dist = Math.min(dist, Math.abs(x * Math.sin(ang) - y * Math.cos(ang)))
    }
  }
  return dist
}

/** Double, treble, bull, or within 3 mm of a scoring wire. */
export function isDramaticOpponentDart(dart: OppPinDart | null | undefined, geom: WireGeom | null | undefined): boolean {
  if (!dart) return false
  const ring = dart.ring
  if (ring === 'double' || ring === 'triple' || ring === 'bull') return true
  const mm = finiteMm(dart)
  if (!mm || !geom) return false
  return minWireDistMm(mm.x, mm.y, geom) <= WIRE_NEAR_MM
}

/** Hub seat colour when it is `#rrggbb`; otherwise the caller's board-dart fallback. */
export function oppSeatColor(colors: unknown, seat: unknown, fallback: string): string {
  if (!Array.isArray(colors)) return fallback
  const i = typeof seat === 'number' ? seat : Number(seat)
  if (!Number.isInteger(i) || i < 0 || i >= colors.length) return fallback
  const c = colors[i]
  return typeof c === 'string' && SEAT_HEX.test(c) ? c : fallback
}

export function createOppArrivals(opts: { now?: () => number, rippleMs?: number } = {}) {
  const now = opts.now ?? (() => Date.now())
  const rippleMs = opts.rippleMs ?? OPP_RIPPLE_MS
  let key = ''
  let seen: boolean[] = []
  let last: (OppArrival & { t0: number }) | null = null

  const reset = () => { key = ''; seen = []; last = null }

  return {
    reset,
    /** The dart that just gained numeric mm on this opponent visit, or null. */
    note(visitKey: string, darts: ReadonlyArray<OppPinDart> | null | undefined): OppArrival | null {
      const list = darts || []
      if (!visitKey || !list.length) { reset(); return null }
      if (visitKey !== key) { key = visitKey; seen = []; last = null }
      if (list.length < seen.length) seen = seen.slice(0, list.length)
      let arrived: OppArrival | null = null
      for (let i = 0; i < list.length; i++) {
        const mm = finiteMm(list[i])
        if (!mm) continue
        if (seen[i]) continue
        seen[i] = true
        arrived = { index: i, x: mm.x, y: mm.y }
      }
      if (arrived) last = { ...arrived, t0: now() }
      return arrived
    },
    /** Last landing while its ripple window is open, so a poll re-render can keep painting it. */
    ripple(): OppRipple | null {
      if (!last) return null
      const ageMs = now() - last.t0
      if (ageMs >= rippleMs) { last = null; return null }
      return { index: last.index, x: last.x, y: last.y, ageMs }
    },
  }
}

export function createOppZoom(sched: OppZoomSched, holdMs = OPP_ZOOM_HOLD_MS) {
  let timer: unknown = null
  let holding = false
  let userTouched = false

  const clearHold = () => {
    if (timer != null) { sched.clearTimeout(timer); timer = null }
    holding = false
  }

  return {
    holding: () => holding,
    /** Manual pan, tap, or slot-select: stop the hold and leave the view where the player put it. */
    cancel() {
      userTouched = true
      clearHold()
    },
    /** Visit emptied or pulled: drop the hold and zoom back out if we had zoomed. */
    reset() {
      const was = holding
      userTouched = false
      clearHold()
      if (was) sched.zoomReset()
    },
    onArrival(arrival: OppArrival | null, dramatic: boolean, guards: OppZoomGuards) {
      if (!arrival) return
      const was = holding
      if (was) clearHold()
      const blocked = userTouched || guards.localVisit || guards.crosshair || guards.coverVisible
      if (blocked || !dramatic) {
        if (was) sched.zoomReset()
        return
      }
      sched.zoomToDart(arrival.x, arrival.y)
      holding = true
      timer = sched.setTimeout(() => {
        timer = null
        holding = false
        sched.zoomReset()
      }, holdMs)
    },
  }
}
