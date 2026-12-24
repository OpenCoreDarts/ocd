// The Targets block on the result of a target drill.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { resultTargets } from './result_targets.ts'

const block = {
  key: 'around_the_clock:doubles', games: 12,
  caption: 'Weakest first, from your last 12 games of this drill, this one included.',
  rows: [
    { target: 'D8', hit: { v: '0%', sub: '0/15', tone: null }, miss: { v: '6.0 mm', sub: '15 measured', tone: null },
      go: { v: 'in 0% · out 100% · wrong 0%', sub: 'of 15', tone: null } },
    { target: 'D5', hit: { v: '27%', sub: '4/15', tone: null }, miss: { v: null, sub: '9 measured', tone: null },
      go: { v: null, sub: 'of 9', tone: null } },
  ],
}

test('every row has the target, the hit rate, the miss and where the misses go, each with its count', () => {
  const got = resultTargets(block, false, false)
  assert.ok(got)
  assert.equal(got.key, 'around_the_clock:doubles')
  const rows = got.html.split('data-target=').slice(1)
  assert.equal(rows.length, 2)
  assert.match(rows[0], /^"D8"/)
  assert.match(rows[0], />0%<\/span><span class="block text-xs text-ink-faint">0\/15</)
  assert.match(rows[0], />6\.0 mm<\/span><span class="block text-xs text-ink-faint">15 measured</)
  assert.match(rows[0], />in 0% · out 100% · wrong 0%<\/span><span class="block text-xs text-ink-faint">of 15</)
  assert.match(got.html, /Weakest first, from your last 12 games of this drill, this one included\./)
})

test('a figure without enough darts is a dash with its count', () => {
  const row = resultTargets(block, false, false)!.html.split('data-target="D5"')[1]
  assert.match(row, />—<\/span><span class="block text-xs text-ink-faint">9 measured</)
  assert.doesNotMatch(row, /mm</)
})

test('no block from the board, or a block without rows, shows nothing', () => {
  assert.equal(resultTargets(null, false, false), null)
  assert.equal(resultTargets(undefined, false, false), null)
  assert.equal(resultTargets({ ...block, rows: [] }, false, false), null)
  assert.equal(resultTargets({ ...block, key: '' }, false, false), null)
})

test('the hosted page and a board held by an online match show no targets block', () => {
  assert.equal(resultTargets(block, false, true), null)
  assert.equal(resultTargets(block, true, false), null)
})

test('what the board sends is escaped', () => {
  const evil = { ...block, rows: [{ ...block.rows[0], target: '<b>x' }] }
  assert.doesNotMatch(resultTargets(evil, false, false)!.html, /<b>x/)
})
