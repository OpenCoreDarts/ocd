// Stats opens on the active player, the whole board one tap away.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { statsOpensOn } from './stats_open.ts'

const players = [{ player: 'carla', finished: 4 }, { player: 'ned', finished: 0 }]

test('the player picked on the home, with a finished game here, is where Stats opens', () => {
  assert.equal(statsOpensOn('Carla ', players, false), 'carla')
})

test('no finished game yet, an unknown name, or the unnamed player open the whole board', () => {
  assert.equal(statsOpensOn('Ned', players, false), null)
  assert.equal(statsOpensOn('Dana', players, false), null)
  assert.equal(statsOpensOn('Player', [{ player: 'player', finished: 9 }], false), null)
  assert.equal(statsOpensOn('', players, false), null)
  assert.equal(statsOpensOn(null, players, false), null)
})

test('the hosted page always opens the whole board', () => {
  assert.equal(statsOpensOn('Carla', players, true), null)
})
