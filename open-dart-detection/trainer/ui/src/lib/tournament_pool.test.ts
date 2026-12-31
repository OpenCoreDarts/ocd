import test from 'node:test'
import assert from 'node:assert/strict'
import {
  averageNote, awayPlaysOn, cutTie, entrantName, friendlyWhy, gamesNote, gamesPlayed, hereNow, noPairsText, openPairs, pairsLine, playedLines, poolDoneText,
  poolMeta, seedsWith, tieText, type Pool, type Row,
} from './tournament_pool.ts'

const slot = (a: string, b: string) => ({ slot_id: a + b, a, b, legs_to_win: 1 })
const SLOTS = [slot('a', 'b'), slot('c', 'd'), slot('a', 'c'), slot('b', 'd')]
const pool = (over: Partial<Pool> = {}): Pool => ({
  format: 'open_pool', cfg: { start: 501, out: 'double', legs_to_win: 1, target_games: 3 },
  entrants: { a: { name: 'Ann' }, b: { name: 'Bob' }, c: { name: 'Cat' }, d: { name: 'Dan', retired: true } },
  engine: { phase: 'pool', results: { x: { winner: 'a', legs: [1, 0] }, y: { winner: 'a', legs: [1, 0] } } },
  standings: [{ entrant: 'a', played: 2 }, { entrant: 'b', played: 1 }, { entrant: 'c', played: 1 }, { entrant: 'd', played: 0, left: true }],
  ...over,
})

test('nobody tapped: every open match, the suggested one first', () => {
  assert.deepEqual(openPairs(SLOTS, []), SLOTS)
})
test('one tapped: that player against everybody still open', () => {
  assert.deepEqual(openPairs(SLOTS, ['a']).map((s) => s.slot_id), ['ab', 'ac'])
})
test('two or more tapped: only matches among them', () => {
  assert.deepEqual(openPairs(SLOTS, ['a', 'b', 'c']).map((s) => s.slot_id), ['ab', 'ac'])
  assert.deepEqual(openPairs(SLOTS, ['b', 'c']), [])
})
test('an empty answer says why and what to do', () => {
  assert.equal(noPairsText(pool(), ['a']), 'Ann has played everybody here.')
  assert.equal(noPairsText(pool(), ['b', 'c']), 'They have already played each other. Tap another player, or clear.')
  assert.equal(noPairsText(pool(), []), 'Everybody has played everybody.')
  const e = pool().entrants
  const alone = pool({ entrants: { ...e, a: { ...e.a, retired: true }, c: { ...e.c, retired: true } } })
  assert.equal(noPairsText(alone, []), 'Bob is the only one still here.')
})
test('whoever is away is not here, and an empty answer names them', () => {
  const away = (...ids: string[]) => pool({ engine: { phase: 'pool', results: {}, away: ids } })
  assert.deepEqual(hereNow(away('b')), ['a', 'c'], 'Dan left for good')
  assert.equal(gamesNote(away('b'), { entrant: 'b', qualified: false, played: 1 }), 'away')
  assert.equal(noPairsText(away('b'), []), 'Everybody here has played everybody else here. Bob is away.')
  assert.equal(noPairsText(away('b', 'c'), []), 'Ann is the only one still here. Bob and Cat are away.')
  assert.equal(noPairsText(away('b'), ['a']), 'Ann has played everybody here. Bob is away.')
  assert.equal(noPairsText(away('a', 'b', 'c'), []), 'Everybody is away.')
})
test('with a handicap the average is shown with its start, where the board says it decided', () => {
  const rows: Row[] = [{ entrant: 'a', avg: 30, by_start: true }, { entrant: 'b', avg: 40, by_start: true }, { entrant: 'c', avg: 50 }]
  const t = pool({ standings: rows, cfg: { start: 501, handicap: true }, entrants: { ...pool().entrants, a: { name: 'Ann', start: 301 } } })
  assert.deepEqual(rows.map((_r, i) => averageNote(t, i)), ['average 30.0 from 301', 'average 40.0 from 501', ''])
})
test('the line under the name says the rules and how many are played', () => {
  assert.equal(poolMeta(pool()), 'Open pool · 501 double out · best of 1 · 2 played')
  assert.equal(poolMeta(pool({ cfg: { start: 301, out: 'straight', legs_to_win: 2, handicap: true } })),
    'Open pool · 301 straight out · best of 3 · handicap · 2 played')
})
test('games played per player come from the table', () => {
  assert.deepEqual(gamesPlayed(pool()), { a: 2, b: 1, c: 1, d: 0 })
})
test('the games everybody was meant to play are done when nobody still here has fewer', () => {
  assert.equal(poolDoneText(pool()), '')
  const all = (n: number) => [{ entrant: 'a', played: n }, { entrant: 'b', played: n }, { entrant: 'd', played: 0, left: true }]
  assert.equal(poolDoneText(pool({ standings: all(3) })), 'Everybody has played 3 games. Play on, or start the playoffs.')
  assert.equal(poolDoneText(pool({ standings: all(3), cfg: { target_games: null } })), '')
})
test('with an odd number somebody is still one match short: the page says who', () => {
  const at = (a: number, b: number, c: number) => poolDoneText(pool({ standings: [
    { entrant: 'a', played: a }, { entrant: 'b', played: b }, { entrant: 'c', played: c }, { entrant: 'd', played: 0, left: true }] }))
  assert.equal(at(3, 3, 2), 'Cat still needs a match for 3 games each.')
  assert.equal(at(3, 2, 1), 'Bob and Cat still need a match for 3 games each.')
  assert.equal(at(4, 3, 2), 'Cat still needs a match for 3 games each.')
  assert.equal(at(2, 2, 2), '', 'nobody is there yet: that is just the evening')
  const many = ['a', 'b', 'c', 'e'].map((entrant, i) => ({ entrant, played: i ? 2 : 3 }))
  assert.equal(poolDoneText(pool({ standings: many })), '', 'three short: still in the middle of it')
})
test('few games are said with the number the board counts from', () => {
  const at = (need: number | undefined, r: Partial<Row>) =>
    gamesNote(pool({ engine: { phase: 'pool', results: {}, need } }), { entrant: 'a', qualified: false, played: 1, ...r })
  assert.equal(at(3, { played: 2 }), 'fewer than 3 games')
  assert.equal(at(2, {}), 'fewer than 2 games')
  assert.equal(at(undefined, {}), 'fewer than 2 games', 'an older board counts from two')
  assert.equal(at(3, { played: 0 }), 'no game yet')
  assert.equal(at(2, { qualified: true, played: 2 }), '')
  assert.equal(at(2, { left: true }), 'left')
})
test('the average is shown where the numbers of the table are the same', () => {
  const row = (entrant: string, avg: number | undefined, wins = 2): Row => ({ entrant, wins, losses: 1, played: 3, leg_diff: 1, avg })
  const at = (rows: Row[], cfg = {}) => rows.map((_r, i) => averageNote(pool({ standings: rows, cfg }), i))
  assert.deepEqual(at([row('a', 50.2), row('b', 41), row('c', 60, 1)]), ['average 50.2', 'average 41.0', ''])
  assert.deepEqual(at([row('a', 41), row('b', 50)]), ['', ''], 'their own match decided, not the average')
  assert.deepEqual(at([row('a', undefined), row('b', 50)]), ['', ''])
  assert.deepEqual(at([row('a', 50), row('b', 41)], { handicap: true }), ['', ''])
})
test('level where the playoffs cut: who, for which place, and the match that would settle it', () => {
  const ids = ['a', 'b', 'c', 'e']
  const t = (level: number[][] | undefined) => pool({
    entrants: { a: { name: 'Ann' }, b: { name: 'Bob' }, c: { name: 'Cat' }, e: { name: 'Eve' } },
    engine: { phase: 'pool', results: {}, level }, standings: ids.map((entrant) => ({ entrant, played: 2 })) })
  const at = (level: number[][] | undefined, size: number) => cutTie(t(level), SLOTS, size)
  assert.equal(at([[0, 1]], 2), null, 'both are in')
  assert.equal(at([[2, 3]], 2), null, 'both are out')
  assert.equal(at(undefined, 2), null, 'an older board does not say')
  const two = at([[1, 2]], 2)!
  assert.deepEqual([two.players, two.places, two.slot], [['b', 'c'], [2], undefined])
  assert.equal(tieText(t([]), two), 'Bob and Cat are level for 2nd.')
  const lead = at([[0, 1]], 0)!
  assert.deepEqual([lead.players, lead.places, lead.slot?.slot_id], [['a', 'b'], [1], 'ab'])
  assert.equal(tieText(t([]), lead), "Ann and Bob are level for 1st and haven't played each other.")
  const three = at([[1, 2, 3]], 3)!
  assert.deepEqual([three.players, three.places, three.slot?.slot_id], [['b', 'c', 'e'], [2, 3], undefined])
  assert.equal(tieText(t([]), three), 'Bob, Cat and Eve are level for 2nd and 3rd.')
})
test('a tap puts somebody level first, and the last of them out', () => {
  const tie = { players: ['b', 'c', 'e'], places: [2, 3] }
  assert.deepEqual(seedsWith(['a', 'b', 'c', 'e'], tie, 'e'), ['a', 'e', 'b', 'c'])
  assert.deepEqual(seedsWith(['a', 'e', 'b', 'c'], tie, 'e'), ['a', 'e', 'b', 'c'], 'stands first already')
  assert.deepEqual(seedsWith(['a', 'e', 'b', 'c'], tie, 'b'), ['a', 'b', 'e', 'c'], 'plays on already: the two change places')
  assert.deepEqual(seedsWith(['a', 'e', 'b', 'c'], tie, 'c'), ['a', 'c', 'e', 'b'])
})
test('a pair is two names, never an id', () => {
  assert.equal(pairsLine(pool(), SLOTS[0]), 'Ann vs Bob')
  assert.equal(entrantName(pool(), null), 'TBD')
  assert.equal(entrantName(pool(), 'zz'), '?')
  assert.equal(entrantName(pool(), 'd'), 'Dan (retired)')
})
test('a friendly match in a ranked tournament says why', () => {
  assert.equal(friendlyWhy('start'), 'ranked is 501')
  assert.equal(friendlyWhy('out'), 'ranked is double out')
  assert.equal(friendlyWhy('handicap'), 'handicap')
  assert.equal(friendlyWhy('legs'), 'one leg is never ranked')
  assert.equal(friendlyWhy(undefined), '')
})

// ── open doubles ─────────────────────────────────────────────────────────────────────────
const six = Object.fromEntries(['Ann', 'Bob', 'Cat', 'Dan', 'Eve', 'Sam'].map((name, i) => [String(i), { name }]))
const doubles = (over: Partial<Pool> = {}): Pool => ({ ...pool(), format: 'open_doubles', entrants: six, ...over })

test('a doubles match names both pairs, and one of two people stays as it is', () => {
  assert.equal(pairsLine(doubles(), { a: '0', a2: '3', b: '1', b2: '2' }), 'Ann + Dan vs Bob + Cat')
  assert.equal(pairsLine(doubles(), { a: '0', b: '1' }), 'Ann vs Bob')
})

test('doubles say why there is no match for those tapped', () => {
  assert.equal(noPairsText(doubles(), ['0', '1', '2', '3', '4']), 'Four play at a time. Tap somebody out.')
  const few = Object.fromEntries(Object.entries(six).map(([id, e], i) => [id, { ...e, retired: i > 2 }]))
  assert.equal(noPairsText(doubles({ entrants: few }), []), 'Doubles take four players. 3 are still here.')
})

test('nobody can play it out in doubles when they are level: they never meet alone', () => {
  const t = doubles({ standings: ['0', '1', '2', '3', '4'].map((entrant) => ({ entrant })),
    engine: { results: {}, level: [[3, 4]] } })
  const tie = cutTie(t, [{ slot_id: 'dbl-1-3.0-4.1', a: '3', a2: '0', b: '4', b2: '1', legs_to_win: 1 }], 4)
  assert.deepEqual(tie, { players: ['3', '4'], places: [4], slot: undefined })
  assert.equal(tieText(t, tie!), 'Dan and Eve are level for 4th.')
})

test('up to three are short in doubles when the others are done', () => {
  const rows = (played: number[]) => doubles({ standings: played.map((n, i) => ({ entrant: String(i), played: n })) })
  assert.equal(poolDoneText(rows([3, 3, 3, 3, 3, 3])), 'Everybody has played 3 games. Play on, or start the final.')
  assert.match(poolDoneText(rows([3, 3, 3, 2, 2, 2])), /^Dan, Eve and Sam still need a match/)
})

test('the playoffs say who is away and plays on all the same', () => {
  const t = pool({ engine: { phase: 'pool', results: { x: { winner: 'a', legs: [1, 0] } }, away: ['b', 'c'] } })
  assert.equal(awayPlaysOn(t, ['a', 'b']),
    'Bob is away and still plays on. Not coming back? Tap ← Back, then the name in the table: Leaves for good.')
  assert.match(awayPlaysOn(t, ['a', 'b', 'c']), /^Bob and Cat are away and still play on\. /)
  assert.equal(awayPlaysOn(t, ['a']), '')
  assert.equal(awayPlaysOn(pool(), ['a', 'b']), '', 'an older board knows nobody away')
})
test('level with somebody who is away: the tie says so, since no match can be offered', () => {
  const t = pool({ engine: { phase: 'pool', results: {}, away: ['c'] } })
  assert.equal(tieText(t, { players: ['b', 'c'], places: [2], slot: undefined }), 'Bob and Cat are level for 2nd. Cat is away.')
  assert.equal(tieText(t, { players: ['a', 'b'], places: [1], slot: undefined }), 'Ann and Bob are level for 1st.')
})

test('the played matches of a pool, the newest first; a bracket has no such list', () => {
  const entrants = { a: { name: 'Ann' }, b: { name: 'Bob' }, c: { name: 'Cat' }, d: { name: 'Dan' } }
  const order = ['a', 'b', 'c', 'd']
  const lines = (results?: Record<string, { winner: string; legs: number[] }>) =>
    playedLines({ entrants, order, engine: results ? { results } : null })
  assert.deepEqual(lines({ 'pool-0-1': { winner: 'b', legs: [2, 1] }, 'pool-2-3': { winner: 'c', legs: [2, 0] } }),
    ['Cat beat Dan 2–0', 'Bob beat Ann 2–1'])
  assert.deepEqual(lines({ 'dbl-1-0.3-1.2': { winner: 'c', legs: [1, 0] } }), ['Bob + Cat beat Ann + Dan 1–0'])
  assert.deepEqual(lines({ 'se-r0-m0': { winner: 'a', legs: [1, 0] } }), [])
  assert.deepEqual(lines(), [])
})
