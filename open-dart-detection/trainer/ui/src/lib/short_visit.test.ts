import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ENDS_AT_CONFIRM, shortVisit, shortVisitAsk } from './short_visit.ts'

const legs = { state: { legs_to_win: 3 } }
const darts = (n: number) => Array.from({ length: n }, () => ({ score: 'T20' }))
const two = { players: ['Ann', 'Bob'], current: 0 }

test('one or two darts in a match with legs: Confirm would pass the turn early', () => {
  assert.equal(shortVisit({ ...legs, held: darts(1) }), 1)
  assert.equal(shortVisit({ ...legs, held: darts(2) }), 2)
  assert.deepEqual(shortVisitAsk(1, legs), { ask: 'Only one dart. Pass the turn?', yes: 'Pass the turn' })
  assert.deepEqual(shortVisitAsk(2, legs), { ask: 'Only two darts. Pass the turn?', yes: 'Pass the turn' })
})

test('the games that end a short visit at Confirm ask too; alone it is the visit that ends', () => {
  for (const game of ENDS_AT_CONFIRM) assert.equal(shortVisit({ state: { game, ...two }, held: darts(2) }), 2, game)
  const solo = { state: { game: 'cricket', players: ['Ann'], current: 0 }, held: darts(2) }
  assert.equal(shortVisit(solo), 2)
  assert.deepEqual(shortVisitAsk(2, solo), { ask: 'Only two darts. End this visit?', yes: 'End the visit' })
})

test('a whole visit, an empty one, a bust and a won leg are confirmed at once', () => {
  assert.equal(shortVisit({ ...legs, held: darts(3) }), 0)
  assert.equal(shortVisit({ ...legs, held: [] }), 0)
  assert.equal(shortVisit({ ...legs, held: darts(2), preview_busted: true }), 0)
  assert.equal(shortVisit({ ...legs, held: darts(2), preview_visit_closed: true }), 0)
  assert.equal(shortVisit({ ...legs, held: darts(2), preview_over: true }), 0)
})

test('nothing is asked when the turn has already moved on, or for an opening throw', () => {
  const killer = { state: { game: 'killer', ...two }, held: darts(1) }
  assert.equal(shortVisit({ ...killer, preview_state: { current: 0 } }), 1)
  assert.equal(shortVisit({ ...killer, preview_state: { current: 1 } }), 0)
  assert.equal(shortVisit({ state: { game: 'killer_claim', opening_phase: true, ...two }, held: darts(1) }), 0)
  assert.equal(shortVisit({ state: { legs_to_win: 3, opening_phase: true, ...two }, held: darts(1) }), 0)
})

test('a game whose visit goes on until the pull, the bull-off and no game ask nothing', () => {
  assert.equal(shortVisit({ state: { game: 'x01', legs_to_win: null, ...two }, held: darts(2) }), 0)
  assert.equal(shortVisit({ state: { game: 'golf', ...two }, held: darts(1) }), 0)
  assert.equal(shortVisit({ state: {}, held: darts(1) }), 0)
  assert.equal(shortVisit(null), 0)
})
