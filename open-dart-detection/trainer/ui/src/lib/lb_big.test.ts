import { test } from 'node:test'
import assert from 'node:assert/strict'
import { BIG_SCORES_MODE, bigPhotoUrl, bigScoresCell, bigScoresNote, bigVisitsUrl, cameraLabel, hasPhotos, isBigScoresBoard, photoFit, photoTransform } from './lb_big.ts'

test('the 180s board is its own mode', () => {
  assert.equal(isBigScoresBoard(BIG_SCORES_MODE), true)
  assert.equal(isBigScoresBoard('x01_finish'), false)
  assert.equal(isBigScoresBoard(null), false)
})

test('a row says the 180s and the 140+ visits', () => {
  assert.equal(bigScoresCell({ metric: 2, details: { n140: 8 } }), '2 × 180 · 8 × 140+')
  assert.equal(bigScoresCell({ metric: 0, details: { n140: 1 } }), '0 × 180 · 1 × 140+')
  assert.equal(bigScoresCell({}), '0 × 180 · 0 × 140+')
})

test('the note says what is counted, per scope', () => {
  assert.match(bigScoresNote('board'), /this board/)
  assert.equal(bigScoresNote('group'), "180s and 140+ visits by the group's members")   // win or lose, on any board
  assert.match(bigScoresNote('global'), /every board/)
})

test('a row opens the photos of its 180s, asked of the board in the list scope', () => {
  assert.equal(bigVisitsUrl({ scope: 'global', player: ' Mina ', playerKey: 'p_1', since: 0 }),
    '/leaderboard/180s/visits?scope=global&player=mina&player_key=p_1')
  assert.equal(bigVisitsUrl({ scope: 'group', player: 'ann', group: 'abc', since: 1700000000 }),
    '/leaderboard/180s/visits?scope=group&player=ann&group=abc&since=1700000000')
  assert.equal(bigPhotoUrl('session-1-r0007-t03', 'cam1'), '/leaderboard/180s/photo/session-1-r0007-t03/cam1')
})

test('only a row with a 180 opens photos', () => {
  assert.equal(hasPhotos({ metric: 2 }), true)
  assert.equal(hasPhotos({ metric: 0 }), false)
  assert.equal(hasPhotos({}), false)
})

test('cameras are named for people, counted from one', () => {
  assert.equal(cameraLabel('cam0'), 'Camera 1')
  assert.equal(cameraLabel('cam2'), 'Camera 3')
  assert.equal(cameraLabel('front'), 'front')
})

test('a turned photo is scaled to fit its square box, whole', () => {
  assert.equal(photoFit(0, 16 / 9), 1)
  assert.equal(photoFit(180, 16 / 9), 1)
  // a quarter turn: the 16:9 photo stands upright, its long side must fit the box's height
  assert.ok(Math.abs(photoFit(90, 16 / 9) - 1) < 1e-9)
  // 45 degrees: the diagonal of a 1 x 9/16 photo is the widest, so it shrinks
  const s = photoFit(45, 16 / 9)
  assert.ok(s < 1 && Math.abs(s * (Math.SQRT1_2 * (1 + 9 / 16)) - 1) < 1e-9)
  assert.equal(photoTransform(229, 16 / 9), `rotate(229deg) scale(${photoFit(229, 16 / 9).toFixed(4)})`)
  assert.equal(photoTransform(0, 16 / 9), '')
})
