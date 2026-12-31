import assert from 'node:assert/strict'
import { test } from 'node:test'
import { followAsked, liveMatch, nextUp } from './follow.ts'
import type { PollResponse } from './types.ts'

const TID = '0123456789abcdef'
const view = (state: Record<string, unknown>, more: Record<string, unknown> = {}): PollResponse =>
  ({ state, is_over: false, tournament: { tid: TID, slot_id: 's1' }, ...more }) as unknown as PollResponse
const TWO = { players: ['Ann', 'Bob'], remaining: [301, 140], legs: [1, 0], current: 1, legs_to_win: 2 }

test('a link names a tournament by its id, or none', () => {
  assert.equal(followAsked('?viewer=1&follow=' + TID), TID)
  for (const no of ['?viewer=1', '?viewer=1&follow=', '?viewer=1&follow=../poll', '?viewer=1&follow=ABC']) {
    assert.equal(followAsked(no), null, no)
  }
})

test('the match on the board: scores with the darts still in it, legs, and whose turn it is', () => {
  const m = liveMatch(view(TWO, { preview_state: { remaining: [301, 80] }, held: [{ score: 'T20' }] }), TID)!
  assert.deepEqual(m.sides, [
    { name: 'Ann', left: 301, legs: 1, turn: false, won: false },
    { name: 'Bob', left: 80, legs: 0, turn: true, won: false }])
  assert.deepEqual([m.slot, m.darts, m.legs, m.thrower], ['s1', ['T20'], true, ''])
  assert.equal(liveMatch(view({ ...TWO, legs_to_win: 1 }), TID)!.legs, false)
})

test('doubles: two sides by both names, and who throws', () => {
  const m = liveMatch(view({ teams: [['Ann', 'Bob'], ['Cat', 'Dan']], players: ['Ann', 'Cat', 'Bob', 'Dan'],
    remaining: [501, 441], legs: [0, 0], current: 3, current_team: 1, current_player: 'Dan', legs_to_win: 2 }), TID)!
  assert.deepEqual(m.sides.map((s) => [s.name, s.left, s.turn]), [['Ann + Bob', 501, false], ['Cat + Dan', 441, true]])
  assert.equal(m.thrower, 'Dan')
})

test('a finished match has its winner, and nobody throws', () => {
  const m = liveMatch(view({ ...TWO, winner: 'Bob' }, { is_over: true }), TID)!
  assert.deepEqual(m.sides.map((s) => [s.won, s.turn]), [[false, false], [true, false]])
})

test('another game, or another tournament, is none of this page', () => {
  assert.equal(liveMatch(view(TWO, { tournament: null }), TID), null)
  assert.equal(liveMatch(view(TWO, { tournament: { tid: 'feedfeed', slot_id: 's1' } }), TID), null)
  assert.equal(liveMatch(null, TID), null)
})

test('next up is never the match on the board, nor somebody who plays in it', () => {
  const slot = (slot_id: string, a: string, b: string) => ({ slot_id, a, b, legs_to_win: 1 })
  const slots = [slot('1', 'a', 'b'), slot('2', 'a', 'c'), slot('3', 'c', 'd')]
  assert.equal(nextUp({ format: 'open_pool', playable_slots: slots })!.slot_id, '1')
  const live = { slot_id: '1', entrants: ['a', 'b'] }
  assert.equal(nextUp({ format: 'open_pool', playable_slots: slots, live_match: live })!.slot_id, '3')
  assert.equal(nextUp({ format: 'open_pool', playable_slots: slots.slice(0, 2), live_match: live }), null)
})
