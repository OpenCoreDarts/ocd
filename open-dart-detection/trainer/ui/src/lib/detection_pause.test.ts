import { test } from 'node:test'
import assert from 'node:assert/strict'
import { fmtPaused, pauseKeyShown, pauseLine } from './detection_pause.ts'

const game = { pause_detection: true, auto: true, state: { game: 'x01' }, is_over: false }

test('the ⏸ key shows in a game in play on a board that has it', () => {
  assert.equal(pauseKeyShown({ ...game, detection_pause: null }), true)
  assert.equal(pauseKeyShown({ ...game, detection_pause: { state: 'paused', paused_s: 3 } }), false)
  assert.equal(pauseKeyShown({ ...game, is_over: true }), false)
  assert.equal(pauseKeyShown({ state: game.state }), false, 'an older board has no route for it')
  assert.equal(pauseKeyShown({ pause_detection: true }), false, 'no game')
  assert.equal(pauseKeyShown({ ...game, auto: false }), false, 'a manual board detects nothing')
})

test('paused says so in one plain line with how long, and points at Resume', () => {
  assert.equal(pauseLine({ detection_pause: { state: 'paused', paused_s: 42 } }),
    '⏸ Detection paused 0:42 — tap Resume when the board is clear')
  assert.equal(pauseLine({ detection_pause: { state: 'paused', paused_s: 42 } }, 20),
    '⏸ Detection paused 1:02 — tap Resume when the board is clear', 'the tablet ticks the clock on')
  assert.equal(pauseLine({ detection_pause: null }), null)
  assert.equal(pauseLine(null), null)
})

test('Resume says it is checking, then what the board needs', () => {
  assert.equal(pauseLine({ detection_pause: { state: 'checking', paused_s: 9 } }), 'Checking the board… keep it still')
  assert.match(pauseLine({ detection_pause: { state: 'paused', ask: 'pull_darts', paused_s: 9 } }) || '',
    /Pull your darts, then tap Resume$/)
  assert.match(pauseLine({ detection_pause: { state: 'paused', ask: 'clear_board', paused_s: 9 } }) || '',
    /Take out any dart, then tap Resume$/)
  assert.match(pauseLine({ detection_pause: { state: 'paused', ask: 'not_still', paused_s: 9 } }) || '',
    /Tap Resume when it is still$/)
})

test('the paused clock reads minutes and seconds, hours when it must', () => {
  assert.equal(fmtPaused(0), '0:00')
  assert.equal(fmtPaused(187), '3:07')
  assert.equal(fmtPaused(3725), '1:02:05')
})
