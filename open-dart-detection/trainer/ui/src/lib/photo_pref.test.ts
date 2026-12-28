import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  PHOTO_LABEL, NO_PHOTOS_SENT, GLOBAL_MAY_MISS,
  photoHint, photoRow, photoHosted,
} from './photo_pref.ts'
import { setHostedSession } from './online/hosted_player.ts'

test('the photo switch names the choice and what stays local when it is off', () => {
  assert.equal(PHOTO_LABEL, 'Help improve detection (send dart photos)')
  assert.deepEqual(photoHint(true, true).split('\n'), [
    'Dart photos train the vision model and attach board photos to 180s.',
    'Stats and leaderboards work without them. Please leave it on if you can: these photos help the detection get better.',
  ])
  assert.deepEqual(photoHint(false, true).split('\n'), [
    'Dart photos train the vision model and attach board photos to 180s.',
    'Stats and leaderboards work without them. Please leave it on if you can: these photos help the detection get better.',
    'Off: your 180s have no photo, and the accuracy heatmap stays on this board.',
  ])
})

test('the photo switch says Global needs the photos unless the server said otherwise', () => {
  const needs = 'Your stats and the Board and Group lists work without them. Global needs them.'
  for (const answer of [false, undefined]) {
    assert.equal(photoHint(true, answer).split('\n')[1], needs)
    assert.equal(photoHint(false, answer).split('\n')[1], needs)
    assert.doesNotMatch(photoHint(true, answer), /Not needed/)
  }
})

test('the photo row hides until the server can list a score without pictures', () => {
  assert.equal(photoRow({ offered: false, stats_server: true, send_dart_photos: true }).show, false)
  assert.equal(photoRow({ offered: true, stats_server: true, send_dart_photos: true }).show, true)
  const none = photoRow({ offered: false, stats_server: false, send_dart_photos: true, note: NO_PHOTOS_SENT })
  assert.equal(none.show, false)
  assert.equal(none.line, NO_PHOTOS_SENT)
  const held = photoRow({
    offered: true, stats_server: true, send_dart_photos: false, note: GLOBAL_MAY_MISS,
  })
  assert.equal(held.show, true)
  assert.match(held.line, /Global/)
})

test('the hosted page hides the photo switch and does not ask the board', () => {
  setHostedSession(true)
  try {
    const hosted = photoHosted()
    assert.equal(hosted.show, false)
    assert.equal(hosted.ask, false)
  } finally {
    setHostedSession(false)
  }
})
