import { test } from 'node:test'
import assert from 'node:assert/strict'
import { notePic, picStats, resetPicStats } from './pic_stats.ts'
import { createCropStrip } from './dart_crops.ts'

test('every close-up outcome is counted, refusals with the state that decided them', () => {
  resetPicStats()
  const strip = createCropStrip({ ownBoard: 'board-mine', revoke: () => {} })
  strip.onOnline({ slot: 0, is_my_turn: false, open_visit: { seat: 1, darts: [{ score: 'S20' }] } } as any)
  assert.equal(strip.onCrop({ from: 'board-theirs', seat: 1, visit: 'm:3', idx: 0 } as any, 'blob:a'), true)
  assert.equal(strip.onCrop({ from: 'board-theirs', seat: 0, visit: 'm:3', idx: 1 } as any, 'blob:b'), false)
  assert.equal(strip.onCrop({ from: 'board-mine', seat: 1, visit: 'm:3', idx: 1 } as any, 'blob:c'), false)
  const s = picStats()
  assert.equal(s.counts['crop:kept'], 1)
  assert.equal(s.counts['crop:my_seat'], 1)
  assert.equal(s.counts['crop:own_board'], 1)
  assert.equal(s.last_refused.length, 2)
  assert.equal(s.last_refused[0].phase, 'opp')
  assert.equal(s.last_refused[0].my_slot, 0)
})

test('the refusal list keeps only the last few', () => {
  resetPicStats()
  for (let i = 0; i < 20; i++) notePic('warp', 'not_a_seated_board', { i })
  assert.equal(picStats().counts['warp:not_a_seated_board'], 20)
  assert.equal(picStats().last_refused.length, 8)
  assert.equal(picStats().last_refused[7].i, 19)
})
