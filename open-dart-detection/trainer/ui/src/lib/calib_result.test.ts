import { test } from 'node:test'
import assert from 'node:assert/strict'
import { calibPhase, camLabel, camLabelsFrom } from './calib_result.ts'

test('a camera is named by where it sits, else counted from one', () => {
  const labels = camLabelsFrom({ calibration: { camera_fit: { cams: { '2': { label: 'Camera 3 (right)' } } } } })
  assert.equal(camLabel(labels, 2), 'Camera 3 (right)')
  assert.equal(camLabel(labels, '0'), 'Camera 1')
  assert.equal(camLabel(null, 1), 'Camera 2')
  assert.deepEqual(camLabelsFrom(null), {})
})

test('the result page is done only once the board says the orientation is confirmed', () => {
  assert.equal(calibPhase(false, true), 'done')
  assert.equal(calibPhase(false, false), 'confirm')
  assert.equal(calibPhase(false, undefined), 'confirm')
  assert.equal(calibPhase(true, true), 'rejected')
})
