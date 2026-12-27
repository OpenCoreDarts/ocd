import { test } from 'node:test'
import assert from 'node:assert/strict'
import { isThatGame, nextRematch, isRanked, shownGame, tabToRepeat } from './rematch.ts'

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

test('double in and a picked Killer number move with their player too', () => {
  const g = { mode: 'party501', players: ['ann', 'bob'], cfg: { players: ['ann', 'bob'], double_in: [true, false] } }
  assert.deepEqual(nextRematch(g).cfg, { players: ['bob', 'ann'], double_in: [false, true] })
  const k = { mode: 'killer', players: ['ann', 'bob', 'cat'], cfg: { players: ['ann', 'bob', 'cat'], assign: 'pick', numbers: [20, 7, 3] } }
  assert.deepEqual(nextRematch(k).cfg!.numbers, [7, 3, 20])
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

const solo501 = { mode: 'x01', players: ['ann'], cfg: { start: 501 } }
const party = { mode: 'party501', players: ['ann', 'bob', 'cat', 'dan', 'eve'], cfg: {} }

test('the stored game that is the one on the board is repeated, whichever tab the screen came from', () => {
  const stored = { trainer: solo501, play: party }
  const onBoard = shownGame({ mode: 'party501', state: { players: ['cat', 'dan', 'eve', 'ann', 'Bob '] } })
  assert.equal(tabToRepeat(stored, 'play', onBoard), 'play')
  assert.equal(tabToRepeat(stored, 'trainer', onBoard), 'play', 'the order moved, the players are the same')
  assert.equal(tabToRepeat(stored, 'play', shownGame({ mode: 'x01', player: 'ann', state: {} })), 'trainer',
    'a Trainer game resumed from Play is still that Trainer game')
})

test('when both or neither stored game is the one on the board, the tab it was started from decides', () => {
  const duel = { mode: 'x01', players: ['ann', 'bob'], cfg: {} }
  const onBoard = shownGame({ mode: 'x01', state: { players: ['ann', 'bob'] } })
  for (const stored of [{ trainer: duel, play: duel }, { trainer: solo501, play: party }, { trainer: null, play: null }]) {
    assert.equal(tabToRepeat(stored, 'play', onBoard), 'play')
    assert.equal(tabToRepeat(stored, 'trainer', onBoard), 'trainer')
    assert.equal(tabToRepeat(stored, 'tournaments', onBoard), 'trainer')
  }
  assert.equal(tabToRepeat({ trainer: solo501, play: party }, 'play', null), 'play', 'no game known: the tab')
})

test('a stored game is that game only with the same mode and the same players', () => {
  assert.equal(isThatGame(solo501, shownGame({ mode: 'x01', player: 'Ann', state: {} })), true)
  assert.equal(isThatGame(solo501, shownGame({ mode: 'x01', state: { players: ['ann', 'bob'] } })), false)
  assert.equal(isThatGame(solo501, shownGame({ mode: 'countup', player: 'ann', state: {} })), false)
  assert.equal(isThatGame(null, shownGame({ mode: 'x01', player: 'ann', state: {} })), false)
  assert.equal(isThatGame(solo501, shownGame(null)), false)
})
