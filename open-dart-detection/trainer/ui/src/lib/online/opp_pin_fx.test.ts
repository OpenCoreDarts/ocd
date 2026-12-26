import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  createOppArrivals, createOppZoom, isDramaticOpponentDart, minWireDistMm, oppSeatColor,
  OPP_ZOOM_HOLD_MS, OPP_RIPPLE_MS, WIRE_NEAR_MM,
} from './opp_pin_fx.ts'

const G = {
  inner_bull_mm: 6.35, outer_bull_mm: 15.9,
  triple_inner_mm: 99, triple_outer_mm: 107,
  double_inner_mm: 162, double_outer_mm: 170,
}

/** Board-mm point at radius r, `deg` degrees clockwise from 12 o'clock (board y points UP). */
function at(r: number, deg: number): { x: number, y: number } {
  const a = (90 - deg) * Math.PI / 180
  return { x: r * Math.cos(a), y: r * Math.sin(a) }
}

const dart = (over: Record<string, unknown> = {}) => ({
  ring: 'single', confirmed_mm: { x: 0, y: 130 }, ...over,
})

test('a newly arrived opponent dart with coords is reported once', () => {
  const a = createOppArrivals()
  const first = a.note('m:1:1', [dart()])
  assert.deepEqual(first, { index: 0, x: 0, y: 130 })
  assert.equal(a.note('m:1:1', [dart()]), null, 'same count and coords: a poll re-render')
})

test('a poll with the same opponent darts does not re-fire the landing', () => {
  const a = createOppArrivals()
  a.note('m:1:1', [dart(), dart({ confirmed_mm: { x: 4, y: 128 } })])
  assert.equal(a.note('m:1:1', [dart(), dart({ confirmed_mm: { x: 4, y: 128 } })]), null)
})

test('the second opponent dart is the one that just arrived', () => {
  const a = createOppArrivals()
  a.note('m:1:1', [dart()])
  const next = a.note('m:1:1', [dart(), dart({ confirmed_mm: { x: 2, y: 50 }, ring: 'triple' })])
  assert.deepEqual(next, { index: 1, x: 2, y: 50 })
})

test('a dart without numeric coords is not an arrival until the coords land', () => {
  const a = createOppArrivals()
  assert.equal(a.note('m:1:1', [{ ring: 'triple', confirmed_mm: null }]), null)
  assert.deepEqual(
    a.note('m:1:1', [{ ring: 'triple', x: 0, y: 103 }]),
    { index: 0, x: 0, y: 103 },
  )
})

test('an empty visit, a seat change, or a leg change resets arrival tracking', () => {
  const a = createOppArrivals()
  a.note('m:1:1', [dart()])
  assert.equal(a.note('m:1:1', []), null)
  assert.deepEqual(a.note('m:1:1', [dart()]), { index: 0, x: 0, y: 130 }, 'empty visit forgot the dart')
  a.note('m:1:1', [dart()])
  assert.deepEqual(a.note('m:2:1', [dart()]), { index: 0, x: 0, y: 130 }, 'new seat is a new visit')
  a.note('m:2:1', [dart()])
  assert.deepEqual(a.note('m:2:2', [dart()]), { index: 0, x: 0, y: 130 }, 'new leg is a new visit')
})

test('the landing ripple stays for its window so a poll re-render can keep painting it', () => {
  let now = 1000
  const a = createOppArrivals({ now: () => now })
  a.note('m:1:1', [dart()])
  assert.deepEqual(a.ripple(), { index: 0, x: 0, y: 130, ageMs: 0 })
  now += 200
  a.note('m:1:1', [dart()])
  const mid = a.ripple()
  assert.ok(mid && mid.ageMs === 200)
  now += OPP_RIPPLE_MS
  assert.equal(a.ripple(), null)
})

test('a double, a treble, or a bull is a dramatic opponent dart', () => {
  assert.equal(isDramaticOpponentDart({ ring: 'double', confirmed_mm: at(166, 0) }, G), true)
  assert.equal(isDramaticOpponentDart({ ring: 'triple', confirmed_mm: at(103, 0) }, G), true)
  assert.equal(isDramaticOpponentDart({ ring: 'bull', confirmed_mm: { x: 0, y: 0 } }, G), true)
})

test('a single in the fat of the bed is not dramatic', () => {
  assert.equal(isDramaticOpponentDart({ ring: 'single', confirmed_mm: at(130, 0) }, G), false)
})

test('a dart within 3 mm of a scoring wire is dramatic', () => {
  assert.equal(WIRE_NEAR_MM, 3)
  // 1.5 mm inside the treble inner wire, still scored as a single if the ring says so
  assert.equal(isDramaticOpponentDart({ ring: 'single', confirmed_mm: at(97.5, 0) }, G), true)
  // exactly 3.0 mm from the double inner wire
  assert.equal(isDramaticOpponentDart({ ring: 'single', confirmed_mm: at(159, 0) }, G), true)
  // 3.1 mm inside: not near
  assert.equal(isDramaticOpponentDart({ ring: 'single', confirmed_mm: at(158.9, 0) }, G), false)
})

test('a dart within 3 mm of a sector wire is dramatic outside the bull', () => {
  // Sector wires sit at 81° − 18°·i. 20|1 is at 81°. A point 2 mm off that wire at r=130.
  const ang = 81 * Math.PI / 180
  const r = 130
  const off = 2
  const x = r * Math.cos(ang) + off * Math.sin(ang)
  const y = r * Math.sin(ang) - off * Math.cos(ang)
  assert.equal(isDramaticOpponentDart({ ring: 'single', confirmed_mm: { x, y } }, G), true)
})

test('inside the outer bull a sector wire does not make a dart dramatic', () => {
  // On a sector-wire angle, but r is inside the 25-ring: only ring wires count.
  const p = at(10, 9)   // 9° from 12 o'clock is the 20|1 wire; r=10 is in the outer bull
  assert.equal(isDramaticOpponentDart({ ring: 'outer_bull', confirmed_mm: p }, G), false)
})

test('opponent pins use the throwing seat colour, else the board dart colour', () => {
  assert.equal(oppSeatColor(['#aa1122', '#334455'], 1, 'board-dart'), '#334455')
  assert.equal(oppSeatColor(['#aa1122', 'red'], 1, 'board-dart'), 'board-dart')
  assert.equal(oppSeatColor(null, 1, 'board-dart'), 'board-dart')
  assert.equal(oppSeatColor(['#aa1122'], 1, 'board-dart'), 'board-dart')
})

function fakeSched() {
  let now = 0
  const timers: { id: number, at: number, fn: () => void }[] = []
  let next = 1
  const calls: string[] = []
  const sched = {
    zoomToDart(x: number, y: number) { calls.push(`in:${x},${y}`) },
    zoomReset() { calls.push('out') },
    setTimeout(fn: () => void, ms: number) {
      const id = next++
      timers.push({ id, at: now + ms, fn })
      return id
    },
    clearTimeout(id: unknown) {
      const i = timers.findIndex((t) => t.id === id)
      if (i >= 0) timers.splice(i, 1)
    },
  }
  const advance = (ms: number) => {
    now += ms
    for (const t of [...timers].sort((a, b) => a.at - b.at)) {
      if (t.at <= now) {
        const i = timers.indexOf(t)
        if (i >= 0) timers.splice(i, 1)
        t.fn()
      }
    }
  }
  return { sched, calls, advance, pending: () => timers.length }
}

const open = { localVisit: false, crosshair: false, coverVisible: false }

test('a dramatic opponent dart zooms the board for 1.2 s unless a cover, crosshair, or tap wins', () => {
  assert.equal(OPP_ZOOM_HOLD_MS, 1200)
  const { sched, calls, advance } = fakeSched()
  const z = createOppZoom(sched)
  z.onArrival({ index: 0, x: 0, y: 166 }, true, open)
  assert.deepEqual(calls, ['in:0,166'])
  assert.equal(z.holding(), true)
  advance(1199)
  assert.deepEqual(calls, ['in:0,166'])
  advance(1)
  assert.deepEqual(calls, ['in:0,166', 'out'])
  assert.equal(z.holding(), false)
})

test('a poll with no new arrival does not zoom again', () => {
  const { sched, calls } = fakeSched()
  const z = createOppZoom(sched)
  z.onArrival({ index: 0, x: 0, y: 166 }, true, open)
  z.onArrival(null, true, open)
  assert.deepEqual(calls, ['in:0,166'])
})

test('auto-zoom stays off on a local visit, under a cover, during a crosshair, or after a tap', () => {
  for (const guards of [
    { ...open, localVisit: true },
    { ...open, coverVisible: true },
    { ...open, crosshair: true },
  ]) {
    const { sched, calls } = fakeSched()
    const z = createOppZoom(sched)
    z.onArrival({ index: 0, x: 0, y: 166 }, true, guards)
    assert.deepEqual(calls, [], JSON.stringify(guards))
  }
  const { sched, calls } = fakeSched()
  const z = createOppZoom(sched)
  z.cancel()
  z.onArrival({ index: 0, x: 0, y: 166 }, true, open)
  assert.deepEqual(calls, [], 'a tap during this visit wins for the rest of the visit')
})

test('a newer dart, a visit clear, or cancel drops the pending zoom-out', () => {
  const a = fakeSched()
  const z = createOppZoom(a.sched)
  z.onArrival({ index: 0, x: 0, y: 166 }, true, open)
  z.onArrival({ index: 1, x: 1, y: 103 }, true, open)
  assert.deepEqual(a.calls, ['in:0,166', 'in:1,103'])
  a.advance(1200)
  assert.deepEqual(a.calls, ['in:0,166', 'in:1,103', 'out'], 'only the newer dart\'s hold fires')

  const b = fakeSched()
  const z2 = createOppZoom(b.sched)
  z2.onArrival({ index: 0, x: 0, y: 166 }, true, open)
  z2.reset()
  b.advance(1200)
  assert.equal(b.calls.includes('out'), true, 'visit clear zooms back out')
  assert.equal(z2.holding(), false)

  const c = fakeSched()
  const z3 = createOppZoom(c.sched)
  z3.onArrival({ index: 0, x: 0, y: 166 }, true, open)
  z3.cancel()
  c.advance(1200)
  assert.deepEqual(c.calls, ['in:0,166'], 'cancel leaves the view where the player put it')
})

test('a routine opponent dart does not auto-zoom', () => {
  const { sched, calls } = fakeSched()
  const z = createOppZoom(sched)
  z.onArrival({ index: 0, x: 0, y: 130 }, false, open)
  assert.deepEqual(calls, [])
})

test('the opponent landing ripple is a CSS pulse, off when motion is reduced', () => {
  const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '../../../styles/custom.css'), 'utf8')
  assert.match(css, /\.opp-pin-ripple/)
  assert.match(css, /@keyframes opp-pin-ripple/)
  assert.match(css, /prefers-reduced-motion:\s*reduce[\s\S]*\.opp-pin-ripple[\s\S]*animation:\s*none/)
  assert.match(css, /\.opp-pin-ripple[\s\S]*pointer-events:\s*none/)
})

test('a miss beside the board in line with a sector wire is not near a wire', () => {
  const miss = at(200, 9)                                  // the wires end at the outer double ring
  assert.ok(Math.abs(minWireDistMm(miss.x, miss.y, G) - 30) < 1e-6)
  assert.equal(isDramaticOpponentDart({ ring: 'miss', confirmed_mm: miss }, G), false)
})

test('the ripple grows: a radius in CSS needs its unit', () => {
  const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '../../../styles/custom.css'), 'utf8')
  const radii = [...css.matchAll(/[{;\s]r:\s*([^;}]+)/g)].map((m) => m[1]!.trim())
  assert.ok(radii.length >= 2)
  assert.deepEqual(radii.filter((r) => !/^[\d.]+px$/.test(r)), [])
})
