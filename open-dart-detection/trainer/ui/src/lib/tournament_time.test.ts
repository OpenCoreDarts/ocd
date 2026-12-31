import { test } from 'node:test'
import assert from 'node:assert/strict'
import { estimateFinals, estimatePlayoffs, estimateText, estimateTournament, longNote, matchCount, type Pace, type Plan } from './tournament_time.ts'

const PACE: Pace = { leg_501_do_avg_min: 8, leg_501_do_slow_min: 10, gap_avg_min: 1.5, gap_max_min: 2.5 }
const plan = (over: Partial<Plan> = {}): Plan => ({
  format: 'open_pool', players: 8, legs_to_win: 1, start: 501, out: 'double', starter_mode: 'off', target_games: 3, ...over,
})
/** `~` stands for the space a line never breaks at. */
const hard = (text: string) => text.replaceAll('~', '\u00a0')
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

test('Groups and finals: the groups, then a match for each place', () => {
  const at = (semis: boolean) => [6, 7, 8, 9, 10].map((n) => matchCount('groups_finals', n, null, semis)[0])
  assert.deepEqual(at(true), [11, 16, 20, 24, 29])
  assert.deepEqual(at(false), [9, 12, 16, 20, 25])
  assert.deepEqual(matchCount('groups_finals', 5, null), [0, 0])
  // its final can be longer, as a knockout's
  const e = estimateTournament(plan({ format: 'groups_finals', final_legs_to_win: 3 }), PACE)
  near((e!.avgMin - 20 * 1.5) / 8, 19 * 1 + 4)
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
  // a time never breaks over two lines
  assert.equal(say(12, 134, 181), hard('12 matches · about~2~h~15~min, up~to~3~h'))
  assert.equal(say(1, 11, 13), hard('1 match · about~10~min, up~to~15~min'))
  assert.equal(say(3, 58, 60), hard('3 matches · about~1~h, up~to~1~h'))
  assert.equal(say(1, 1, 2), hard('1 match · about~5~min, up~to~5~min'))
})

test('how long a player waits between two matches, from five players on', () => {
  const wait = (players: number, over: Partial<Plan> = {}) => estimateTournament(plan({ players, ...over }), PACE)?.waitMin
  near(wait(8), 3 * 9.5); near(wait(10), 4 * 9.5); near(wait(5), 1.5 * 9.5)
  assert.equal(wait(4), 0)                             // one match between: that is no wait to speak of
  near(wait(10, { format: 'round_robin' }), 4 * 9.5)
  const say = (waitMin: number) => estimateText({ matches: 12, avgMin: 134, maxMin: 181, waitMin })
  assert.equal(say(14.9), hard('12 matches · about~2~h~15~min, up~to~3~h'))
  assert.equal(say(34), hard('12 matches · about~2~h~15~min, up~to~3~h · about~35~min~wait between matches'))
})

test('a long wait is said when the evening itself is not long', () => {
  const e = (waitMin: number, avgMin = 200) => ({ matches: 12, avgMin, maxMin: 300, waitMin })
  const note = (over: Partial<Plan>, waitMin = 38) => longNote(plan(over), e(waitMin))
  assert.equal(note({}, 30), '')
  assert.equal(note({}), 'That is a long wait on one board. Shorter with 301, 170 or straight out.')
  assert.equal(note({ start: 301, legs_to_win: 2 }), 'That is a long wait on one board. Shorter with best of 1, 170 or straight out.')
  assert.equal(note({ start: 170, out: 'straight' }), 'That is a long wait on one board.')
  assert.match(longNote(plan(), e(38, 300)), /^That is a long evening/)
})

test('a long evening is said once it is over three and a half hours, with what makes it shorter', () => {
  const e = (avgMin: number) => ({ matches: 28, avgMin, maxMin: 600 })
  const note = (over: Partial<Plan>, avgMin = 300) => longNote(plan({ target_games: null, ...over }), e(avgMin))
  assert.equal(note({ format: 'round_robin' }, 210), '')
  assert.equal(longNote(plan({ format: 'round_robin' }), null), '')
  assert.equal(note({ format: 'round_robin', legs_to_win: 2 }),
    'That is a long evening on one board. Shorter with an open pool, best of 1, a lower start or straight out.')
  // never something that is chosen already
  assert.equal(note({ format: 'groups_finals', start: 301 }),
    'That is a long evening on one board. Shorter without semi-finals or with a lower start or straight out.')
  assert.equal(note({ format: 'groups_finals', start: 170, out: 'straight', semis: false }), 'That is a long evening on one board.')
  assert.equal(note({ format: 'open_pool', start: 170, out: 'straight' }), 'That is a long evening on one board. Shorter with fewer games each.')
  // fewer games each shorten no wait, the way a leg ends does both
  assert.equal(note({ format: 'open_pool', target_games: 2 }), 'That is a long evening on one board. Shorter with a lower start or straight out.')
})

test('the finals: the matches that are left, the last one can be longer', () => {
  const p = plan({ format: 'groups_finals', players: 8, legs_to_win: 1, final_legs_to_win: null })
  const at = (left: number, legs = 1, last: number | null = null) =>
    estimateFinals(p, { semis: true, legs_to_win: legs, final_legs_to_win: last }, left, PACE)
  assert.equal(at(0), null)
  assert.equal(estimateFinals(p, { semis: true, legs_to_win: 1 }, 8, null), null)
  assert.equal(at(8)?.matches, 8); near(at(8)?.avgMin, 8 * 9.5)
  near(at(8, 1, 2)?.avgMin, 7 * 9.5 + 2.4 * 8 + 1.5)
  near(at(4, 2)?.avgMin, 4 * (2.4 * 8 + 1.5))
})

test('doubles need half the matches of an open pool, and half the waiting', () => {
  assert.deepEqual([4, 8, 10, 16].map((n) => matchCount('open_doubles', n, 3)), [[3, 3], [6, 6], [8, 8], [12, 12]])
  assert.deepEqual(matchCount('open_doubles', 3, 3), [0, 0])
  const at = (format: string) => estimateTournament(plan({ format, players: 10 }), PACE)!
  assert.ok(at('open_doubles').waitMin! < at('open_pool').waitMin! / 2)
  assert.equal(estimatePlayoffs(plan({ format: 'open_doubles' }), { size: 4, legs_to_win: 2, bronze: false }, PACE)!.matches, 1)
})
