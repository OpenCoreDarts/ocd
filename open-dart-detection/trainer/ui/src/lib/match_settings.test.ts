import { test } from 'node:test'
import assert from 'node:assert/strict'
import { matchSettingsLine } from './labels.ts'

test('the hub settings name the game for both players, also during the bull-off', () => {
  const hub = { cfg: { legs_to_win: 2, start: 501, double_out: true } }
  assert.equal(matchSettingsLine({ game: 'bulloff' }, hub), '501 · double-out · first to 2 legs')
})

test('one leg is singular, straight-out is said', () => {
  assert.equal(matchSettingsLine({}, { cfg: { legs_to_win: 1, start: 301, double_out: false } }),
    '301 · straight-out · first to 1 leg')
})

test('without hub facts the board game state answers (LAN page)', () => {
  assert.equal(matchSettingsLine({ game: 'match501', legs_to_win: 3, start: 501, out: ['double'] }, null),
    '501 · double-out · first to 3 legs')
})

test('nothing known: no line rather than a guess', () => {
  assert.equal(matchSettingsLine({ game: 'bulloff' }, null), '')
})

test('double-in and warm-up are named; straight-in stays the old line', () => {
  const hub = { cfg: { legs_to_win: 2, start: 501, double_out: true } }
  assert.equal(matchSettingsLine({ game: 'bulloff' }, hub), '501 · double-out · first to 2 legs')
  assert.equal(matchSettingsLine({ game: 'bulloff' },
    { cfg: { legs_to_win: 2, start: 501, double_out: true, double_in: true } }),
    '501 · double-in · double-out · first to 2 legs')
  assert.equal(matchSettingsLine({ game: 'bulloff' },
    { cfg: { legs_to_win: 2, start: 501, double_out: true, warmup: true } }),
    '501 · double-out · first to 2 legs · warm-up')
  assert.equal(matchSettingsLine({ game: 'bulloff' },
    { cfg: { legs_to_win: 1, start: 501, double_out: true, double_in: true, warmup: true } }),
    '501 · double-in · double-out · first to 1 leg · warm-up')
})
