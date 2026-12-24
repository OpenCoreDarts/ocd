import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ang, P, boardMmAtClient, clientAtBoardMm, mmDist, svgPoint } from './geometry.ts'
import { bd } from './owned.ts'

/** Affine screen CTM: client = k * svg + (tx, ty). Enough of DOMMatrix for matrixTransform. */
type M = { a: number; d: number; e: number; f: number }
function matrix(m: M) {
  return {
    ...m,
    inverse: () => matrix({ a: 1 / m.a, d: 1 / m.d, e: -m.e / m.a, f: -m.f / m.d }),
  }
}
function stubSvg(k: number, tx: number, ty: number) {
  const ctm = matrix({ a: k, d: k, e: tx, f: ty })
  return {
    getScreenCTM: () => ctm,
    createSVGPoint: () => ({
      x: 0, y: 0,
      matrixTransform(t: M) { return { x: t.a * this.x + t.e, y: t.d * this.y + t.f } },
    }),
  } as unknown as SVGSVGElement
}

function withSvg(fn: () => void) {
  const prev = bd.svg
  bd.svg = stubSvg(2.5, 640, 360)       // board centre at client (640,360), 2.5 px per mm
  try { fn() } finally { bd.svg = prev }
}

test('P/ang: sector 0 (20) is straight up in SVG space (negative y), sector 5 (6) is east', () => {
  const [x0, y0] = P(100, ang(0))
  assert.ok(Math.abs(x0) < 1e-9)
  assert.ok(Math.abs(y0 + 100) < 1e-9)
  const [x5, y5] = P(100, ang(5))
  assert.ok(Math.abs(x5 - 100) < 1e-9)
  assert.ok(Math.abs(y5) < 1e-9)
})

test('board mm -> client -> board mm round-trips (y flips: board up = screen up)', () => {
  withSvg(() => {
    const c = clientAtBoardMm(0, 103)              // T20
    assert.equal(c.x, 640)
    assert.ok(c.y < 360, 'board-up is screen-up')
    assert.deepEqual(boardMmAtClient(c.x, c.y), { x: 0, y: 103 })
    for (const [x, y] of [[12.3, -45.6], [-160.1, 3.4], [7, 0.1]]) {
      const p = clientAtBoardMm(x, y)
      assert.deepEqual(boardMmAtClient(p.x, p.y), { x, y })
    }
  })
})

test('svgPoint agrees with boardMmAtClient for a pointer event and a touch event', () => {
  withSvg(() => {
    const c = clientAtBoardMm(50, -20)
    const [x, y] = svgPoint({ clientX: c.x, clientY: c.y })
    assert.ok(Math.abs(x - 50) < 1e-9 && Math.abs(y + 20) < 1e-9)
    const [tx, ty] = svgPoint({ touches: [{ clientX: c.x, clientY: c.y }] })
    assert.ok(Math.abs(tx - 50) < 1e-9 && Math.abs(ty + 20) < 1e-9)
  })
})

test('mmDist: Euclidean, Infinity when either side is missing', () => {
  assert.equal(mmDist({ x: 0, y: 0 }, { x: 3, y: 4 }), 5)
  assert.equal(mmDist(null, { x: 1, y: 1 }), Infinity)
})
