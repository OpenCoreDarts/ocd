import { test } from 'node:test'
import assert from 'node:assert/strict'
import { correctionFor, correctionMap, viewThrower } from './correction.ts'

const TABLET = { style: 'tap', confirm: 'timeout' }
const ANN = { style: 'crosshair', confirm: 'button' }

test('the thrower of the dart being corrected brings their own style; else the tablet\'s', () => {
  const by = { ann: ANN }
  assert.deepEqual(correctionFor('Ann', by, TABLET, false), ANN)
  assert.deepEqual(correctionFor('  ANN ', by, TABLET, false), ANN, 'names are matched as the board stores them')
  assert.deepEqual(correctionFor('bob', by, TABLET, false), TABLET, 'a player with none set: the tablet\'s')
  assert.deepEqual(correctionFor(null, by, TABLET, false), TABLET, 'no game: the tablet\'s')
})

test('the hosted page keeps its own stored value', () => {
  assert.deepEqual(correctionFor('ann', { ann: ANN }, TABLET, true), TABLET)
})

test('a broken stored value never reaches the board: the tablet\'s applies', () => {
  assert.deepEqual(correctionFor('ann', { ann: { style: 'glide', confirm: 'button' } }, TABLET, false), TABLET)
})

test('the map is read from the roster rows, a row without a style is left out', () => {
  const m = correctionMap([
    { name: 'Ann', correction: ANN },
    { name: 'bob' },
    { name: 'cy', correction: { style: 'x', confirm: 'timeout' } },
  ])
  assert.deepEqual(m, { ann: ANN })
})

test('the thrower is the DISPLAY thrower while the darts still stand, else the current one', () => {
  assert.equal(viewThrower({ player: 'p', state: { display_current_player: 'ann', current_player: 'bob' } }), 'ann')
  assert.equal(viewThrower({ player: 'p', state: { current_player: 'bob' } }), 'bob')
  assert.equal(viewThrower({ player: 'solo', state: null }), 'solo')
  assert.equal(viewThrower(null), null)
})

test('in batch review the preview state names the thrower of the held darts', () => {
  const v = { player: 'p', state: { current_player: 'bob' }, preview_state: { current_player: 'ann' } }
  assert.equal(viewThrower(v, true), 'ann')
  assert.equal(viewThrower(v, false), 'bob')
})
