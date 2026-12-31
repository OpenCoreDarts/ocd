import test from 'node:test'
import assert from 'node:assert/strict'
import { allOpts, settle, shown, shownChoices } from './setup_schema.ts'
import type { Ctx, SegOpt, Values } from './setup_schema.ts'
import {
  FINALS, PARTY_VALUES, PLAYOFFS, TOURNAMENT, finalsOf, finalsValues, legsLabel, partyName, planOf, playoffSizes,
  playoffsNote, playoffsOf, playoffsStart, rulesText, seatRules, startFor, starterFor, tournamentBody, tournamentValues,
} from './tournament_setup.ts'

const ctx = (over: Values = {}, n = 6): Ctx => ({ n, values: { ...tournamentValues('bulloff_nearest'), ...over } })
const ids = (c: Ctx) => shown(allOpts(TOURNAMENT), c).map((o) => o.id)
const opt = (id: string) => allOpts(TOURNAMENT).find((o) => o.id === id)!
const why = (c: Ctx) => { const o = opt('ranked'); return [o.enabled!(c), o.note!(c)] }

test('a new tournament opens as it always did: knockout, best of 3, 501 double out, ranked', () => {
  const v = tournamentValues('random')
  assert.deepEqual(v, { format: 'single_elim', target_games: 3, start: 501, finish: 'double', best_of: 3,
    final_of: 0, starter: 'random', handicap: false, ranked: true, semis: true })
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

test('Groups and finals is for 6 to 10 players, with a switch for the semi-finals', () => {
  const formats = (c: Ctx) => shownChoices(opt('format') as SegOpt, c).map((x) => x.v)
  for (const [n, there] of [[5, false], [6, true], [10, true], [11, false]] as const) {
    assert.equal(formats(ctx({}, n)).includes('groups_finals'), there, n + ' players')
  }
  assert.ok(formats(ctx({ unlisted: true }, 4)).includes('groups_finals'), 'nobody is in yet: it can still be chosen')
  assert.equal(settle(TOURNAMENT, ctx({ format: 'groups_finals' }, 5)).format, 'single_elim')
  const c = ctx({ format: 'groups_finals', best_of: 1 }, 8)
  assert.ok(ids(c).includes('semis') && ids(c).includes('final_of') && !ids(c).includes('target_games'))
  assert.ok(!ids(ctx()).includes('semis'))
  assert.equal(tournamentBody('x', c).semis, true)
  assert.equal(tournamentBody('x', ctx({ format: 'groups_finals', semis: false }, 8)).semis, false)
  assert.equal(tournamentBody('x', ctx({ format: 'groups_finals', final_of: 5 }, 8)).final_legs_to_win, 3)
  assert.equal(planOf(ctx({ format: 'groups_finals', semis: false }, 8), true).semis, false)
  assert.equal(why(ctx({ format: 'groups_finals', best_of: 1, final_of: 3 }, 8))[0], true, 'the final can be ranked')
})

test('where everybody plays many matches 301 is suggested until somebody picks a start', () => {
  assert.equal(startFor('groups_finals', 6, null), 301)
  assert.equal(startFor('open_pool', 7, null), 501)
  assert.equal(startFor('open_pool', 8, null), 301)
  assert.equal(startFor('open_pool', 12, 501), 501)
  assert.equal(startFor('open_pool', null, null), 501, 'nobody is in yet: a guess about the time changes no rule')
  assert.equal(startFor('groups_finals', null, null), 301)
  assert.equal(startFor('single_elim', 10, null), 501)
  assert.equal(startFor('single_elim', 8, 170), 170)
})

test('an open pool says what the playoffs add, as their step opens', () => {
  const pace = { leg_501_do_avg_min: 8, leg_501_do_slow_min: 10, gap_avg_min: 1.5, gap_max_min: 2.5 }
  const note = (over: Values, n = 6) => playoffsNote(planOf(ctx({ ...PARTY_VALUES, starter: 'off', ...over }, n), true), pace)
  assert.equal(note({}), 'Plus about\u00a01\u00a0h for Top 4 playoffs, best of 3.')         // 3 x (2.4 x 8 + 1.5) = 62
  assert.equal(note({ start: 170 }), 'Plus about\u00a035\u00a0min for Top 4 playoffs, best of 3.')
  assert.equal(note({}, 3), '')
  assert.equal(note({ format: 'round_robin' }), '')
  assert.equal(playoffsNote(planOf(ctx(PARTY_VALUES), true), null), '')
  assert.deepEqual([playoffsStart(3).size, playoffsStart(4).size, playoffsStart(9).size], [2, 4, 4])
  assert.equal(playoffsStart(1).size, 0, 'the last one here is crowned')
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
    handicap: false, semis: true, seats: undefined })
  const c: Ctx = { ...ctx({ ...PARTY_VALUES, handicap: true }, 2), seats: { start: [301, 501] } }
  assert.equal(planOf(c, true).seats!.length, 2)
  assert.equal(planOf(c, false).seats, undefined, 'nobody is in yet: a usual mix')
  assert.equal(planOf(c, true).target_games, 3)
})

test('playoffs offer the sizes there are players for', () => {
  const sizes = (n: number) => playoffSizes(n, 4)
  assert.deepEqual(sizes(1), [0])
  assert.deepEqual([2, 3, 4, 5, 6].map(sizes), [[0, 2], [0, 2, 3], [0, 2, 4], [0, 2, 4, 5], [0, 2, 4, 6]])
  assert.deepEqual([7, 8, 9, 16].map(sizes), [[0, 2, 4, 6, 7], [0, 2, 4, 6, 8], [0, 2, 4, 6, 8], [0, 2, 4, 6, 8]])
  assert.deepEqual(playoffSizes(6, 0), [2, 4, 6], 'nobody leads before a match')
  assert.deepEqual(playoffSizes(7, 4, false), [0, 2, 4], 'a board that only knows full brackets')
  assert.deepEqual(playoffSizes(8, 4, false), [0, 2, 4, 8])
  const c = (size: number, n = 8, more: Values = {}): Ctx =>
    ({ n, values: { size, any_size: true, bronze: false, best_of: 3, final_of: 0, ...more } })
  const has = (x: Ctx) => shown(allOpts(PLAYOFFS), x).map((o) => o.id)
  assert.deepEqual(has(c(0)), ['size'])
  assert.deepEqual(has(c(2)), ['size', 'best_of'])
  assert.deepEqual(has(c(3, 3)), ['size', 'best_of', 'final_of'])
  assert.deepEqual(has(c(4)), ['size', 'bronze', 'best_of', 'final_of'])
  assert.deepEqual(has(c(5, 5)), ['size', 'bronze', 'best_of', 'final_of'])
  assert.equal(settle(PLAYOFFS, c(8, 5)).size, 2)
  assert.deepEqual(playoffsOf(c(4, 8, { bronze: true, final_of: 5 })), { size: 4, legs_to_win: 2, final_legs_to_win: 3, bronze: true })
  assert.deepEqual(playoffsOf(c(2, 8, { bronze: true, final_of: 5 })), { size: 2, legs_to_win: 2, bronze: false })
  assert.deepEqual(playoffsOf(c(0)), { size: 0, legs_to_win: 1, bronze: false })
})

test('each size says how it is played and who rests first', () => {
  const size = allOpts(PLAYOFFS).find((o) => o.id === 'size') as SegOpt
  const at = (v: number, n = 8): Ctx => ({ n, values: { size: v, any_size: true, played: 3 } })
  assert.equal(size.note!(at(0)), 'No more matches: whoever leads the table wins.')
  assert.equal(size.note!(at(2)), 'The two best of the table play for the win.')
  assert.equal(size.note!(at(3, 3)), 'The first of the table goes straight to the final.')
  assert.equal(size.note!(at(4)), 'Two semi-finals, then the final.')
  assert.equal(size.note!(at(5, 5)), 'The first 3 of the table go straight to the semi-finals.')
  assert.equal(size.note!(at(6)), 'The first 2 of the table go straight to the semi-finals.')
  assert.equal(size.note!(at(7, 7)), 'The first of the table goes straight to the semi-finals.')
  assert.equal(size.note!(at(8)), 'Four quarter-finals, two semi-finals, then the final.')
  assert.deepEqual(shownChoices(size, at(4, 7)).map((x) => x.label), ['Crown the leader', 'Final', 'Top 4', 'Top 6', 'All 7'])
})

test('rules read as words', () => {
  assert.equal(rulesText(501, 'double'), '501 double out')
  assert.equal(rulesText(301, 'straight'), '301 straight out')
  assert.equal(legsLabel(1), 'best of 1')
  assert.equal(legsLabel(3), 'best of 5')
  assert.equal(legsLabel(null), '')
})

test('the finals open on what was planned, and send what is chosen', () => {
  const set = (semis: boolean, legs: number, last: number) =>
    finalsValues({ semis, finals: { legs_to_win: legs, final_legs_to_win: last } })
  assert.deepEqual(set(true, 1, 1), { semis: true, best_of: 1, final_of: 0 })
  assert.deepEqual(set(false, 2, 3), { semis: false, best_of: 3, final_of: 5 })
  const c = (values: Values): Ctx => ({ n: 8, values })
  assert.deepEqual(finalsOf(c(set(true, 1, 1))), { semis: true, legs_to_win: 1 })
  assert.deepEqual(finalsOf(c(set(false, 2, 3))), { semis: false, legs_to_win: 2, final_legs_to_win: 3 })
  // a final can only be longer: with longer matches it is as long as they are
  assert.deepEqual(finalsOf(c({ ...set(true, 1, 2), best_of: 5 })), { semis: true, legs_to_win: 3 })
  assert.deepEqual(finalsOf(c({ ...set(true, 1, 2), best_of: 7 })), { semis: true, legs_to_win: 4 })
})

test('without semi-finals only the two group winners can still win, and the card says so', () => {
  const semis = allOpts(FINALS).find((o) => o.id === 'semis')!
  const note = (on: boolean) => semis.note!({ n: 8, values: { semis: on, best_of: 1, final_of: 0 } })
  assert.match(note(false), /Only the two group winners can still win/)
  assert.doesNotMatch(note(true), /only the two/i)
})

// ── open doubles ─────────────────────────────────────────────────────────────────────────
test('Handicap left on before the change to doubles asks nobody for own rules, and sends none', () => {
  const names = ['Ann', 'Bob', 'Cat', 'Dan']
  const own = { start: [170], double_out: ['off'] }
  const c: Ctx = { ...ctx({ ...PARTY_VALUES, format: 'open_doubles', handicap: true }, 4), seats: own }
  assert.equal(TOURNAMENT.seat.some((o) => !o.when || o.when(c)), false, 'nothing per player is on the page')
  const body = tournamentBody('Party', c, names)
  assert.equal(body.handicap, false)
  assert.deepEqual(body.entrants, names.map((name) => ({ name })))
  const plan = planOf(c, true)
  assert.equal(plan.handicap, false)
  assert.equal(plan.seats, undefined)
  // back in an open pool, what was set for each player is still there
  const pool: Ctx = { ...c, values: { ...c.values, format: 'open_pool' } }
  assert.deepEqual(tournamentBody('Party', pool, names).entrants[0], { name: 'Ann', start: 170, out: 'straight' })
})

test('open doubles ask only what the board plays: no handicap, no ranked, no "All"', () => {
  const c = ctx({ format: 'open_doubles', handicap: true, ranked: true, target_games: 0, best_of: 3 }, 8)
  assert.ok(!ids(c).includes('handicap') && !ids(c).includes('ranked'))
  const body = tournamentBody('x', c, ['Ann', 'Bob', 'Cat', 'Dan'])
  assert.equal(body.handicap, false)
  assert.equal(body.ranked, false)
  assert.ok([2, 3, 4].includes(body.target_games))
})

test('open doubles are offered from four players on', () => {
  const offered = (n: number, values = {}) => {
    const c = ctx({ format: 'open_pool', ...values }, n)
    const o = TOURNAMENT.game.find((x) => x.id === 'format') as { choices: { v: unknown; when?: (c: unknown) => boolean }[] }
    return o.choices.filter((ch) => !ch.when || ch.when(c)).map((ch) => ch.v).includes('open_doubles')
  }
  assert.deepEqual([offered(3), offered(4), offered(16), offered(2, { unlisted: true })], [false, true, true, true])
})

test('open doubles end with one final of the top four, or the leader', () => {
  const values = { ...playoffsStart(8, true), played: 5, any_size: true }
  const c = { n: 8, values }
  const size = PLAYOFFS.game.find((x) => x.id === 'size') as { choices: { v: unknown; label: string; when?: (c: unknown) => boolean }[] }
  assert.deepEqual(size.choices.filter((ch) => ch.when!(c)).map((ch) => ch.label), ['Crown the leader', 'Final of the top 4'])
  assert.deepEqual(playoffsOf(c), { size: 4, legs_to_win: 2, bronze: false })
  assert.equal(playoffsStart(3, true).size, 0)
})
