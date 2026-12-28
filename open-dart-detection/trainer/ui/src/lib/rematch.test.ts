import { test } from 'node:test'
import assert from 'node:assert/strict'
import { gameToRepeat, isThatGame, nextRematch, isRanked, ownerFromView, ownerOfGame, shownGame } from './rematch.ts'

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

const duel = { mode: 'x01', players: ['ann', 'bob'], cfg: { start: 501, origin: 'trainer' } }
const soloOnBoard = { mode: 'x01', player: 'ann', state: {} }
const duelOnBoard = { mode: 'x01', state: { players: ['ann', 'bob'] } }

// ── which start screen a game belongs to ──
const own = (over: Partial<Parameters<typeof ownerOfGame>[0]> = {}) =>
  ownerOfGame({ canStart: true, launchedFrom: 'trainer', tournament: false, mode: 'x01', players: 1, ...over })

test('a game with two or more players, or a party mode, is Play\'s wherever it was started', () => {
  for (const launchedFrom of ['trainer', 'play', '']) {
    assert.equal(own({ launchedFrom, players: 2 }), 'play', launchedFrom)
    assert.equal(own({ launchedFrom, players: 4 }), 'play', launchedFrom)
    assert.equal(own({ launchedFrom, mode: 'golf', players: 1 }), 'play', launchedFrom)
  }
})

test('a one-player game stays with the view it was started from, the Trainer when unknown', () => {
  assert.equal(own(), 'trainer')
  assert.equal(own({ launchedFrom: '' }), 'trainer')
  assert.equal(own({ launchedFrom: 'play' }), 'play', 'Play is never turned into the Trainer')
})

test('a tournament match is the tournament\'s, and it comes before the player count', () => {
  assert.equal(own({ launchedFrom: 'tournaments', players: 2 }), 'tournaments')
  assert.equal(own({ launchedFrom: 'trainer', tournament: true, players: 2 }), 'tournaments', 'after a reload only the board knows')
})

test('where no game may start from the page nobody owns the game', () => {
  for (const launchedFrom of ['trainer', 'play', 'tournaments'])
    assert.equal(own({ canStart: false, launchedFrom, players: 2, tournament: true }), null)
})

test('the owner is read off the board\'s view', () => {
  assert.equal(ownerFromView(duelOnBoard, 'trainer', true), 'play', 'resumed from the Trainer\'s card')
  assert.equal(ownerFromView(soloOnBoard, 'trainer', true), 'trainer')
  assert.equal(ownerFromView({ ...duelOnBoard, tournament: { id: 't1' } }, 'trainer', true), 'tournaments')
  assert.equal(ownerFromView({ mode: 'bulloff', state: { players: ['ann', 'bob'], opening_phase: true } }, 'trainer', true), 'play')
  assert.equal(ownerFromView(duelOnBoard, 'trainer', false), null)
  assert.equal(ownerFromView({ ...duelOnBoard, run_id: 'online-abc' }, 'trainer', true), null, 'an online match that has ended')
  assert.equal(ownerFromView(null, 'play', true), null, 'no game: the caller keeps to its view')
  assert.equal(ownerFromView({ mode: null, state: {} }, 'play', true), null)
})

// ── 🔁, Play again and Swap order start the game shown, or nothing ──
test('the stored game that is the one shown is repeated, whichever view it was started from', () => {
  const stored = { trainer: solo501, play: party }
  const onBoard = shownGame({ mode: 'party501', state: { players: ['cat', 'dan', 'eve', 'ann', 'Bob '] } })
  assert.deepEqual(gameToRepeat(stored, onBoard, 'play'), { game: party, launch: 'play' }, 'the order moved, the players are the same')
  assert.deepEqual(gameToRepeat(stored, shownGame(soloOnBoard), 'trainer'), { game: solo501, launch: 'trainer' })
  // a drill started from a Play result: the drill, started the way it was, not the last Play game
  assert.deepEqual(gameToRepeat(stored, shownGame(soloOnBoard), 'play'), { game: solo501, launch: 'trainer' })
  // a one-player game Play started, after the view was forgotten
  assert.deepEqual(gameToRepeat({ trainer: null, play: solo501 }, shownGame(soloOnBoard), 'trainer'), { game: solo501, launch: 'play' })
})

test('no stored game is the one shown: nothing to repeat', () => {
  assert.equal(gameToRepeat({ trainer: solo501, play: party }, shownGame(duelOnBoard), 'play'), null)
  assert.equal(gameToRepeat({ trainer: null, play: null }, shownGame(duelOnBoard), 'play'), null)
  assert.equal(gameToRepeat({ trainer: solo501, play: party }, null, 'play'), null)
})

test('both stored games are the one shown: its owner\'s is taken', () => {
  const mine = { ...solo501, cfg: { start: 301 } }
  const stored = { trainer: solo501, play: mine }
  assert.deepEqual(gameToRepeat(stored, shownGame(soloOnBoard), 'play'), { game: mine, launch: 'play' })
  assert.deepEqual(gameToRepeat(stored, shownGame(soloOnBoard), 'trainer'), { game: solo501, launch: 'trainer' })
})

test('a two-player game the Trainer stored starts again through Play, with its own players', () => {
  assert.deepEqual(gameToRepeat({ trainer: duel, play: party }, shownGame(duelOnBoard), 'play'), { game: duel, launch: 'play' })
  assert.equal(gameToRepeat({ trainer: duel, play: party }, shownGame(soloOnBoard), 'trainer'), null, 'never offered for another game')
})

test('a tournament match is never repeated as a free game, not even an equal one; a drill after it is', () => {
  const stored = { trainer: duel, play: duel }
  assert.equal(gameToRepeat(stored, shownGame(duelOnBoard), 'tournaments'), null)
  const bull = shownGame({ mode: 'bulloff', state: { players: ['ann', 'bob'], opening_phase: true } })
  assert.equal(gameToRepeat(stored, bull, 'tournaments'), null, 'nor while its bull-off runs')
  // a tournament match never has one player: this is the drill its result offers
  assert.deepEqual(gameToRepeat({ trainer: solo501, play: duel }, shownGame(soloOnBoard), 'tournaments'),
    { game: solo501, launch: 'trainer' })
})

test('while the opening throws decide who starts, the players tell which game it is', () => {
  const bull = shownGame({ mode: 'bulloff', state: { players: ['bob', 'ann'], opening_phase: true } })
  assert.deepEqual(gameToRepeat({ trainer: null, play: duel }, bull, 'play'), { game: duel, launch: 'play' })
  assert.equal(gameToRepeat({ trainer: solo501, play: party }, bull, 'play'), null)
})

test('a stored game is that game only with the same mode and the same players', () => {
  assert.equal(isThatGame(solo501, shownGame({ mode: 'x01', player: 'Ann', state: {} })), true)
  assert.equal(isThatGame(solo501, shownGame({ mode: 'x01', state: { players: ['ann', 'bob'] } })), false)
  assert.equal(isThatGame(solo501, shownGame({ mode: 'countup', player: 'ann', state: {} })), false)
  assert.equal(isThatGame(null, shownGame({ mode: 'x01', player: 'ann', state: {} })), false)
  assert.equal(isThatGame(solo501, shownGame(null)), false)
})
