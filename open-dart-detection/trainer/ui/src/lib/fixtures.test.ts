import test from 'node:test'
import assert from 'node:assert/strict'
import { drawLine, fixturesHtml, gamesText, joined, shuffled, swapped, whereText } from './fixtures.ts'
import type { Fixtures, Look } from './fixtures.ts'

const NAMES: Record<string, string> = { a: 'Ann', b: 'Bob', c: 'Cat', d: 'Dan' }
const look = (over: Partial<Look> = {}): Look => ({ name: (id) => NAMES[id] || '?', ...over })
/** What a player reads, tags taken out. */
const text = (html: string): string => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim()

const GROUPS: Fixtures = {
  matches: 4, games: [1, 3], sections: [
    { title: 'Group A', kind: 'group', players: ['a', 'b'], rounds: [{ title: '', matches: [{ id: 'g0-m0', n: 1, a: 'a', b: 'b' }] }] },
    { title: 'Group B', kind: 'group', players: ['c', 'd'], rounds: [{ title: '', matches: [{ id: 'g1-m0', n: 2, a: 'c', b: 'd' }] }] },
    { title: 'Places 1–4', kind: 'bracket', rounds: [
      { title: 'Semi-finals', matches: [
        { id: 'p1-s0', n: 3, a: null, a_from: '1st A', b: null, b_from: '2nd B' },
        { id: 'p1-s1', n: 4, a: null, a_from: '1st B', b: null, b_from: '2nd A' }] },
      { title: '', matches: [
        { id: 'p1-m', n: 6, a: null, a_from: 'Winner of 3', b: null, b_from: 'Winner of 4', label: 'Final', legs: 2 },
        { id: 'p3-m', n: 5, a: null, a_from: 'Loser of 3', b: null, b_from: 'Loser of 4', label: 'Place 3' }] }] },
  ],
}
const CUP: Fixtures = {
  matches: 2, games: [1, 2], sections: [{ title: 'Knockout', kind: 'bracket', rounds: [
    { title: 'Semi-finals', matches: [{ id: 'se-r1-m0', a: 'a', note: 'bye' }, { id: 'se-r1-m1', n: 1, a: 'b', b: 'c' }] },
    { title: 'Final', matches: [{ id: 'se-r2-m0', n: 2, a: 'a', b: null, b_from: 'Winner of 1' }] }] }],
}

test('the line over the plan: players, matches, games each, time', () => {
  // a line breaks between these, never inside one
  const whole = (...parts: string[]) => parts.map((p) => p.replaceAll(' ', '\u00a0')).join(' · ')
  const e = { matches: 20, avgMin: 208, maxMin: 300 }
  assert.equal(drawLine(8, 20, [5, 5], e), whole('8 players', '20 matches', '5 games each', 'about 3 h 30 min'))
  assert.equal(drawLine(2, 1, [1, 1], null), whole('2 players', '1 match', '1 game each'))
  assert.equal(gamesText([4, 5]), '4–5 games each')
})

test('a plan before the start names the pairs and where the others come from', () => {
  const t = text(fixturesHtml(GROUPS, look()))
  for (const s of ['Group A', '1 Ann – Bob', 'Group B', '2 Cat – Dan', 'Places 1–4', 'Semi-finals', '1st A', '2nd B',
    'Match 3 1st A', 'Match 6 · Final · best of 3', 'Winner of 3', 'Match 5 · Place 3', 'Loser of 4']) assert.ok(t.includes(s), s + ' is missing in: ' + t)
})

test('every player is one key while the draw can still change, the tapped one marked', () => {
  const keys = (f: Fixtures, picked: string | null) => [...fixturesHtml(f, look({ keys: true, picked }))
    .matchAll(/data-swap="(\w)" aria-pressed="(\w+)"/g)].map((m) => m[1] + ' ' + m[2])
  assert.deepEqual(keys(GROUPS, 'c'), ['a false', 'b false', 'c true', 'd false'])   // the groups' lists, not every match
  assert.deepEqual(keys(CUP, null), ['a false', 'b false', 'c false'])               // a bracket has them in round 1 only
  assert.doesNotMatch(fixturesHtml(CUP, look()), /data-swap/)
})

test('results fill in: the legs, who won, a walkover, and what is on the board now', () => {
  const results = { 'g0-m0': { winner: 'b', legs: [2, 1] as [number, number] }, 'g1-m0': { winner: 'c', legs: [0, 0] as [number, number] } }
  const html = fixturesHtml(GROUPS, look({ results, live: 'p1-s0' }))
  const row = (id: string) => text(html.slice(html.indexOf('data-match="' + id)).split('data-match="')[1])
  assert.match(row('g0-m0'), /Ann – Bob 1–2/)                 // in the order of the names
  assert.match(html, /tp-won[^>]*>Bob</)
  assert.match(row('g1-m0'), /Cat – Dan walkover/)
  assert.match(row('p1-s0'), /on the board now/)
})

test('a match that is ready brings its own Start key', () => {
  const html = fixturesHtml(GROUPS, look({ start: (id) => id === 'g1-m0' ? '<button data-start="g1-m0">Start</button>' : '' }))
  assert.equal(html.match(/data-start/g)!.length, 1)
})

test('group tables take the place of the bare names', () => {
  const tables = [[{ entrant: 'b', rank: 1, wins: 1, losses: 0, leg_diff: 1 }, { entrant: 'a', rank: 2, wins: 0, losses: 1, leg_diff: -1 }], []]
  const t = text(fixturesHtml(GROUPS, look({ tables })))
  assert.ok(t.includes('1 Bob 1–0 +1 2 Ann 0–1 −1'), t)
})

test('a round that is called what its block is called says so once', () => {
  const f: Fixtures = { matches: 1, games: [1, 1], sections: [{ title: 'Final', kind: 'bracket',
    rounds: [{ title: 'Final', matches: [{ id: 'gf', n: 1, a: 'a', b: 'b' }] }] }] }
  assert.equal(text(fixturesHtml(f, look())), 'Final Match 1 Ann Bob')
})

test('a match for the place its block is named after says the place once', () => {
  const f: Fixtures = { matches: 1, games: [1, 1], sections: [{ title: 'Place 9', kind: 'places',
    rounds: [{ title: '', matches: [{ id: 'p9', n: 25, a: null, b: null, a_from: '5th A', b_from: '5th B', label: 'Place 9' }] }] }] }
  assert.equal(text(fixturesHtml(f, look())), 'Place 9 25 5th A – 5th B')
})

test('a bye is one player and the word, never an opponent', () => {
  const html = fixturesHtml(CUP, look())
  assert.ok(text(html).includes('Ann bye'))
  assert.doesNotMatch(html, /TBD|undefined|null/)
})

test('names are written, never run', () => {
  const html = fixturesHtml(CUP, look({ name: () => '<img src=x onerror=1>', keys: true }))
  assert.doesNotMatch(html, /<img/)
})

test('lines join two matches with the one they lead to, and semi-finals with the final and 3rd place', () => {
  const [cup] = CUP.sections, places = GROUPS.sections[2]
  assert.equal(joined(cup.rounds, 0), true)
  assert.equal(joined(cup.rounds, 1), false)                    // nothing comes after the final
  assert.equal(joined(places.rounds, 0), true)
  assert.equal(joined([cup.rounds[0], { title: '', matches: cup.rounds[0].matches }], 0), false)
})

test('Next up says which match of the plan it is', () => {
  assert.equal(whereText(GROUPS, 'g1-m0'), 'Match 2 of 4 · Group B')
  assert.equal(whereText(GROUPS, 'p1-m'), 'Match 6 of 4 · Final')
  assert.equal(whereText(CUP, 'se-r1-m1'), 'Match 1 of 2 · Semi-finals')
  assert.equal(whereText(CUP, 'nothing'), '')
})

test('Shuffle keeps everybody, and two tapped names change places', () => {
  const four = ['a', 'b', 'c', 'd']
  assert.deepEqual(swapped(four, 'a', 'd'), ['d', 'b', 'c', 'a'])
  assert.deepEqual([...shuffled(four)].sort(), four)
  assert.deepEqual(four, ['a', 'b', 'c', 'd'])
  const seen = new Set(Array.from({ length: 200 }, () => shuffled(four).join('')))
  assert.ok(seen.size > 12, 'only ' + seen.size + ' different draws')
})

test('a pair stands on one side of the line, and both of it win', () => {
  const name = (id: string) => ({ a: 'Ann', b: 'Bob', c: 'Cat', d: 'Dan' } as Record<string, string>)[id]
  const f: Fixtures = { matches: 1, games: [1, 1], sections: [{ title: 'Final', kind: 'pairs', rounds: [{ title: '',
    matches: [{ id: 'po-final', n: 1, a: 'a', a2: 'd', b: 'b', b2: 'c' }] }] }] }
  for (const winner of ['a', 'd']) {
    const html = fixturesHtml(f, { name, results: { 'po-final': { winner, legs: [2, 0] } } })
    assert.deepEqual([...html.matchAll(/tp-(won|lost)">(\w+)/g)].map((m) => m[2] + ' ' + m[1]), ['Ann won', 'Dan won', 'Bob lost', 'Cat lost'])
    assert.match(html, /2–0/)
  }
})
