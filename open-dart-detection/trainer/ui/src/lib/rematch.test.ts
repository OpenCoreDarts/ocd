import { test } from 'node:test'
import assert from 'node:assert/strict'
import { nextRematch, isRanked } from './rematch.ts'

test('three players: P2 starts, P3 is second, P1 third — and again on the next replay', () => {
  const g = { mode: 'x01', players: ['p1', 'p2', 'p3'], cfg: { players: ['p1', 'p2', 'p3'], start: 501 } }
  const a = nextRematch(g)
  assert.deepEqual(a.players, ['p2', 'p3', 'p1'])
  assert.deepEqual(a.cfg, { players: ['p2', 'p3', 'p1'], start: 501 })
  assert.deepEqual(nextRematch(a).players, ['p3', 'p1', 'p2'])
  assert.deepEqual(nextRematch(nextRematch(a)).players, ['p1', 'p2', 'p3'], 'full circle')
  assert.deepEqual(g.players, ['p1', 'p2', 'p3'], 'the stored game is not mutated')
})

test('a player keeps their own finish when the order moves', () => {
  const g = { mode: 'x01', players: ['ann', 'bob'], cfg: { players: ['ann', 'bob'], start: 301, double_out: [true, false] } }
  assert.deepEqual(nextRematch(g).cfg, { players: ['bob', 'ann'], start: 301, double_out: [false, true] })
})

test('per-player start and stats_off lists rotate with the seats', () => {
  const g = {
    mode: 'x01', players: ['ann', 'bob', 'cara'],
    cfg: { players: ['ann', 'bob', 'cara'], start: [501, 301, 170], stats_off: [false, true, false] },
  }
  assert.deepEqual(nextRematch(g).cfg, {
    players: ['bob', 'cara', 'ann'], start: [301, 170, 501], stats_off: [true, false, false],
  })
})

test('a list that merely has one entry per player by coincidence stays put', () => {
  const routes = [[16, 8, 4], [20, 10, 5]]
  const g = { mode: 'checkout_routes', players: ['ann', 'bob'], cfg: { players: ['ann', 'bob'], rounds: 3, routes } }
  const a = nextRematch(g)
  assert.deepEqual(a.players, ['bob', 'ann'])
  assert.deepEqual(a.cfg!.routes, routes)
})

test('solo games and ranked matches replay exactly as they were', () => {
  const solo = { mode: 'x01', players: ['ann'], cfg: { players: ['ann'], start: 501 } }
  assert.equal(nextRematch(solo), solo)
  const ranked = { mode: 'match501', players: ['ann', 'bob'], cfg: { players: ['ann', 'bob'], legs: 3, ranked: true, starter_mode: 'random' } }
  assert.equal(nextRematch(ranked), ranked)
  assert.equal(isRanked({ mode: 'match501', players: ['a', 'b'], cfg: { players: ['a', 'b'] } }), true, 'a match501 without the flag is treated as ranked')
  const friendly = { mode: 'match501', players: ['ann', 'bob'], cfg: { players: ['ann', 'bob'], legs: 3, ranked: false } }
  assert.deepEqual(nextRematch(friendly).players, ['bob', 'ann'])
  assert.deepEqual(nextRematch({ mode: 'cricket', players: ['ann', 'bob'], cfg: { players: ['ann', 'bob'], variant: 'score' } }).players, ['bob', 'ann'])
})
