// The after-game board card's words and numbers.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { boardCardCells, sharePct } from './board_card.ts'

test('a share short of all is never shown as 100 %: four decimals, cut off', () => {
  assert.equal(sharePct(299 / 300), '99.6666%', 'cut off, never rounded up to 99.6667')
  assert.equal(sharePct(9999 / 10000), '99.9900%')
  assert.equal(sharePct(999999 / 1000000), '99.9999%', 'one miss in a million is still not 100 %')
  assert.equal(sharePct(1), '100%')
  assert.equal(sharePct(0.5), '50.0000%')
  assert.equal(sharePct(2 / 3), '66.6666%')
  assert.equal(sharePct(1 / 300), '0.3333%')
  assert.equal(sharePct(1 / 1000000), '0.0001%', 'one right dart is not 0 %')
  assert.equal(sharePct(0), '0%')
  assert.equal(sharePct(null), '—')
  assert.equal(sharePct(undefined), '—')
})

test('the card says right first time and counts a dart the board missed', () => {
  const tg = { throws: 2, accepted: 2, acceptance: 1, moved: 0, moved_field: 0,
               darts: 3, right: 2, missed: 1, right_first_time: 2 / 3, early: true }
  const ya = { throws: 299, accepted: 299, acceptance: 1, darts: 300, right: 299, missed: 1,
               right_first_time: 299 / 300, early: false }
  const c = boardCardCells(tg, ya)
  assert.equal(c.game.big, '66.6666%')
  assert.equal(c.game.small, 'right first time · 3 darts')
  assert.equal(c.corrected.big, '0')
  assert.equal(c.corrected.small, 'corrected by you · 1 the board missed')
  assert.equal(c.usual.big, '99.6666%', 'one missed dart in 300 is not 100 %')
  assert.equal(c.usual.small, 'right first time · your last 300 darts')
})

test('moved and missed darts are said side by side, each only when there is one', () => {
  const tg = { throws: 3, accepted: 2, acceptance: 2 / 3, moved: 2, moved_field: 1,
               darts: 4, right: 2, missed: 1, right_first_time: 0.5 }
  assert.equal(boardCardCells(tg, {}).corrected.small,
    'corrected by you · 1 to another field · 1 the board missed')
  assert.equal(boardCardCells({ ...tg, missed: 0 }, {}).corrected.small,
    'corrected by you · 1 to another field')
})

test('a bounce the board did not see is said apart from a dart moved to another field', () => {
  // a bounce the board did not see is a motion-detection miss, not a placement
  // correction — counted among the corrections, said as what failed.
  const tg = { throws: 2, accepted: 1, acceptance: 0.5, moved: 1, moved_field: 1, bounce_missed: 1,
               darts: 4, right: 1, missed: 1, right_first_time: 0.25 }
  const c = boardCardCells(tg, {})
  assert.equal(c.corrected.big, '2', 'the darts the board placed that you changed: the number did not move')
  assert.equal(c.corrected.small,
    'corrected by you · 1 to another field · 1 the board missed · 1 bounce it did not see')
  const only = boardCardCells({ ...tg, moved: 0, moved_field: 0, missed: 0, darts: 2 }, {})
  assert.equal(only.corrected.big, '1')
  assert.equal(only.corrected.small, 'corrected by you · 1 bounce it did not see')
  const dot = boardCardCells({ ...tg, moved_field: 0, missed: 0, bounce_missed: 0 }, {})
  assert.equal(dot.corrected.small, 'corrected by you', 'a dot moved inside its field: no part is zero-said')
  assert.equal(dot.corrected.big, '1')
})

test('early, the usual says how many darts there are so far', () => {
  const c = boardCardCells({}, { darts: 7, right_first_time: 1, early: true })
  assert.equal(c.usual.big, 'early · 7 darts')
  assert.equal(c.usual.small, 'right first time · your darts so far')
})

test('an older board without the new figures keeps its accepted card', () => {
  const tg = { throws: 5, accepted: 4, acceptance: 0.8, moved: 1, moved_field: 1 }
  const ya = { throws: 300, accepted: 290, acceptance: 290 / 300, early: false }
  const c = boardCardCells(tg, ya)
  assert.equal(c.game.big, '80.0000%')
  assert.equal(c.game.small, 'accepted · 5 darts')
  assert.equal(c.corrected.small, 'corrected by you · 1 to another field')
  assert.equal(c.usual.big, '96.6666%')
  assert.equal(c.usual.small, 'accepted · your last 300 darts')
})
