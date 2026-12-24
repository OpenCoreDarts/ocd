import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  createOppCam, highFinishThreshold, isHighFinish,
  HIGH_FINISH_MIN, HIGH_FINISH_AVG_MULT, HIGH_FINISH_HOLD_MS, HIGH_FINISH_CAM_MS,
} from './opp_cam.ts'

// Two seats, this board is seat 0. `waiting_on` is the bridge's own word for whose turn it is.
const env = (over: Record<string, unknown> = {}) => ({
  bound: true, slot: 0, match_id: 'm1', opponent_board: { name: 'Sam' },
  waiting_on: 'opponent_throwing', bull: null, last_seq: 10,
  open_visit: { seat: null, darts: [] }, ...over,
})
const dart = { score: 'T20' }

test('wanted only while it is their turn and their visit has no dart yet', () => {
  const g = createOppCam()
  assert.equal(g.wanted(), false)                                   // nothing seen yet
  g.onOnline(env())
  assert.equal(g.wanted(), true)
  g.onOnline(env({ last_seq: 11, open_visit: { seat: 1, darts: [dart] } }))
  assert.equal(g.wanted(), false)                                   // their first dart is in
  g.onOnline(env({ last_seq: 12, waiting_on: null, open_visit: { seat: null, darts: [] } }))
  assert.equal(g.wanted(), false)                                   // my turn
  for (const over of [{ waiting_on: 'opponent_not_pulled' }, { waiting_on: 'opponent_joining' },
    { waiting_on: 'syncing' }, { bull: { round: 0 } }, { bound: false }, { slot: null }]) {
    const h = createOppCam()
    h.onOnline(env(over))
    assert.equal(h.wanted(), false, JSON.stringify(over))
  }
})

test('two seats: the opponent is the other seat, from either seat', () => {
  const g = createOppCam()
  g.onOnline(env())
  assert.equal(g.seat(), 1)
  assert.equal(g.armSeat(), 1)
  const h = createOppCam()
  h.onOnline(env({ slot: 1 }))                                     // I am seat 1: theirs is seat 0
  assert.equal(h.seat(), 0)
  assert.equal(h.armSeat(), 0)
  h.onOnline(env({ slot: 1, last_seq: 11, waiting_on: null }))
  assert.equal(h.seat(), null, 'my visit: no picture')
  assert.equal(h.armSeat(), 0)
})

// Three seats ("yes, build it for 3+ players"): I am seat 0. `turn` is the
// board's own replica — `display_current` the seat at the oche until its pull, `current` the next.
const three = (over: Record<string, unknown> = {}) => env({
  opponent_board: undefined,
  other_boards: [{ seat: 1, name: 'Bea' }, { seat: 2, name: 'Cid' }], ...over,
})
const at = (holder: number, next = holder) => ({ display_current: holder, current: next })

test('three seats: seat B throws, B\'s camera; seat C throws, C\'s camera', () => {
  const g = createOppCam()
  g.onOnline(three(), at(1))
  assert.equal(g.wanted(), true)
  assert.equal(g.seat(), 1)
  g.onOnline(three({ last_seq: 11, open_visit: { seat: 1, darts: [dart] } }), at(1))
  assert.equal(g.wanted(), false, 'B\'s first scoring dart')
  g.onOnline(three({ last_seq: 12 }), at(2))
  assert.equal(g.wanted(), true)
  assert.equal(g.seat(), 2)
})

test('three seats: my own visit shows nothing', () => {
  const g = createOppCam()
  g.onOnline(three({ waiting_on: null, is_my_turn: true }), at(0))
  assert.equal(g.wanted(), false)
  assert.equal(g.seat(), null)
})

test('three seats: no seat at the oche known (an older board), nothing', () => {
  for (const turn of [undefined, null, {}, at(0)]) {
    const g = createOppCam()
    g.onOnline(three(), turn as any)
    assert.equal(g.wanted(), false, JSON.stringify(turn))
    assert.equal(g.seat(), null, JSON.stringify(turn))
  }
})

test('three seats: a bounce-out brings the thrower\'s camera back; a visible miss keeps the board; a tap holds for that visit only', () => {
  const g = createOppCam()
  g.onOnline(three({ open_visit: { seat: 2, darts: [{ score: 'BO' }] } }), at(2))
  assert.equal(g.wanted(1), true)
  assert.equal(g.seat(), 2)
  g.onOnline(three({ last_seq: 11, open_visit: { seat: 2, darts: [{ score: 'BO' }, dart] } }), at(2))
  assert.equal(g.wanted(), false)
  const m = createOppCam()
  m.onOnline(three({ open_visit: { seat: 2, darts: [{ score: 'MISS' }] } }), at(2))
  assert.equal(m.wanted(1), false, 'a visible miss dart keeps the board close-up')
  const t = createOppCam()
  t.onOnline(three(), at(1))
  t.dismiss()
  assert.equal(t.wanted(), false)
  t.onOnline(three({ last_seq: 11 }), at(2))                      // straight on to C, no envelope between
  assert.equal(t.wanted(), true, 'a tap on B\'s camera does not hide C\'s')
})

test('three seats: one stream kept warm — the thrower through their visit, else the next opponent', () => {
  const g = createOppCam()
  g.onOnline(three({ waiting_on: null, is_my_turn: true }), at(0))
  assert.equal(g.armSeat(), 1, 'my visit: the seat after me')
  g.onOnline(three({ last_seq: 11 }), at(1))
  assert.equal(g.armSeat(), 1)
  g.onOnline(three({ last_seq: 12, open_visit: { seat: 1, darts: [dart, dart, dart] } }), at(1))
  assert.equal(g.armSeat(), 1, 'their visit stands: kept for a miss')
  g.onOnline(three({ last_seq: 13, waiting_on: 'opponent_not_pulled',
    open_visit: { seat: 1, darts: [dart, dart, dart] } }), at(1, 2))
  assert.equal(g.armSeat(), 2, 'their darts are in: the next thrower')
  g.onOnline(three({ last_seq: 14, waiting_on: 'opponent_not_pulled',
    open_visit: { seat: 2, darts: [dart, dart, dart] } }), at(2, 0))
  assert.equal(g.armSeat(), 1, 'I throw next: the one after me')
  const b = createOppCam()
  b.onOnline(three({ bull: { round: 0 } }), at(1))
  assert.equal(b.armed(), false, 'the bull-off: nothing')
})

test('armed through my own visit, so their camera is already playing when theirs starts', () => {
  const g = createOppCam()
  g.onOnline(env({ waiting_on: null, is_my_turn: true }))
  assert.equal(g.armed(), true)
  assert.equal(g.wanted(), false)
  g.onOnline(env({ last_seq: 11 }))
  assert.equal(g.armed(), true)
  assert.equal(g.wanted(), true)
  g.onOnline(env({ last_seq: 12, open_visit: { seat: 1, darts: [dart] } }))
  assert.equal(g.armed(), true, 'a scoring dart takes the picture, not the subscription')
  assert.equal(g.wanted(), false)
  for (const over of [{ bull: { round: 0 } }, { bound: false }, { slot: null }]) {
    const h = createOppCam()
    h.onOnline(env(over))
    assert.equal(h.armed(), false, JSON.stringify(over))
  }
})

test('a bounce-out brings their camera back even over a close-up; a visible miss or scoring dart keeps the board', () => {
  for (const bounced of [{ score: 'BO' }, { score: 'S5', bounce: true }, { score: 'MISS', bounce: 1 }]) {
    const g = createOppCam()
    g.onOnline(env({ last_seq: 11, open_visit: { seat: 1, darts: [bounced] } }))
    assert.equal(g.wanted(1), true, JSON.stringify(bounced))
  }
  for (const stuck of [{ score: 'MISS' }, { score: '0' }, { score: 0 }, { score: 'T20' }]) {
    const g = createOppCam()
    g.onOnline(env({ last_seq: 11, open_visit: { seat: 1, darts: [stuck] } }))
    assert.equal(g.wanted(1), false, 'dart on the board keeps close-up: ' + JSON.stringify(stuck))
  }
  const g = createOppCam()
  g.onOnline(env({ last_seq: 12, open_visit: { seat: 1, darts: [{ score: 'BO' }, { score: 'T20' }] } }))
  assert.equal(g.wanted(), false, 'the dart after the bounce-out is the picture again')
  const held = createOppCam()
  held.onOnline(env())
  held.dismiss()
  held.onOnline(env({ last_seq: 11, open_visit: { seat: 1, darts: [{ score: 'BO' }] } }))
  assert.equal(held.wanted(), false, 'a tap still holds until their next visit')
})

test('their first close-up beats the journal: a picture of this visit takes the camera away', () => {
  const g = createOppCam()
  g.onOnline(env())
  assert.equal(g.wanted(0), true)
  assert.equal(g.wanted(1), false)
})

test('a tap shows the board until their next visit', () => {
  const g = createOppCam()
  g.onOnline(env())
  g.dismiss()
  assert.equal(g.wanted(), false)
  g.onOnline(env({ last_seq: 11 }))                                // still before their first dart
  assert.equal(g.wanted(), false)
  g.onOnline(env({ last_seq: 12, open_visit: { seat: 1, darts: [dart] } }))
  g.onOnline(env({ last_seq: 13, open_visit: { seat: null, darts: [] } }))   // their dart 1 voided
  assert.equal(g.wanted(), false, 'a voided first dart is the same visit: still dismissed')
  g.onOnline(env({ last_seq: 14, waiting_on: null }))                // my visit
  g.onOnline(env({ last_seq: 20 }))                                  // their next visit
  assert.equal(g.wanted(), true)
})

test('a voided first dart brings the camera back when nobody tapped it away', () => {
  const g = createOppCam()
  g.onOnline(env())
  g.onOnline(env({ last_seq: 11, open_visit: { seat: 1, darts: [dart] } }))
  g.onOnline(env({ last_seq: 12 }))
  assert.equal(g.wanted(), true)
})

test('lean ticks and stale envelopes change nothing', () => {
  const g = createOppCam()
  g.onOnline(env({ last_seq: 11, open_visit: { seat: 1, darts: [dart] } }))
  g.onOnline(undefined)
  g.onOnline(env({ last_seq: 12, open_visit: undefined }))          // lean envelope
  g.onOnline(env({ last_seq: 9 }))                                  // older than what we know
  assert.equal(g.wanted(), false)
})

test('leaving the match forgets it all', () => {
  const g = createOppCam()
  g.onOnline(env({ last_seq: 50 }))
  g.dismiss()
  g.onOnline(null)
  assert.equal(g.wanted(), false)
  g.onOnline(env({ match_id: 'm2', last_seq: 1 }))                  // a new match starts low again
  assert.equal(g.wanted(), true)
})

test('high finish threshold is 80 or 1.4 times the average, whichever is higher', () => {
  assert.equal(HIGH_FINISH_MIN, 80)
  assert.equal(HIGH_FINISH_AVG_MULT, 1.4)
  assert.equal(HIGH_FINISH_HOLD_MS, 1000)
  assert.equal(HIGH_FINISH_CAM_MS, 6000)
  assert.equal(highFinishThreshold(null), 80)
  assert.equal(highFinishThreshold(0), 80)
  assert.equal(highFinishThreshold(50), 80)
  assert.equal(highFinishThreshold(70), 98)
  assert.equal(isHighFinish(80, 50), true)
  assert.equal(isHighFinish(80, 70), false)
  assert.equal(isHighFinish(100, 70), true)
  assert.equal(isHighFinish(null, 50), false)
})
