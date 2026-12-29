import { test } from 'node:test'
import assert from 'node:assert/strict'
import { estimatePlayoffs, estimateText, estimateTournament, longNote, matchCount, type Pace, type Plan } from './tournament_time.ts'

const PACE: Pace = { leg_501_do_avg_min: 8, leg_501_do_slow_min: 10, gap_avg_min: 1.5, gap_max_min: 2.5 }
const plan = (over: Partial<Plan> = {}): Plan => ({
  format: 'open_pool', players: 8, legs_to_win: 1, start: 501, out: 'double', starter_mode: 'off', target_games: 3, ...over,
})
const near = (got: number | undefined, want: number) => assert.ok(Math.abs((got ?? NaN) - want) < 1e-9, got + ' is not ' + want)

test('how many matches each format plays', () => {
  const at = (format: string, n: number, target: number | null = null) => matchCount(format, n, target)
  assert.deepEqual([4, 6, 8, 10].map((n) => at('single_elim', n)), [[3, 3], [5, 5], [7, 7], [9, 9]])
  assert.deepEqual([4, 6, 8, 10].map((n) => at('double_elim', n)), [[6, 7], [10, 11], [14, 15], [18, 19]])
  assert.deepEqual([4, 6, 8, 10].map((n) => at('round_robin', n)), [[6, 6], [15, 15], [28, 28], [45, 45]])
  assert.deepEqual([4, 6, 8, 10].map((n) => at('open_pool', n, 3)), [[6, 6], [9, 9], [12, 12], [15, 15]])
  assert.deepEqual(at('open_pool', 5, 3), [8, 8])          // 7.5 games: somebody plays a fourth
  assert.deepEqual(at('open_pool', 4, 4), [6, 6])          // never more than everybody once
  assert.deepEqual(at('open_pool', 8, null), [28, 28])     // everybody against everybody
})

test('a best-of-1 pool is legs and walks, and a bull-off is half a minute', () => {
  const e = estimateTournament(plan(), PACE)
  assert.equal(e?.matches, 12)
  near(e?.avgMin, 12 * (8 + 1.5))
  near(e?.maxMin, 12 * (10 + 2.5))
  near(estimateTournament(plan({ starter_mode: 'bulloff_nearest' }), PACE)?.avgMin, 12 * (8 + 1.5 + 0.5))
  near(estimateTournament(plan({ starter_mode: 'random' }), PACE)?.avgMin, 12 * (8 + 1.5))
})

test('longer matches: what is usual, and every leg played', () => {
  const m = (legs_to_win: number) => estimateTournament(plan({ legs_to_win }), PACE)
  near(m(2)?.avgMin, 12 * (2.4 * 8 + 1.5)); near(m(2)?.maxMin, 12 * (3 * 10 + 2.5))
  near(m(3)?.avgMin, 12 * (4 * 8 + 1.5)); near(m(3)?.maxMin, 12 * (5 * 10 + 2.5))
  near(m(4)?.avgMin, 12 * (5.6 * 8 + 1.5)); near(m(4)?.maxMin, 12 * (7 * 10 + 2.5))
})

test('shorter games take less, and single out less again', () => {
  const leg = (over: Partial<Plan>) => (estimateTournament(plan(over), PACE)!.avgMin / 12 - 1.5) / 8
  near(leg({ start: 301 }), 0.72); near(leg({ start: 170 }), 0.52)
  near(leg({ out: 'straight' }), 0.75); near(leg({ start: 301, out: 'straight' }), 0.72 * 0.75)
})

test('own rules per player: the average of who is in, a guess while nobody is', () => {
  const leg = (over: Partial<Plan>) => (estimateTournament(plan(over), PACE)!.avgMin / 12 - 1.5) / 8
  near(leg({ handicap: true }), 0.85)
  near(leg({ handicap: true, seats: [{}, { start: 301 }, { out: 'straight' }, { start: 170, out: 'double' }] }),
    (1 + 0.72 + 0.75 + 0.52) / 4)
  near(leg({ handicap: false, seats: [{ start: 301 }] }), 1)       // the switch is off: nobody has own rules
})

test('a longer final counts once, in formats that have one', () => {
  const legs = (e: { avgMin: number; maxMin: number } | null, n: number) => [(e!.avgMin - n * 1.5) / 8]
  near(legs(estimateTournament(plan({ format: 'single_elim', final_legs_to_win: 3 }), PACE), 7)[0], 6 * 1 + 4)
  near(legs(estimateTournament(plan({ format: 'double_elim', final_legs_to_win: 3 }), PACE), 14)[0], 13 * 1 + 4)
  near(legs(estimateTournament(plan({ format: 'round_robin', final_legs_to_win: 3 }), PACE), 28)[0], 28)
  near(legs(estimateTournament(plan({ final_legs_to_win: 3 }), PACE), 12)[0], 12)
})

test('playoffs: the bracket, third place, and nothing for crowning the leader', () => {
  const p = plan({ legs_to_win: 1 })
  const at = (size: number, bronze = false) => estimatePlayoffs(p, { size, legs_to_win: 1, final_legs_to_win: 2, bronze }, PACE)
  assert.equal(at(0), null)
  assert.equal(at(2)?.matches, 1); near(at(2)?.avgMin, 2.4 * 8 + 1.5)
  assert.equal(at(4)?.matches, 3); near(at(4)?.avgMin, 2 * 9.5 + 2.4 * 8 + 1.5)
  assert.equal(at(4, true)?.matches, 4)
  assert.equal(at(8)?.matches, 7)
  assert.equal(at(2, true)?.matches, 1)                            // no third place in a lone final
})

test('nothing to say without two players or without a pace', () => {
  assert.equal(estimateTournament(plan({ players: 1 }), PACE), null)
  assert.equal(estimateTournament(plan(), null), null)
  assert.equal(estimateTournament(plan({ format: 'group_knockout' }), PACE), null)
})

test('the line rounds to five minutes and says hours in words', () => {
  const say = (matches: number, avgMin: number, maxMin: number) => estimateText({ matches, avgMin, maxMin })
  assert.equal(say(12, 134, 181), '12 matches · about 2 h 15 min, up to 3 h')
  assert.equal(say(1, 11, 13), '1 match · about 10 min, up to 15 min')
  assert.equal(say(3, 58, 60), '3 matches · about 1 h, up to 1 h')
  assert.equal(say(1, 1, 2), '1 match · about 5 min, up to 5 min')
})

test('a long evening is said once it is over three and a half hours', () => {
  assert.equal(longNote('round_robin', { matches: 28, avgMin: 210, maxMin: 300 }), '')
  assert.match(longNote('round_robin', { matches: 28, avgMin: 211, maxMin: 300 }), /open pool/i)
  assert.doesNotMatch(longNote('open_pool', { matches: 45, avgMin: 400, maxMin: 500 }), /open pool/i)
  assert.equal(longNote('round_robin', null), '')
})
