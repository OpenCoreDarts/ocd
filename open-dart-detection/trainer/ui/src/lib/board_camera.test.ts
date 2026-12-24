import { test } from 'node:test'
import assert from 'node:assert/strict'
import { boardCameraLine } from './board_camera.ts'

test('the side column says Board camera only while it is on', () => {
  assert.equal(boardCameraLine({ board_camera: 'on' }), 'Board camera')
  assert.equal(boardCameraLine({ board_camera: 'off' }), '')
  assert.equal(boardCameraLine({ board_camera: 'asleep' }), '')
  // a lean tick, and a view with no field, leave the line alone
  assert.equal(boardCameraLine({}), null)
  assert.equal(boardCameraLine(null), null)
  assert.equal(boardCameraLine(undefined), null)
})
