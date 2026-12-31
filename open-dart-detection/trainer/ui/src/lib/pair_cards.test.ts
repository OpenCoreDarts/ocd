import test from 'node:test'
import assert from 'node:assert/strict'
import { cardNames, isPairGame, pairCards } from './pair_cards.ts'
import { catchUpMsg, recapHeading } from './labels.ts'
import { successCard } from './success_moment.ts'

const teams = [['Ann', 'Dan'], ['Bob', 'Eve'], ['Cat', 'Kim']]
const one = (score: number, darts = 0) => ({ score, darts, start: 301, out: 'double' })
const state = (over = {}) => ({
  game: 'party501', multiplayer: true, is_over: false, teams, players: ['Ann', 'Bob', 'Cat', 'Dan', 'Eve', 'Kim'],
  per_team: [one(40), one(301), one(80)], current: 4, current_player: 'Eve', up_next: 5, counted: [9, 9, 6], ...over,
})

test('the cards of a game in pairs are the pairs, and the seats are cards', () => {
  const c = pairCards(state()) as any
  assert.deepEqual(c.players, ['Ann + Dan', 'Bob + Eve', 'Cat + Kim'])
  assert.deepEqual([c.current, c.up_next, c.current_player], [1, 2, 'Eve'])
  assert.equal(c.per_player[0].score, 40)
  assert.equal(pairCards(c), c, 'read twice it stays the same')
})

test('every other game comes back as it is', () => {
  for (const s of [null, undefined, { game: 'party501', players: ['Ann'], per_player: [] },
    { game: 'x01', teams: teams.slice(0, 2), per_team: [], players: ['Ann', 'Bob', 'Dan', 'Eve'] }]) {
    assert.equal(pairCards(s as any), s)
    assert.equal(isPairGame(s as any), false)
  }
  assert.deepEqual(cardNames({ game: 'x01', players: ['Ann', 'Bob'] }), ['Ann', 'Bob'])
})

test('the lines about the game name the pair that finished and the person who throws', () => {
  const by = (over = {}) => catchUpMsg(state({ catch_up_by: { player: 'Ann + Dan', darts: 11 }, ...over }))
  assert.equal(by(), 'Ann + Dan finished (11) — Eve can win in 1 or tie in 2')
  assert.equal(by({ current: 3, current_player: 'Dan' }), 'Ann + Dan checked out (11 darts) — pull darts for catch-up round')
})

test('the result names the winning pair, also two pairs of two and a shared win', () => {
  const over = { is_over: true, winner: 'Ann + Dan', winner_team: 0 }
  assert.equal(recapHeading('party501', state(over)).title, '🏆 Ann + Dan wins!')
  const two = state({ ...over, teams: teams.slice(0, 2), per_team: [one(0), one(20)], winner_team: undefined,
    winners: ['Ann + Dan', 'Bob + Eve'] })
  assert.equal(recapHeading('party501', two).title, '🏆 Ann + Dan and Bob + Eve share the win!')
})

test('the winner moment lights the card of the pair', () => {
  assert.equal(successCard(state(), state({ is_over: true, winner: 'Bob + Eve', winner_team: 1 })), 1)
  assert.equal(successCard(state({ current: 5 }), state()), 2)
})
