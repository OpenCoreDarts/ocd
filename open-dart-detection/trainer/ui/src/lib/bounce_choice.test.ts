import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  bounceTap, choiceOpen, missedOffered, missedRefused, choicePrompt, MISSED_REFUSED_MSG,
} from './bounce_choice.ts'

test('💥 on an empty slot offers the choice where the board takes a missed dart', () => {
  assert.equal(bounceTap({ sel: 2, heldN: 2, missedOk: true }), 'choose')
  assert.equal(bounceTap({ sel: 1, heldN: 0, missedOk: true }), 'choose')
})

test('💥 on a selected dart stays one tap: it turns that dart into a bounce-out', () => {
  assert.equal(bounceTap({ sel: 0, heldN: 2, missedOk: true }), 'bounce-dart')
  assert.equal(bounceTap({ sel: 1, heldN: 2, missedOk: false }), 'bounce-dart')
})

test('💥 with nothing selected still asks for the slot', () => {
  assert.equal(bounceTap({ sel: null, heldN: 1, missedOk: true }), 'pick')
})

test('an older board, the bull-off or a refused route: 💥 on an empty slot adds the bounce-out in one tap', () => {
  assert.equal(bounceTap({ sel: 2, heldN: 2, missedOk: false }), 'add-bounce')
  assert.equal(missedOffered({}, false), false)                       // no key: a board before 0.11.43
  assert.equal(missedOffered({ review_missed: false }, false), false) // the bull-off / no batch review
  assert.equal(missedOffered({ review_missed: true }, true), false)   // the route was refused once
  assert.equal(missedOffered(null, false), false)
  assert.equal(missedOffered({ review_missed: true }, false), true)
})

test('the choice stays open only on the slot it was opened for, while that slot is empty', () => {
  const at = { sel: 2, heldN: 2, missedOk: true }
  assert.equal(choiceOpen(2, at), true)
  assert.equal(choiceOpen(null, at), false)
  assert.equal(choiceOpen(2, { ...at, sel: 1, heldN: 1 }), false)   // another slot picked
  assert.equal(choiceOpen(2, { ...at, sel: null }), false)          // deselected
  assert.equal(choiceOpen(2, { ...at, heldN: 3 }), false)           // a dart landed in the slot
  assert.equal(choiceOpen(2, { ...at, missedOk: false }), false)    // the board stopped offering it
})

test('a board that does not know the route says so, and nothing is recorded in its place', () => {
  assert.equal(missedRefused(404), true)   // a trainer without the route
  assert.equal(missedRefused(403), true)   // a bridge that does not relay it
  assert.equal(missedRefused(405), true)
  assert.equal(missedRefused(409), false)  // a real refusal (visit full, not your turn) keeps its own words
  assert.match(MISSED_REFUSED_MSG, /nothing was added/)
  assert.match(MISSED_REFUSED_MSG, /💥 here now adds a bounce-out/)   // never a key that is gone
})

test('the prompt asks the question in the player’s words', () => {
  assert.equal(choicePrompt(3), 'dart 3: hit the board and fell out, or missed the board?')
})
