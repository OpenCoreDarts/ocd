import { test } from 'node:test'
import assert from 'node:assert/strict'
import { catchUpMsg, gamesLabel, playedLabel, recapHeading } from './labels.ts'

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
  assert.equal(recapHeading('match501', m501).title, '🏆 Bob + Dan wins 1–2!')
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
