import { test } from 'node:test'
import assert from 'node:assert/strict'
import { cardTarget } from './card_target.ts'

test('Around the Clock: each card says the number its player is on', () => {
  assert.equal(cardTarget({ game: 'around_the_clock', target: 14, variant: 'any' }), 'on 14')
  assert.equal(cardTarget({ game: 'around_the_clock', target: 7, variant: 'doubles' }), 'on D7')
  assert.equal(cardTarget({ game: 'around_the_clock', target: 3, variant: 'triples' }), 'on T3')
})

test('the bull is said as Bull, and a player who cleared the last number is done', () => {
  assert.equal(cardTarget({ game: 'around_the_clock', target: 'Bull', variant: 'any' }), 'on Bull')
  assert.equal(cardTarget({ game: 'around_the_clock', target: 'Bull', variant: 'doubles' }), 'on Bull')
  assert.equal(cardTarget({ game: 'around_the_clock', target: null, is_over: true }), 'done')
  assert.equal(cardTarget({ game: 'around_the_clock', target: 20, is_over: true }), 'done')
})

test('games where everyone throws at the round\'s number have no target row', () => {
  for (const game of ['around_the_world', 'shanghai', 'bobs_27', 'bermuda', 'golf', 'checkout',
    'finishing50', 'treble20', 'x01', 'count_up']) {
    assert.equal(cardTarget({ game, target: 12 }), null, game)
  }
  assert.equal(cardTarget(null), null)
  assert.equal(cardTarget({ target: 4 }), null)
})
