import test from 'node:test'
import assert from 'node:assert/strict'
import { allOpts, settle, shown, shownChoices } from './setup_schema.ts'
import type { Ctx, SegOpt, Values } from './setup_schema.ts'
import {
  PARTY_VALUES, PLAYOFFS, TOURNAMENT, legsLabel, partyName, planOf, playoffSizes, rulesText,
  seatRules, starterFor, tournamentBody, tournamentValues, playoffsOf,
} from './tournament_setup.ts'

const ctx = (over: Values = {}, n = 6): Ctx => ({ n, values: { ...tournamentValues('bulloff_nearest'), ...over } })
const ids = (c: Ctx) => shown(allOpts(TOURNAMENT), c).map((o) => o.id)
const opt = (id: string) => allOpts(TOURNAMENT).find((o) => o.id === id)!
const why = (c: Ctx) => { const o = opt('ranked'); return [o.enabled!(c), o.note!(c)] }

test('a new tournament opens as it always did: knockout, best of 3, 501 double out, ranked', () => {
  const v = tournamentValues('random')
  assert.deepEqual(v, { format: 'single_elim', target_games: 3, start: 501, finish: 'double', best_of: 3,
    final_of: 0, starter: 'random', handicap: false, ranked: true })
  assert.deepEqual(tournamentBody('Friday', ctx(v)), { name: 'Friday', format: 'single_elim', start: 501,
    out: 'double', legs_to_win: 2, ranked: true, starter_mode: 'random', handicap: false })
})

test('a party from Play: an open pool of single legs with a bull-off, nobody ranked', () => {
  const c = ctx(PARTY_VALUES)
  const body = tournamentBody('Party', c, ['Ann', 'Bob', 'Cat', 'Dan'])
  assert.deepEqual(body, { name: 'Party', format: 'open_pool', start: 501, out: 'double', legs_to_win: 1,
    ranked: false, starter_mode: 'bulloff_nearest', handicap: false, target_games: 3,
    entrants: [{ name: 'Ann' }, { name: 'Bob' }, { name: 'Cat' }, { name: 'Dan' }] })
  assert.match(partyName(new Date(2026, 11, 28)), /^Party 28 Dec$/)
})

test('games each belongs to the open pool, a longer final to the knockouts', () => {
  assert.ok(ids(ctx({ format: 'open_pool' })).includes('target_games'))
  assert.ok(!ids(ctx({ format: 'open_pool' })).includes('final_of'))
  assert.ok(!ids(ctx({ format: 'round_robin' })).includes('final_of'))
  for (const f of ['single_elim', 'double_elim']) {
    assert.ok(ids(ctx({ format: f })).includes('final_of'))
    assert.ok(!ids(ctx({ format: f })).includes('target_games'))
  }
  const final = opt('final_of') as SegOpt
  assert.deepEqual(shownChoices(final, ctx({ best_of: 3 })).map((c) => c.v), [0, 5, 7])
  assert.ok(!ids(ctx({ best_of: 7 })).includes('final_of'), 'nothing is longer than best of 7')
  // matches made longer than the final: the final is as long as they are again
  assert.equal(settle(TOURNAMENT, ctx({ best_of: 5, final_of: 5 })).final_of, 0)
  assert.equal(tournamentBody('x', ctx({ final_of: 5 })).final_legs_to_win, 3)
  assert.equal(tournamentBody('x', ctx({ format: 'round_robin', final_of: 5 })).final_legs_to_win, undefined)
  // "All" sends no number of games
  assert.equal(tournamentBody('x', ctx({ format: 'open_pool', target_games: 0 })).target_games, undefined)
})

test('Ranked is locked with its reason, and never sent, for a game the ranking does not know', () => {
  assert.equal(why(ctx())[0], true)
  assert.deepEqual(why(ctx({ start: 301 })), [false, 'Ranked is 501 with double out.'])
  assert.deepEqual(why(ctx({ finish: 'straight' })), [false, 'Ranked is 501 with double out.'])
  assert.deepEqual(why(ctx({ handicap: true })), [false, 'Ranked is played without handicap.'])
  assert.deepEqual(why(ctx({ best_of: 1 })), [false, 'Ranked needs best of 3 or longer.'])
  assert.equal(why(ctx({ best_of: 1, final_of: 3 }))[0], true, 'the final can still be ranked')
  assert.equal(why(ctx({ format: 'round_robin', best_of: 1, final_of: 3 }))[0], false)
  assert.equal(tournamentBody('x', ctx({ start: 170 })).ranked, false)
})

test('one leg is thrown for with a bull-off until somebody picks who starts', () => {
  assert.equal(starterFor(1, 'off', null), 'bulloff_nearest')
  assert.equal(starterFor(2, 'off', null), 'off')
  assert.equal(starterFor(1, 'off', 'random'), 'random')
})

test('handicap gives each player in the list their own start and finish', () => {
  const c: Ctx = { ...ctx({ ...PARTY_VALUES, handicap: true, start: 501 }, 3),
    seats: { start: [301, undefined, 170], double_out: ['off', undefined, 'on'] } }
  assert.deepEqual(seatRules(c), [{ start: 301, out: 'straight' }, { start: 501, out: 'double' }, { start: 170, out: 'double' }])
  assert.deepEqual(tournamentBody('x', c, ['Ann', 'Bob', 'Cat']).entrants, [
    { name: 'Ann', start: 301, out: 'straight' }, { name: 'Bob' }, { name: 'Cat', start: 170 }])
  // off: the answers are kept on the screen and not sent
  const off: Ctx = { ...c, values: { ...c.values, handicap: false } }
  assert.deepEqual(tournamentBody('x', off, ['Ann', 'Bob', 'Cat']).entrants, [{ name: 'Ann' }, { name: 'Bob' }, { name: 'Cat' }])
})

test('the time estimate plans what would be sent', () => {
  assert.deepEqual(planOf(ctx({ final_of: 5 }), false), { format: 'single_elim', players: 6, legs_to_win: 2,
    final_legs_to_win: 3, start: 501, out: 'double', starter_mode: 'bulloff_nearest', target_games: null,
    handicap: false, seats: undefined })
  const c: Ctx = { ...ctx({ ...PARTY_VALUES, handicap: true }, 2), seats: { start: [301, 501] } }
  assert.equal(planOf(c, true).seats!.length, 2)
  assert.equal(planOf(c, false).seats, undefined, 'nobody is in yet: a usual mix')
  assert.equal(planOf(c, true).target_games, 3)
})

test('playoffs offer the sizes there are players for', () => {
  assert.deepEqual(playoffSizes(3, 1), [0, 2])
  assert.deepEqual(playoffSizes(5, 4), [0, 2, 4])
  assert.deepEqual(playoffSizes(8, 4), [0, 2, 4, 8])
  assert.deepEqual(playoffSizes(6, 0), [2, 4], 'nobody leads before a match')
  const c = (size: number, n = 8, more: Values = {}): Ctx =>
    ({ n, values: { size, bronze: false, best_of: 3, final_of: 0, ...more } })
  const has = (x: Ctx) => shown(allOpts(PLAYOFFS), x).map((o) => o.id)
  assert.deepEqual(has(c(0)), ['size'])
  assert.deepEqual(has(c(2)), ['size', 'best_of'])
  assert.deepEqual(has(c(4)), ['size', 'bronze', 'best_of', 'final_of'])
  assert.equal(settle(PLAYOFFS, c(8, 5)).size, 2)
  assert.deepEqual(playoffsOf(c(4, 8, { bronze: true, final_of: 5 })), { size: 4, legs_to_win: 2, final_legs_to_win: 3, bronze: true })
  assert.deepEqual(playoffsOf(c(2, 8, { bronze: true, final_of: 5 })), { size: 2, legs_to_win: 2, bronze: false })
  assert.deepEqual(playoffsOf(c(0)), { size: 0, legs_to_win: 1, bronze: false })
})

test('rules read as words', () => {
  assert.equal(rulesText(501, 'double'), '501 double out')
  assert.equal(rulesText(301, 'straight'), '301 straight out')
  assert.equal(legsLabel(1), 'best of 1')
  assert.equal(legsLabel(3), 'best of 5')
  assert.equal(legsLabel(null), '')
})
