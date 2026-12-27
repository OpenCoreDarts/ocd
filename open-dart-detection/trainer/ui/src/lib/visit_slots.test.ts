import { test } from 'node:test'
import assert from 'node:assert/strict'
import { countedLead, savedForSlots, unopenedDarts, visitForSlots, visitIsLocal } from './visit_slots.ts'
import { successfulDoubleHit } from './double_hit.ts'

test('local held wins over a hub open visit', () => {
  const slots = visitForSlots({
    held: [{ score: 'S20' }],
    online: { open_visit: { seat: 1, darts: [{ score: 'T20' }] } },
  })
  assert.deepEqual(slots.map((d) => d.score), ['S20'])
  assert.equal(visitIsLocal({ held: [{ score: 'S20' }] }), true)
})

test('computer / opponent standing darts fill the three slots when held is empty', () => {
  const slots = visitForSlots({
    held: [],
    online: {
      open_visit: {
        seat: 1,
        darts: [
          { score: 'T20', ring: 'triple', sector: 20, x: 0, y: 50 },
          { score: 'S5', ring: 'single', sector: 5 },
        ],
      },
    },
  })
  assert.deepEqual(slots.map((d) => d.score), ['T20', 'S5'])
  assert.deepEqual(slots[0].confirmed_mm, { x: 0, y: 50 })
  assert.equal(visitIsLocal({ held: [] }), false)
})

// A correction of their dart shows in the dart slots, the one
// place on the screen that carries each score; the picture's buttons say only which dart.
test('their corrected dart shows in the dart slots', () => {
  const visit = (third: string) => visitForSlots({
    held: [],
    online: { open_visit: { seat: 1, darts: [{ score: 'T1' }, { score: 'S20' }, { score: third }] } },
  })
  assert.deepEqual(visit('S20').map((d) => d.score), ['T1', 'S20', 'S20'])
  assert.deepEqual(visit('S1').map((d) => d.score), ['T1', 'S20', 'S1'])
})

test('empty both ways yields empty slots', () => {
  assert.deepEqual(visitForSlots({ held: [], online: { open_visit: { seat: null, darts: [] } } }), [])
  assert.deepEqual(visitForSlots(null), [])
})

test('a visit picked up part-way: the hub-counted dart leads the slots and the count', async () => {
  const { countedLead, visitDartCount } = await import('./visit_slots.ts')
  const v = {
    held: [{ score: 'S20' }, { score: 'S20' }],
    throw_in_visit: 1,
    online: { bound: true, slot: 1, resumed_darts: 1,
      open_visit: { seat: 1, darts: [{ score: 'S5', x: 1, y: 2 }, { score: 'S20' }, { score: 'S20' }] } },
  }
  const slots = visitForSlots(v)
  assert.deepEqual(slots.map((d) => d.score), ['S5', 'S20', 'S20'])
  assert.equal(countedLead(slots), 1)
  assert.equal(visitDartCount(v), 3, 'visit is full — the board refuses a 4th')
  // after Confirm the committed visit is not a prefix: slots stay empty
  assert.equal(visitDartCount({ held: [], throw_in_visit: 3, online: { bound: true, slot: 1 } }), 0)
  // LAN never has one
  assert.equal(visitDartCount({ held: [{ score: 'S1' }], throw_in_visit: 1 }), 1)
  // resumed, nothing new yet: THROW 2
  assert.equal(visitDartCount({ held: [], throw_in_visit: 1,
    online: { bound: true, slot: 1, resumed_darts: 1, open_visit: { seat: 1, darts: [{ score: 'S5' }] } } }), 1)
})

// A bounce-out is journaled as
// score MISS, sector/x/y null, `bounce: true`,
// and the bridge carries the flag into online.open_visit (0.2.50). The thrower's own slot said
// BO; this board's slot for the same dart said "M", because the slot builder wrote bounce: false.
test('an opponent\'s bounce-out reads BO in the dart slots, as on the thrower\'s board', async () => {
  const { fmtScore } = await import('./score.ts')
  const slots = visitForSlots({
    held: [],
    online: {
      open_visit: {
        seat: 0,
        darts: [
          { score: 'S5', ring: 'single', sector: 5, x: -20, y: 80 },
          { score: 'D19', ring: 'double', sector: 19, x: -60, y: -150 },
          { score: 'MISS', ring: 'miss', sector: null, x: null, y: null, bounce: true },
        ],
      },
    },
  })
  assert.deepEqual(slots.map((d) => fmtScore(d)), ['S5', 'D19', 'BO'])
  assert.equal(slots[2].bounce, true)
  assert.equal(slots[2].confirmed_mm, null, 'a bounce-out has no spot to draw')
  assert.equal(slots[0].bounce, false)
})

test('a counted dart that was a bounce-out leads the slots as BO', async () => {
  const { fmtScore } = await import('./score.ts')
  const { countedPrefix } = await import('./visit_slots.ts')
  const pre = countedPrefix({
    held: [{ score: 'S20' }],
    throw_in_visit: 1,
    online: {
      bound: true, slot: 0, resumed_darts: 1,
      open_visit: { seat: 0, darts: [{ score: 'MISS', ring: 'miss', sector: null, bounce: true }] },
    },
  })
  assert.deepEqual(pre.map((d) => fmtScore(d)), ['BO'])
})

// A slot dart from visitForSlots carries score/ring, enough to tell D16 from S16.
test('a slot dart that hit the double target is a double hit; S16 on D16 is not', () => {
  const slots = visitForSlots({
    held: [
      { score: 'S16', ring: 'single', sector: 16 },
      { score: 'D16', ring: 'double', sector: 16 },
    ],
  })
  const ctx = { mode: 'bobs_27', targetRing: 'double', target: 16 }
  assert.equal(successfulDoubleHit(slots[0], { ...ctx, hit: false }), false)
  assert.equal(successfulDoubleHit(slots[1], { ...ctx, hit: true }), true)
})

test('without a review the saved darts of the visit fill the fields, display-only', () => {
  const slots = savedForSlots({
    saved: [
      { score: 'T20', ring: 'triple', sector: 20, confirmed_mm: { x: 0, y: 103 }, bounce: false },
      { score: 'MISS', ring: 'miss', sector: null, confirmed_mm: null, bounce: true },
    ],
  })
  assert.deepEqual(slots.map((d) => d.score), ['T20', 'MISS'])
  assert.equal(slots[1].bounce, true)
  assert.equal(countedLead(slots), 2, 'none of them can be selected')
  assert.deepEqual(savedForSlots({}), [], 'a board that does not send them')
  assert.deepEqual(savedForSlots(null), [])
})

test('the darts before the opening double include the counted ones in front of them', () => {
  const held = [{ score: 'S20' }, { score: 'D20' }]
  assert.equal(unopenedDarts(held, 1), 1)
  assert.equal(unopenedDarts([{ score: 'S5', counted: true }, ...held], 1), 2)
  // opened before this board's first dart: nothing is left out
  assert.equal(unopenedDarts([{ score: 'D5', counted: true }, ...held], 0), 0)
  assert.equal(unopenedDarts(held, undefined), 0)
})
