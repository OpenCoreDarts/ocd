import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  currentYourWay, currentYourWaySlots, noteYourWay, resetYourWayForTest, setYourWayCovered,
  yourWayLine, yourWaySlots,
} from './your_way.ts'

const way = (over: Record<string, unknown> = {}) =>
  ({ seat: 1, route: ['T20', 'T19', 'D12'], kind: 'checkout', ...over })

test('the route is the three suggestion slots, never a line on their card', () => {
  assert.deepEqual(yourWaySlots(way(), false), { route: ['T20', 'T19', 'D12'], kind: 'checkout' })
  assert.deepEqual(yourWaySlots(way({ route: ['T19'], kind: 'setup' }), false),
    { route: ['T19'], kind: 'setup' })
  assert.equal(yourWaySlots(way(), true), null, 'not in the bull-off')
  assert.equal(yourWaySlots(null, false), null)
  assert.equal(yourWaySlots(way({ route: [] }), false), null)
  assert.equal(yourWaySlots(way({ seat: null }), false), null)
  assert.equal(yourWayLine(way(), { inBull: false, covered: false }), null)
  assert.equal(yourWayLine(way(), { inBull: false, covered: true }), null)
})

test('their camera does not hide the slots', () => {
  resetYourWayForTest()
  noteYourWay(way(), false)
  assert.deepEqual(currentYourWaySlots(), { route: ['T20', 'T19', 'D12'], kind: 'checkout' })
  assert.equal(currentYourWay(), null)
  setYourWayCovered(true)
  assert.deepEqual(currentYourWaySlots(), { route: ['T20', 'T19', 'D12'], kind: 'checkout' })
  noteYourWay(way(), true)
  assert.equal(currentYourWaySlots(), null, 'the bull-off sends nothing to the slots')
  noteYourWay(null, false)
  assert.equal(currentYourWaySlots(), null)
  resetYourWayForTest()
})
