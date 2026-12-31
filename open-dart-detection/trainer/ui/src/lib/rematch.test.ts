import { test } from 'node:test'
import assert from 'node:assert/strict'
import { canShuffle, gameToRepeat, isThatGame, nextRematch, isRanked, ownerFromView, ownerOfGame, peopleOf, satOut, satOutSay, shownGame, shuffleRematch, sidesIn, soleWinner, winnersStep, withJoined, withStep, withoutPlayers, type LastGame } from './rematch.ts'
import { throwOrderFromTeams, type Teams } from './play_teams.ts'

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

test('2v2: the turn moves to the next player, who changes teams with nobody', () => {
  // Play stores the checked players in their own order; who throws when is in the teams
  const g = { mode: 'x01', players: ['ann', 'bob', 'cat', 'dan'],
    cfg: { players: ['ann', 'cat', 'bob', 'dan'], teams: [['ann', 'bob'], ['cat', 'dan']], start: 501, stats_off: [true, false, false, false] } }
  const a = nextRematch(g)
  assert.deepEqual(a.players, ['cat', 'bob', 'dan', 'ann'])
  assert.deepEqual(a.cfg, { players: ['cat', 'bob', 'dan', 'ann'], teams: [['cat', 'dan'], ['bob', 'ann']], start: 501,
    stats_off: [false, false, false, true] })
})

// ── Shuffle & rematch ──
const seeded = (seed: number) => () => (seed = (seed * 16807) % 2147483647) / 2147483647

test('shuffle: a new order every time, and what is a player\'s goes with them', () => {
  const players = ['ann', 'bob', 'cat', 'dan', 'eve'], start = [170, 301, 501, 701, 501]
  const double_in = [true, false, false, true, false]
  const g = { mode: 'party501', players, cfg: { players, start, double_in, catch_up: true } }
  const seen = new Set<string>(), rng = seeded(7)
  for (let i = 0; i < 300; i++) {
    const a = shuffleRematch(g, rng)
    assert.notDeepEqual(a.players, players, 'never the order that was just played')
    assert.deepEqual([...a.players].sort(), players)
    assert.deepEqual(a.cfg!.players, a.players)
    a.players.forEach((p, i) => {
      const was = players.indexOf(p)
      assert.equal((a.cfg!.start as number[])[i], start[was])
      assert.equal((a.cfg!.double_in as boolean[])[i], double_in[was])
    })
    assert.equal(a.cfg!.catch_up, true)
    seen.add(a.players[0])
  }
  assert.equal(seen.size, 5, 'everybody gets to start')
  assert.deepEqual(g.players, ['ann', 'bob', 'cat', 'dan', 'eve'], 'the stored game is not mutated')
})

test('shuffle in 2v2 keeps the partners together', () => {
  const g = { mode: 'x01', players: ['ann', 'cat', 'bob', 'dan'], cfg: { players: ['ann', 'cat', 'bob', 'dan'], teams: [['ann', 'bob'], ['cat', 'dan']] } }
  const orders = new Set<string>(), rng = seeded(7)
  for (let i = 0; i < 200; i++) {
    const a = shuffleRematch(g, rng)
    const teams = a.cfg!.teams as string[][]
    assert.deepEqual(teams.map((t) => [...t].sort().join('+')).sort(), ['ann+bob', 'cat+dan'])
    assert.deepEqual(a.players, [teams[0][0], teams[1][0], teams[0][1], teams[1][1]])
    assert.notDeepEqual(a.players, g.players)
    orders.add(a.players.join())
  }
  assert.equal(orders.size, 7, 'every other order of the two pairs')
})

const pairs3 = { mode: 'party501', players: ['ann', 'bob', 'cat', 'dan', 'eve', 'kim'],
  cfg: { players: ['ann', 'bob', 'cat', 'dan', 'eve', 'kim'], teams: [['ann', 'dan'], ['bob', 'eve'], ['cat', 'kim']], places: true } }
const together = (g: LastGame) => (g.cfg!.teams as string[][]).map((t) => [...t].sort().join('+')).sort()

test('three pairs: the next player starts and every pair stays together, also shuffled', () => {
  const a = nextRematch(pairs3)
  assert.deepEqual(a.players, ['bob', 'cat', 'dan', 'eve', 'kim', 'ann'])
  assert.deepEqual(a.cfg!.teams, [['bob', 'eve'], ['cat', 'kim'], ['dan', 'ann']])
  const rng = seeded(3), openers = new Set<string>()
  for (let i = 0; i < 200; i++) {
    const b = shuffleRematch(pairs3, rng)
    assert.deepEqual(together(b), together(pairs3))
    assert.deepEqual(b.players, throwOrderFromTeams(b.cfg!.teams as Teams))
    openers.add(b.players[0])
  }
  assert.equal(openers.size, 6)
})

test('a pair that sat out leaves together, and one pair alone is no game', () => {
  const state = { game: 'party501', is_over: true, players: pairs3.players, teams: pairs3.cfg.teams, per_team: [], sitting_out: [1] }
  assert.deepEqual(satOut({ mode: 'party501', state }), ['bob + eve'])
  assert.deepEqual(peopleOf(pairs3, ['bob + eve']), ['bob', 'eve'])
  const left = withoutPlayers(pairs3, ['bob + eve'])!
  assert.deepEqual([left.players, left.cfg!.teams], [['ann', 'cat', 'dan', 'kim'], [['ann', 'dan'], ['cat', 'kim']]])
  assert.equal(sidesIn(left), 2)
  assert.equal(withoutPlayers(pairs3, ['bob + eve', 'ann + dan']), null)
  assert.match(satOutSay(['bob + eve', 'ann + dan'], 1, true), /and one pair alone is no game/)
})

test('a shuffle is for three players and more, never for a ranked match', () => {
  const of = (n: number, cfg = {}) => ({ mode: 'x01', players: ['ann', 'bob', 'cat'].slice(0, n), cfg })
  assert.equal(canShuffle(of(3)), true)
  assert.equal(canShuffle(of(2)), false, 'with two, Play again is the only other order')
  assert.equal(canShuffle(of(1)), false)
  assert.equal(canShuffle(of(3, { ranked: true })), false)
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

// ── 🔁, Play again and Shuffle start the game shown, or nothing ──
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

const four = { mode: 'party501', players: ['ann', 'bob', 'cat', 'dan'],
  cfg: { players: ['ann', 'bob', 'cat', 'dan'], start: [501, 301, 170, 701], double_in: [true, false, false, false], places: true } }

test('who still sits out when the game is over has left; during the game they are only away', () => {
  const state = { players: ['ann', 'bob', 'cat'], sitting_out: [1, 2], is_over: true }
  assert.deepEqual(satOut({ mode: 'party501', state }), ['bob', 'cat'])
  assert.deepEqual(satOut({ mode: 'party501', state: { ...state, is_over: false } }), [])
  assert.deepEqual(satOut({ mode: 'x01', state: { players: ['ann'], is_over: true } }), [])
  assert.deepEqual(satOut(null), [])
})

test('the next game starts without who has left, and the others keep their own rules', () => {
  const g = withoutPlayers(four, ['bob'])
  assert.deepEqual(g, { mode: 'party501', players: ['ann', 'cat', 'dan'],
    cfg: { players: ['ann', 'cat', 'dan'], start: [501, 170, 701], double_in: [true, false, false], places: true } })
  assert.deepEqual(nextRematch(g!).players, ['cat', 'dan', 'ann'])
  assert.equal(four.players.length, 4, 'the stored game is not mutated')
  assert.deepEqual(withoutPlayers(four, []), four)
})

test('one player alone is no next game', () => {
  assert.equal(withoutPlayers(four, ['ann', 'bob', 'cat']), null)
  assert.equal(canShuffle(withoutPlayers(four, ['ann', 'bob'])!), false)
})

test('the result says who sat out, and the sentence stays while they are tapped in and out', () => {
  assert.equal(satOutSay(['bob'], 3), 'bob sat out. Tap to choose who is in the next game.')
  assert.equal(satOutSay(['bob', 'cat'], 2), 'bob and cat sat out. Tap to choose who is in the next game.')
  assert.equal(satOutSay(['bob', 'cat', 'dan'], 5), 'bob, cat and dan sat out. Tap to choose who is in the next game.')
  assert.equal(satOutSay(['bob'], 1), 'bob sat out, and one player alone is no game. Tap bob to play again.')
  assert.equal(satOutSay(['bob', 'cat'], 1), 'bob and cat sat out, and one player alone is no game. Tap somebody to play again.')
  assert.equal(satOutSay([], 3), '')
})

test('whoever joined later starts the next game like everybody', () => {
  const g = { mode: 'party501', players: ['ann', 'bob'], cfg: { players: ['ann', 'bob'], start: 301, catch_up: true } }
  assert.deepEqual(withJoined(g, 'cat'),
    { mode: 'party501', players: ['ann', 'bob', 'cat'], cfg: { players: ['ann', 'bob', 'cat'], start: 301, catch_up: true }, joined: ['cat'] })
  assert.deepEqual(g.players, ['ann', 'bob'], 'the stored game is not mutated')
})

test('with rules per player they have their own, or the usual ones', () => {
  const g = { mode: 'party501', players: ['ann', 'bob'], cfg: { players: ['ann', 'bob'], start: [170, 301], double_out: false } }
  assert.deepEqual(withJoined(g, 'cat').cfg, { players: ['ann', 'bob', 'cat'], start: [170, 301, 501], double_out: false })
  assert.deepEqual(withJoined(g, 'cat', { start: 701, double_out: true, double_in: true }).cfg,
    { players: ['ann', 'bob', 'cat'], start: [170, 301, 701], double_out: [false, false, true], double_in: [false, false, true] })
})

test('the winner starts one step higher, and the same tap takes it back', () => {
  const g: LastGame = { mode: 'party501', players: ['Ann', 'Bob'], cfg: { players: ['Ann', 'Bob'], start: [301, 501], catch_up: true } }
  assert.deepEqual(winnersStep(g, 'ann'), { to: 501, on: false })
  const up = withStep(g, 'ann', true)
  assert.deepEqual(up.cfg, { players: ['Ann', 'Bob'], start: [501, 501], catch_up: true })
  assert.deepEqual(winnersStep(up, 'ann'), { to: 501, on: true }, 'the key still names the step that was taken')
  assert.deepEqual(withStep(up, 'ann', true), up, 'one win, one step')
  assert.deepEqual(withStep(up, 'ann', false), g)
  assert.deepEqual(nextRematch(up), { mode: 'party501', players: ['Bob', 'Ann'],
    cfg: { players: ['Bob', 'Ann'], start: [501, 501], catch_up: true } }, 'the next game starts without the mark')
})

test('another winner after a corrected result: the first one’s step is taken back', () => {
  const g: LastGame = { mode: 'party501', players: ['ann', 'bob'], cfg: { players: ['ann', 'bob'], start: [301, 301] } }
  const bob = withStep(withStep(g, 'ann', true), 'bob', true)
  assert.deepEqual(bob.cfg?.start, [301, 501])
  assert.deepEqual(withStep(bob, 'bob', false), g)
})

test('one start for everybody becomes one each, and the highest has no step', () => {
  const g: LastGame = { mode: 'x01', players: ['ann', 'bob'], cfg: { players: ['ann', 'bob'], start: 501 } }
  assert.deepEqual(withStep(g, 'bob', true).cfg?.start, [501, 701])
  assert.deepEqual(withStep({ mode: 'party501', players: ['ann', 'bob'] }, 'ann', true).cfg?.start, [701, 501])
  assert.equal(winnersStep({ ...g, cfg: { start: [701, 170] } }, 'ann'), null)
  assert.equal(winnersStep(g, 'cat'), null)
})

test('whoever came in later did not play from their own start: no step', () => {
  const g = withJoined({ mode: 'party501', players: ['ann', 'bob'], cfg: { start: 501 } }, 'cat')
  assert.equal(winnersStep(g, 'Cat'), null)
  assert.deepEqual(winnersStep(g, 'ann'), { to: 701, on: false })
})

test('a shared win has no one winner', () => {
  assert.equal(soleWinner({ is_over: true, winner: 'Ann' }), 'Ann')
  assert.equal(soleWinner({ is_over: true, winner: 'Ann', winners: ['Ann'] }), 'Ann')
  assert.equal(soleWinner({ is_over: true, winner: 'Ann', winners: ['Ann', 'Bob'] }), '')
  assert.equal(soleWinner({ is_over: false, winner: 'Ann' }), '', 'the others still play on')
  assert.equal(soleWinner(null), '')
})
