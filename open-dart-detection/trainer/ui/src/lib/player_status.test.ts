import { test } from 'node:test'
import assert from 'node:assert/strict'
import { signedIn, idMark, slotIdLabel, guestLeft, rescanLine, rescanWhere } from './player_status.ts'

const at = (h: number, m: number) => new Date(2026, 10, 21, h, m).getTime() / 1000
// a pass that ends 5 h 12 m (and a few seconds) from now
const inFiveTwelve = () => Date.now() / 1000 + 5 * 3600 + 12 * 60 + 20

test('a live guest counts as signed in on this board; an ended one does not', () => {
  assert.equal(signedIn({ claimed: true }), true)
  assert.equal(signedIn({ claimed: false, guest: true, locked: false, exp: at(23, 30) }), true)
  assert.equal(signedIn({ claimed: false, guest: true, locked: true, exp: at(23, 30) }), false)
  assert.equal(signedIn({ claimed: false }), false)
  assert.equal(signedIn(undefined), false)
})

test('a guest is never shown as a local player', () => {
  assert.equal(idMark({ claimed: true }), '🔑✓')
  assert.equal(idMark({ claimed: false, guest: true, locked: false, exp: inFiveTwelve() }), '🔑 5h 12m')
  assert.equal(idMark({ claimed: false, guest: true, locked: true, exp: at(23, 30) }), '🔒')
  assert.equal(idMark({ claimed: false }), '')
})

test('the setup slot says how long the guest has left', () => {
  assert.equal(slotIdLabel({ claimed: true }), 'ID ✓')
  assert.equal(slotIdLabel({ claimed: false, guest: true, locked: false, exp: inFiveTwelve() }), '🔑 5h 12m')
  assert.equal(slotIdLabel({ claimed: false }), 'Add ID')
})

test('time left is as short as it gets, rounded down, and says when it is over', () => {
  const now = at(20, 0)
  assert.equal(guestLeft(now + 8 * 3600, now), '8h 0m')
  assert.equal(guestLeft(now + 5 * 3600 + 12 * 60 + 59, now), '5h 12m')
  assert.equal(guestLeft(now + 38 * 60 + 59, now), '38m')
  assert.equal(guestLeft(now + 59, now), '<1m')
  assert.equal(guestLeft(now, now), 'ended')
  assert.equal(guestLeft(now - 60, now), 'ended')
  assert.equal(guestLeft(null, now), '')
})

test('someone who lives here is shown as a resident, never as a guest', () => {
  const member = { claimed: false, household: true, locked: false }
  assert.equal(signedIn(member), true)
  assert.equal(idMark(member), '🔑✓')
  assert.equal(slotIdLabel(member), 'ID ✓')
  assert.equal(signedIn({ ...member, locked: true }), false)
})

test('passes from another board id: how many need to scan once, and nothing when none', () => {
  assert.equal(rescanLine(2), '2 people need to scan once: this board has a new ID.')
  assert.equal(rescanLine(5), '5 people need to scan once: this board has a new ID.')
  assert.equal(rescanLine(1), '1 person needs to scan once: this board has a new ID.')
  assert.equal(rescanLine(0), '')
  assert.equal(rescanLine(undefined), '')
})

test('the line says where someone who moved out is removed, only when someone lives here', () => {
  assert.equal(rescanWhere(2, true), 'Moved out? Someone who lives here removes them: tap ID ✓ beside your name.')
  assert.equal(rescanWhere(1, true), 'Moved out? Someone who lives here removes them: tap ID ✓ beside your name.')
  assert.equal(rescanWhere(2, false), '')        // nobody here has that ID ✓ to tap
  assert.equal(rescanWhere(0, true), '')
  assert.equal(rescanWhere(undefined, true), '')
})
