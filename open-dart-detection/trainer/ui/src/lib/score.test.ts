import { test } from 'node:test'
import assert from 'node:assert/strict'
import { fmtScore, isLabelOnly, localScore, segmentPoints, SECTOR_ORDER } from './score.ts'
import { st } from './state.ts'

// Standard board radii — the shape GET /board-geometry returns.
const G = {
  inner_bull_mm: 6.35, outer_bull_mm: 15.9,
  triple_inner_mm: 99, triple_outer_mm: 107,
  double_inner_mm: 162, double_outer_mm: 170,
  sector_order: [...SECTOR_ORDER],
}

/** Board-mm point at radius r, `deg` degrees clockwise from 12 o'clock (board y points UP). */
function at(r: number, deg: number): [number, number] {
  const a = (90 - deg) * Math.PI / 180
  return [r * Math.cos(a), r * Math.sin(a)]
}

function withG<T>(fn: () => T): T {
  const prev = st.G
  st.G = G
  try { return fn() } finally { st.G = prev }
}

test('localScore: no geometry loaded yet → null, not a TypeError', () => {
  const prev = st.G
  st.G = null
  try { assert.equal(localScore(0, 100), null) } finally { st.G = prev }
})

test('localScore: 20 is at 12 o\'clock and its wedge ends 9 degrees either side', () => {
  withG(() => {
    assert.equal(localScore(...at(130, 0)), 'S20')
    assert.equal(localScore(...at(130, 8.9)), 'S20')
    assert.equal(localScore(...at(130, 9.1)), 'S1')       // clockwise neighbour
    assert.equal(localScore(...at(130, -8.9)), 'S20')
    assert.equal(localScore(...at(130, -9.1)), 'S5')      // anticlockwise neighbour
  })
})

test('localScore: every sector centre reads its SECTOR_ORDER number', () => {
  withG(() => {
    SECTOR_ORDER.forEach((n, i) => assert.equal(localScore(...at(130, 18 * i)), 'S' + n, `sector index ${i}`))
  })
})

test('localScore: bull / 25 / single / triple / double / miss radii, boundaries inclusive', () => {
  withG(() => {
    assert.equal(localScore(0, 0), 'BULL')
    assert.equal(localScore(0, 6.35), 'BULL')
    assert.equal(localScore(0, 6.4), '25')
    assert.equal(localScore(0, 15.9), '25')
    assert.equal(localScore(0, 16), 'S20')
    assert.equal(localScore(0, 99), 'S20')
    assert.equal(localScore(0, 103), 'T20')
    assert.equal(localScore(0, 107), 'T20')
    assert.equal(localScore(0, 108), 'S20')
    assert.equal(localScore(0, 165), 'D20')
    assert.equal(localScore(0, 170), 'D20')
    assert.equal(localScore(0, 171), 'MISS')
    assert.equal(localScore(0, -103), 'T3')               // 6 o'clock
  })
})

test('fmtScore: display forms — MISS keeps its sector, bounce is BO, bulls are numbers', () => {
  assert.equal(fmtScore({ score: 'MISS', sector: 11 }), 'M11')
  assert.equal(fmtScore({ score: 'MISS', sector: null }), 'M')
  assert.equal(fmtScore({ score: 'S20', sector: 20, bounce: true }), 'BO')
  assert.equal(fmtScore({ score: 'BULL', sector: null }), '50')
  assert.equal(fmtScore({ score: 'T20', sector: 20 }), 'T20')
  assert.equal(fmtScore('MISS'), 'M')
  assert.equal(fmtScore('BOUNCE'), 'BO')
  assert.equal(fmtScore('BULL'), '50')
  assert.equal(fmtScore('bull 25'), '25')
  assert.equal(fmtScore('D16'), 'D16')
  assert.equal(fmtScore(null), '')
})

test('segmentPoints: S/D/T multipliers, bulls, misses', () => {
  assert.equal(segmentPoints('S20'), 20)
  assert.equal(segmentPoints('D20'), 40)
  assert.equal(segmentPoints('T20'), 60)
  assert.equal(segmentPoints('T19'), 57)
  assert.equal(segmentPoints('BULL'), 50)
  assert.equal(segmentPoints('25'), 25)
  assert.equal(segmentPoints('MISS'), 0)
  assert.equal(segmentPoints(''), 0)
  assert.equal(segmentPoints(null), 0)
})

test('isLabelOnly: beyond the model extent a tap is a label only', () => {
  const GE = { ...G, label_only_beyond_mm: 178 }
  assert.equal(isLabelOnly(0, -185, GE), true)
  assert.equal(isLabelOnly(178, 0, GE), false)            // exactly the extent: still a position
  assert.equal(isLabelOnly(0, -185, G), false)             // an old server says nothing: never nag
  assert.equal(isLabelOnly(0, -185, null), false)
})
