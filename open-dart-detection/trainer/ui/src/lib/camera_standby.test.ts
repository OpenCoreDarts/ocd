import { test } from 'node:test'
import assert from 'node:assert/strict'
import { cameraStandbyLine } from './camera_standby.ts'

test('cameras off say so and a tap wakes them', () => {
  assert.deepEqual(cameraStandbyLine({ camera_state: 'asleep' }),
    { text: '📷 Cameras off · tap to wake', wake: true, tone: 'muted' })
})

test('starting cameras are said and cannot be tapped', () => {
  const l = cameraStandbyLine({ camera_state: 'waking' })
  assert.equal(l?.text, '📷 Cameras starting…')
  assert.equal(l?.wake, false)
})

test('a camera that did not start is named by where it sits, and a tap tries again', () => {
  const v = { camera_state: 'failed', camera_failed: ['1'],
    calibration: { camera_fit: { cams: { '1': { label: 'Camera 2 (lower left)' } } } } }
  assert.deepEqual(cameraStandbyLine(v),
    { text: '📷 Camera 2 (lower left) did not start · tap to try again', wake: true, tone: 'danger' })
  assert.equal(cameraStandbyLine({ camera_state: 'failed', camera_failed: [] })?.text,
    '📷 A camera did not start · tap to try again')
})

test('cameras that are on, and a board before camera standby, show nothing', () => {
  assert.equal(cameraStandbyLine({ camera_state: 'on' }), null)
  assert.equal(cameraStandbyLine({}), null)
  assert.equal(cameraStandbyLine(null), null)
})

test('the lines are short and have no dash to stumble over', () => {
  for (const s of ['asleep', 'waking', 'failed']) {
    const t = cameraStandbyLine({ camera_state: s, camera_failed: ['0'] })!.text
    assert.ok(t.length <= 60, t)
    assert.ok(!/[–—]/.test(t), t)
  }
})
