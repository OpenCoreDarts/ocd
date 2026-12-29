import test from 'node:test'
import assert from 'node:assert/strict'
import {
  entrantName, friendlyWhy, gamesPlayed, noPairsText, openPairs, pairsLine, poolDoneText, poolMeta, type Pool,
} from './tournament_pool.ts'

const slot = (a: string, b: string) => ({ slot_id: a + b, a, b, legs_to_win: 1 })
const SLOTS = [slot('a', 'b'), slot('c', 'd'), slot('a', 'c'), slot('b', 'd')]
const pool = (over: Partial<Pool> = {}): Pool => ({
  format: 'open_pool', cfg: { start: 501, out: 'double', legs_to_win: 1, target_games: 3 },
  entrants: { a: { name: 'Ann' }, b: { name: 'Bob' }, c: { name: 'Cat' }, d: { name: 'Dan', retired: true } },
  engine: { phase: 'pool', results: { x: {}, y: {} } },
  standings: [{ entrant: 'a', played: 2 }, { entrant: 'b', played: 1 }, { entrant: 'c', played: 1 }, { entrant: 'd', played: 0, left: true }],
  ...over,
})

test('nobody tapped: every open match, the suggested one first', () => {
  assert.deepEqual(openPairs(SLOTS, []), SLOTS)
})
test('one tapped: that player against everybody still open', () => {
  assert.deepEqual(openPairs(SLOTS, ['a']).map((s) => s.slot_id), ['ab', 'ac'])
})
test('two or more tapped: only matches among them', () => {
  assert.deepEqual(openPairs(SLOTS, ['a', 'b', 'c']).map((s) => s.slot_id), ['ab', 'ac'])
  assert.deepEqual(openPairs(SLOTS, ['b', 'c']), [])
})
test('an empty answer says why and what to do', () => {
  assert.equal(noPairsText(pool(), ['a']), 'Ann has played everybody here.')
  assert.equal(noPairsText(pool(), ['b', 'c']), 'They have already played each other. Tap another player, or clear.')
  assert.equal(noPairsText(pool(), []), 'Everybody has played everybody.')
})
test('the line under the name says the rules and how many are played', () => {
  assert.equal(poolMeta(pool()), 'Open pool · 501 double out · best of 1 · 2 played')
  assert.equal(poolMeta(pool({ cfg: { start: 301, out: 'straight', legs_to_win: 2, handicap: true } })),
    'Open pool · 301 straight out · best of 3 · handicap · 2 played')
})
test('games played per player come from the table', () => {
  assert.deepEqual(gamesPlayed(pool()), { a: 2, b: 1, c: 1, d: 0 })
})
test('the games everybody was meant to play are done when nobody still here has fewer', () => {
  assert.equal(poolDoneText(pool()), '')
  const all = (n: number) => [{ entrant: 'a', played: n }, { entrant: 'b', played: n }, { entrant: 'd', played: 0, left: true }]
  assert.equal(poolDoneText(pool({ standings: all(3) })), 'Everybody has played 3 games. Play on, or start the playoffs.')
  assert.equal(poolDoneText(pool({ standings: all(3), cfg: { target_games: null } })), '')
})
test('a pair is two names, never an id', () => {
  assert.equal(pairsLine(pool(), SLOTS[0]), 'Ann vs Bob')
  assert.equal(entrantName(pool(), null), 'TBD')
  assert.equal(entrantName(pool(), 'zz'), '?')
  assert.equal(entrantName(pool(), 'd'), 'Dan (retired)')
})
test('a friendly match in a ranked tournament says why', () => {
  assert.equal(friendlyWhy('start'), 'ranked is 501')
  assert.equal(friendlyWhy('out'), 'ranked is double out')
  assert.equal(friendlyWhy('handicap'), 'handicap')
  assert.equal(friendlyWhy('legs'), 'one leg is never ranked')
  assert.equal(friendlyWhy(undefined), '')
})
