import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  SCORE_TONE_DANGER, SCORE_TONE_OK, scoreboardTone, scoreboardToneClass,
} from './score_tone.ts'

test('a checkout tone paints ok ink; a bust or unfinishable remainder paints danger ink', () => {
  assert.equal(scoreboardTone({ tone: 'ok' }), 'ok')
  assert.equal(scoreboardToneClass({ tone: 'ok' }), SCORE_TONE_OK)
  assert.equal(scoreboardToneClass({ tone: 'ok' }), 'text-ok-text')
  assert.equal(scoreboardTone({ tone: 'danger' }), 'danger')
  assert.equal(scoreboardToneClass({ tone: 'danger' }), SCORE_TONE_DANGER)
  assert.equal(scoreboardToneClass({ tone: 'danger' }), 'text-danger-text')
})

test('no tone, an unknown tone, or a missing scoreboard leaves the default score ink', () => {
  assert.equal(scoreboardTone(null), null)
  assert.equal(scoreboardTone(undefined), null)
  assert.equal(scoreboardTone({}), null)
  assert.equal(scoreboardTone({ tone: null }), null)
  assert.equal(scoreboardTone({ tone: 'warn' }), null)
  assert.equal(scoreboardToneClass({}), '')
  assert.equal(scoreboardToneClass(null), '')
})
