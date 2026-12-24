import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { gameColorsFrom } from './game_colors.ts'

// Names, not hex: the rule compares strings, and raw colours live in theme.css / lib/colors.ts only.
const PALETTE = ['orange', 'lime', 'cyan', 'red', 'purple', 'white']

test('unpicked players keep their slot default when nothing collides', () => {
  assert.deepEqual(gameColorsFrom({}, PALETTE, ['a', 'b', 'c']), PALETTE.slice(0, 3))
})

test('a slot default steps past a color another player of the game picked', () => {
  const picked = { mina: 'orange' }                     // orange = seat 0's default
  assert.deepEqual(gameColorsFrom(picked, PALETTE, ['bob', 'mina']), ['lime', 'orange'])
  assert.deepEqual(gameColorsFrom(picked, PALETTE, ['mina', 'bob']), ['orange', 'lime'])
  assert.deepEqual(gameColorsFrom(picked, PALETTE, ['MINA ', 'bob']), ['orange', 'lime'])
})

test('picked colors compare without case, and two defaults never meet', () => {
  assert.deepEqual(gameColorsFrom({ c: 'ORANGE' }, PALETTE, ['a', 'b', 'c']), ['lime', 'cyan', 'ORANGE'])
})

// The online match's colours and seat-order dedup — the SAME table trainer/colors.py
// runs (trainer/tests/test_player_colors_collision.py), so the LEDs and the cards agree.
const CASES = JSON.parse(readFileSync(new URL('../../../tests/fixtures/game_colors_cases.json', import.meta.url), 'utf8'))

test('the shared colour cases hold on the tablet (board parity)', () => {
  for (const c of CASES.cases) {
    assert.deepEqual(gameColorsFrom(c.picked, CASES.palette, c.players, c.remote), c.want, c.why)
  }
})

test('without remote colours the call is the old one', () => {
  assert.deepEqual(gameColorsFrom({ b: 'orange' }, PALETTE, ['a', 'b']), ['lime', 'orange'])
})
