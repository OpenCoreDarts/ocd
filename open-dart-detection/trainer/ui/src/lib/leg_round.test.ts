import { test } from 'node:test'
import assert from 'node:assert/strict'
import { legRound, seatRound, doubleInLine } from './leg_round.ts'

test('a round is one visit each: the slower counter names it', () => {
  assert.equal(legRound([0, 0]), 1)
  assert.equal(legRound([3, 0]), 1)          // the starter has thrown, the round is not over
  assert.equal(legRound([3, 3]), 2)
  assert.equal(legRound([5, 3]), 2)          // mid-visit in round 2
  assert.equal(legRound([33, 35]), 12)
})

test('no counters, no round', () => {
  assert.equal(legRound(null), null)
  assert.equal(legRound([]), null)
  assert.equal(legRound([3, null]), null)
})

test('seatRound: each card shows its OWN player\'s round when the board says it', () => {
  // a player's own round updates as soon as they reach it.
  assert.equal(seatRound({ seat_rounds: [6, 5], darts: [15, 15] }, 0), 6)
  assert.equal(seatRound({ seat_rounds: [6, 5], darts: [15, 15] }, 1), 5)
})

test('seatRound: an older board without rounds keeps the shared leg round', () => {
  assert.equal(seatRound({ darts: [15, 12] }, 0), legRound([15, 12]))
  assert.equal(seatRound({ darts: [15, 12] }, 1), legRound([15, 12]))
})

test('seatRound: nothing usable is nothing', () => {
  assert.equal(seatRound(null, 0), null)
  assert.equal(seatRound({ seat_rounds: ['x', 2] as any, darts: null }, 0), null)
  assert.equal(seatRound({ seat_rounds: [0, 2] }, 0), null)
})

// the one-player (and pass-the-board) card shows its round like the two-player
// and online cards; the status bar then no longer repeats it.
import { playerRoundLabel, statusLine } from './leg_round.ts'

test('a player card says its own round, from its darts or the game\'s own round', () => {
  assert.equal(playerRoundLabel({ darts: 27 }), 'Rd 10')
  assert.equal(playerRoundLabel({ darts_thrown: 3 }), 'Rd 2')
  assert.equal(playerRoundLabel({ darts: 0 }), 'Rd 1')
  assert.equal(playerRoundLabel({ round: 4, rounds: 25 }), 'Rd 4/25')
  assert.equal(playerRoundLabel({}), '')
  assert.equal(playerRoundLabel(null), '')
})

test('the status bar drops the round when the cards carry it, and counts no darts', () => {
  // The status cell says a short instruction, never a dart
  // counter — the slot stays empty instead
  assert.equal(statusLine({ darts: 27 }, false), 'Rd 10')
  assert.equal(statusLine({ darts: 27 }, true), '')
  assert.equal(statusLine({ darts: 1 }, true), '')
  assert.equal(statusLine({ round: 3, rounds: 25 }, false), 'Rd 3/25')
  assert.equal(statusLine({ round: 3, rounds: 25 }, true), '')
})

import { first9Label } from './leg_round.ts'

test('first 9 reads "F9 n.n", and nothing before dart nine', () => {
  assert.equal(first9Label(60), 'F9 60.0')
  assert.equal(first9Label(45.25), 'F9 45.3')
  assert.equal(first9Label(null), '')
  assert.equal(first9Label(undefined), '')
})

import { matchPart } from './leg_round.ts'

test('the whole match goes in brackets after this leg, only once there is one', () => {
  assert.equal(matchPart(64.8), ' (64.8)')
  assert.equal(matchPart(60), ' (60.0)')
  assert.equal(matchPart(null), '')
  assert.equal(matchPart(undefined), '')
})

test('a card says Double in until that player has hit one, and never once the game is over', () => {
  assert.equal(doubleInLine(true), 'Double in')
  assert.equal(doubleInLine(false), '')
  assert.equal(doubleInLine(undefined), '')
  assert.equal(doubleInLine(true, true), '')
})
