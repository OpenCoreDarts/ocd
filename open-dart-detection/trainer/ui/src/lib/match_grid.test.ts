import { test } from 'node:test'
import assert from 'node:assert/strict'
import { bestSeats, matchGridHtml } from './match_grid.ts'

const P = [
  { name: 'a', avg: 60.1, n180: 1, fastest_leg: 15, leg_avgs: [58, 62] },
  { name: 'b', avg: 55.0, n180: 1, fastest_leg: 18, leg_avgs: [55] },
  { name: 'c', avg: 70.2, n180: 0, fastest_leg: null, leg_avgs: [70] },
]
const rows: [string, string, number][] = [['avg', '3-dart avg', 1], ['n180', '180s', 1], ['fastest_leg', 'fastest leg', -1]]
const fmt = (p: any, k: string) => (p[k] == null ? '–' : String(p[k]))

test('the best value is bold; a shared best is bold for each; everyone level is bold for none', () => {
  assert.deepEqual(bestSeats([60, 55, 70], 1), [2])
  assert.deepEqual(bestSeats([1, 1, 0], 1), [0, 1])
  assert.deepEqual(bestSeats([15, 18, null], -1), [0])
  assert.deepEqual(bestSeats([3, 3, 3], 1), [])
  assert.deepEqual(bestSeats([null, 4, null], 1), [])            // one value is no comparison
})

test('a three-player match has a column per player and no Elo row', () => {
  const html = matchGridHtml(P, rows, fmt, (p) => '<i>' + p.name + '</i>')
  assert.equal((html.match(/repeat\(3,/g) || []).length, rows.length + 2)   // names + rows + per leg
  for (const n of ['<i>a</i>', '<i>b</i>', '<i>c</i>']) assert.ok(html.includes(n))
  assert.ok(html.includes('font-bold">70.2'))
  assert.ok(html.includes('58 · 62'))
  assert.ok(!/Elo/.test(html))
})

test('names are escaped by the caller and values by the grid', () => {
  const html = matchGridHtml([{ name: 'x', avg: '<b>' }, { name: 'y', avg: 1 }, { name: 'z', avg: 2 }],
    [['avg', 'avg', 1]], (p: any, k: string) => String(p[k]), () => '')
  assert.ok(!html.includes('<b>'))
})
