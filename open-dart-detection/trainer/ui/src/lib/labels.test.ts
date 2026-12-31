import { test } from 'node:test'
import assert from 'node:assert/strict'
import { catchUpMsg, gamesLabel, placeLabel, playedLabel, rankFigure, recapHeading, winText } from './labels.ts'

test('gamesLabel says "1 game", never "1 games"', () => {
  assert.equal(gamesLabel(1), '1 game')
  assert.equal(gamesLabel(0), '0 games')
  assert.equal(gamesLabel(12), '12 games')
})

test('recapHeading names a solo game once, on the line under the title', () => {
  const s = { game: 'around_the_clock', variant: 'doubles' }
  const h = recapHeading('around_the_clock', s)
  assert.equal(h.title, 'Game over')
  assert.equal(h.sub, playedLabel('around_the_clock', s))
  assert.ok(!h.title.includes(h.sub))
})

test('recapHeading: a match names the winner on top and the game under it', () => {
  const s = { game: 'match501', winner: 'ann', legs: [2, 1] }
  const h = recapHeading('match501', s)
  assert.equal(h.title, '🏆 ann wins 2–1!')
  assert.equal(h.sub, playedLabel('match501', s))
  const s3 = { game: 'match501', winner: 'ann', legs: [2, 1, 0] }
  assert.equal(recapHeading('match501', s3).title, '🏆 ann wins 2–1–0!')
})

test('recapHeading: a multiplayer game names the winner on top and the game under it', () => {
  const s = { game: 'count_up', multiplayer: true, standings: [{ player: 'ned' }] }
  const h = recapHeading('count_up', s)
  assert.equal(h.title, '🏆 ned wins!')
  assert.equal(h.sub, playedLabel('count_up', s))
})

test('recapHeading: 2v2 teams names both partners of the winning side', () => {
  const teams = [['Ann', 'Cat'], ['Bob', 'Dan']]
  const x01 = {
    game: 'x01', multiplayer: true, teams, winner_team: 0, winner: 'Ann',
  }
  assert.equal(recapHeading('x01', x01).title, '🏆 Ann + Cat wins!')
  const m501 = {
    game: 'match501', teams, winner_team: 1, winner: 'Bob', legs: [1, 2], legs_to_win: 2,
  }
  assert.equal(recapHeading('match501', m501).title, '🏆 Bob + Dan wins 2–1!')
  const cricket = {
    game: 'cricket', multiplayer: true, teams, winner_team: 1, winner: 'Bob + Dan',
  }
  assert.equal(recapHeading('cricket', cricket).title, '🏆 Bob + Dan wins!')
})

test('playedLabel appends random/hidden for Cricket numbers mode', () => {
  assert.equal(playedLabel('cricket', { game: 'cricket', variant: 'score' }), 'Cricket · score')
  assert.equal(playedLabel('cricket', { game: 'cricket', variant: 'noscore', targets_mode: 'random' }),
    'Cricket · no-score · random')
  assert.equal(playedLabel('cricket', { game: 'cricket', variant: 'cutthroat', targets_mode: 'hidden' }),
    'Cricket · cut-throat · hidden')
})

test('playedLabel appends holes / rounds for Golf and Closest to the Pin', () => {
  assert.equal(playedLabel('golf', { game: 'golf' }), 'Golf')
  assert.equal(playedLabel('golf', { game: 'golf', holes: 9 }), 'Golf · 9 holes')
  assert.equal(playedLabel('golf', { game: 'golf', holes: 18 }), 'Golf · 18 holes')
  assert.equal(playedLabel('pin_sniper', { game: 'pin_sniper' }), 'Closest to the Pin')
  assert.equal(playedLabel('pin_sniper', { game: 'pin_sniper', rounds: 5 }),
    'Closest to the Pin · 5 rounds')
  assert.equal(playedLabel('pin_sniper', { game: 'pin_sniper', rounds: 9 }),
    'Closest to the Pin · 9 rounds')
})

test('playedLabel names the lives of Beat the Score and the numbers of Scram', () => {
  assert.equal(playedLabel('beat_score', { game: 'beat_score' }), 'Beat the Score')
  assert.equal(playedLabel('beat_score', { game: 'beat_score', max_lives: 5 }), 'Beat the Score · 5 lives')
  assert.equal(playedLabel('scram', { game: 'scram' }), 'Scram')
  assert.equal(playedLabel('scram', { game: 'scram', target_label: '1–20' }), 'Scram · 1–20')
})

test('winText names one winner, or everybody who shares the win', () => {
  assert.equal(winText({ winner: 'ann' }), 'ann wins')
  assert.equal(winText({ winner: 'ann', winners: ['ann', 'cat'] }), 'ann and cat share the win')
  assert.equal(winText({ winner: 'ann', winners: ['ann', 'bob', 'cat'] }), 'ann, bob and cat share the win')
  for (const s of [null, undefined, {}, { winner: null }]) assert.equal(winText(s), '')
  const s = { game: 'party501', multiplayer: true, winner: 'ann', winners: ['ann', 'cat'], standings: [{ player: 'ann' }] }
  assert.equal(recapHeading('party501', s).title, '🏆 ann and cat share the win!')
})

test('catchUpMsg counts at most the three darts of the visit in Party 501', () => {
  const line = (thrown: number) => catchUpMsg({ game: 'party501', is_over: false, current: 1, current_player: 'bob',
    darts: [15, thrown], catch_up_by: { player: 'ann', darts: 15 } })
  assert.equal(line(12), 'ann finished (15) — bob can win in ≤2 or tie in 3')
  assert.equal(line(11), 'ann finished (15) — bob can win in ≤3')      // a turn was skipped or bust early
  assert.equal(line(9), 'ann finished (15) — bob can win in ≤3')
  assert.equal(line(14), 'ann finished (15) — bob can tie in 1 dart')
})

// ann, bob, cat and dan; the state as the board sends it while places are played for
const placeState = (over: Record<string, unknown>) => ({
  game: 'party501', is_over: false, players: ['ann', 'bob', 'cat', 'dan'], winner: 'ann',
  current: 1, current_player: 'bob', counted: [6, 6, 6, 6],
  standings: [{ player: 'ann', rank: 1, finished: true }, { player: 'bob', rank: 2, finished: false }], ...over })

test('the status line says who won and which place is played for, then place and round', () => {
  const at = (place: number, round: number, decided: unknown[], more = {}) =>
    catchUpMsg(placeState({ playing_for: { place, round, rounds: 3, decided }, ...more }))
  const ann = [{ place: 1, players: ['ann'] }]
  assert.equal(at(2, 1, ann), 'ann wins — now for 2nd place, round 1 of 3')
  assert.equal(at(2, 2, ann), 'Playing for 2nd place, round 2 of 3')
  assert.equal(at(3, 1, [{ place: 2, players: ['bob'] }]), 'bob is 2nd — now for 3rd place, round 1 of 3')
  assert.equal(at(3, 1, [...ann, { place: 2, players: ['bob'] }]),
    'ann wins, bob is 2nd — now for 3rd place, round 1 of 3')
  assert.equal(at(3, 1, [{ place: 1, players: ['ann', 'cat'] }], { winners: ['ann', 'cat'] }),
    'ann and cat share the win — now for 3rd place, round 1 of 3')
  // the win is settled, and the round it fell in is still played out
  assert.equal(at(2, 0, ann), 'ann wins — bob still throws, then 2nd place')
})

test('the player who has just won or taken a place is told to pull the darts', () => {
  const on = { current: 0, current_player: 'ann' }
  assert.equal(catchUpMsg(placeState({ ...on, playing_for: { place: 2, round: 0, rounds: 3, pull: true,
    decided: [{ place: 1, players: ['ann'] }] } })), 'ann wins — pull the darts, then 2nd place')
})

test('in a place round the line says what the others need for that place', () => {
  const line = (cat: number, chance = true) => catchUpMsg(placeState({ current: 2, current_player: 'cat',
    counted: [6, 9, cat, 6], playing_for: { place: 2, round: 1, rounds: 3, decided: [] },
    catch_up_by: { player: 'bob', darts: 9, chance } }))
  assert.equal(line(6), 'bob finished (9) — cat can be 2nd in ≤2 or tie in 3')
  assert.equal(line(7), 'bob finished (9) — cat can be 2nd in 1 or tie in 2')
  assert.equal(line(8), 'bob finished (9) — cat can tie in 1 dart')
  assert.equal(line(6, false), 'bob finished (9) — cat still throws this round')
})

test('a skipped or bust turn counts as three darts in the line too', () => {
  assert.equal(catchUpMsg({ game: 'party501', is_over: false, current: 1, current_player: 'bob',
    darts: [6, 3], counted: [9, 6], catch_up_by: { player: 'ann', darts: 9, chance: true } }),
  'ann finished (9) — bob can win in ≤2 or tie in 3')
})

test('a place is written as people say it, and an open player shows the points left', () => {
  assert.deepEqual([1, 2, 3, 4].map(placeLabel), ['1st place', '2nd place', '3rd place', '4th place'])
  assert.equal(rankFigure({ metric: 9 }), '9')
  assert.equal(rankFigure({ metric: 9, left: 40 }), '40 left')
  assert.equal(rankFigure({ metric: 9, left: 0 }), '0 left')
  assert.equal(rankFigure({ metric: 9, left: 49, sits_out: true }), '49 left, sat out')
})

test('catchUpMsg explains who finished and how many darts the chaser has to win or tie', () => {
  assert.equal(catchUpMsg({ is_over: false }), '')
  assert.equal(catchUpMsg({ is_over: true, catch_up_by: { player: 'Don', darts: 39 } }), '')
  // Finisher's own darts still standing before the pull
  assert.equal(
    catchUpMsg({ game: 'x01', is_over: false, current: 1, current_player: 'Don', darts: [39, 39, 36], catch_up_by: { player: 'Don', darts: 39 } }),
    'Don checked out (39 darts) — pull darts for catch-up round',
  )
  // Chaser starts catch-up visit: 3 darts to tie, <=2 to win
  assert.equal(
    catchUpMsg({ game: 'x01', is_over: false, current: 2, current_player: 'Nia', darts: [39, 39, 36], catch_up_by: { player: 'Don', darts: 39 } }),
    'Don finished (39) — Nia can win in ≤2 or tie in 3',
  )
  // After 1st dart misses: 1 to win, 2 to tie
  assert.equal(
    catchUpMsg({ game: 'x01', is_over: false, current: 2, current_player: 'Nia', darts: [39, 39, 37], catch_up_by: { player: 'Don', darts: 39 } }),
    'Don finished (39) — Nia can win in 1 or tie in 2',
  )
  // After 2nd dart misses: 1 dart to tie
  assert.equal(
    catchUpMsg({ game: 'x01', is_over: false, current: 2, current_player: 'Nia', darts: [39, 39, 38], catch_up_by: { player: 'Don', darts: 39 } }),
    'Don finished (39) — Nia can tie in 1 dart',
  )
  // Chaser already past leader's dart count (playing out final visit)
  assert.equal(
    catchUpMsg({ game: 'x01', is_over: false, current: 2, current_player: 'Nia', darts: [39, 39, 39], catch_up_by: { player: 'Don', darts: 39 } }),
    'Catch-up round · Don won (39 darts) — Nia plays out final visit',
  )
})

test('the result of a Party 501 says what was played', () => {
  const said = (over: object, ...each: object[]) =>
    recapHeading('party501', { game: 'party501', multiplayer: true, winner: 'ann', standings: [{ player: 'ann' }], per_player: each, ...over }).sub
  const p = { start: 301, out: 'double', double_in: false }
  assert.equal(said({}, p, p, p), 'Party 501 · 301 · double-out')
  assert.equal(said({}, { ...p, double_in: true }, { ...p, double_in: true }), 'Party 501 · 301 · double in · double-out')
  assert.equal(said({}, p, { ...p, start: 501 }), 'Party 501 · own rules per player')
})

test('a won match reads the winner’s legs first, whichever seat they had', () => {
  const m = { game: 'match501', players: ['ann', 'bob'], winner: 'bob', legs: [1, 2] }
  assert.equal(recapHeading('match501', m).title, '🏆 bob wins 2–1!')
  assert.equal(recapHeading('match501', { ...m, players: null, teams: [['ann', 'cat'], ['bob', 'dan']], winner_team: 1 }).title,
    '🏆 bob + dan wins 2–1!')
})
