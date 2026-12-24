import { test } from 'node:test'
import assert from 'node:assert/strict'
import { fieldBit, modelMm, modelPct } from './model_label.ts'

test('the picker says what the number is: the share of darts where the model\'s score was wrong', () => {
  // /v1/models sends TipNet's wrong-score rate over ALL darts in `correction_rate`.
  // "corrected" read as "the player corrected this share", which it is not.
  assert.equal(fieldBit({ throws: 1200, correction_rate: 0.183 }), '1200 darts · 18.3% wrong score')
  assert.equal(fieldBit({ throws: 40 }), '40 darts · — wrong score')
  assert.equal(fieldBit({}), null)
  assert.equal(fieldBit(null), null)
})

test('the model picker shows detection figures with one extra decimal', () => {
  assert.equal(modelPct(0.705), '70.5%')
  assert.equal(modelPct(null), '—')
  assert.equal(modelMm(12.3), '12.30mm')
  assert.equal(modelMm(38.4588), '38.46mm')
  assert.equal(modelMm(null), '—')
})
