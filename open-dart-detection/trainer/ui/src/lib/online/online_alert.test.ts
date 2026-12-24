import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  SEAT_LOST_TEXT, disputeText, divergenceText, onlineAlert, resumedText,
} from './online_alert.ts'

test('nothing to say stays silent — and an unbound board never nags', () => {
  assert.equal(onlineAlert(null).kind, '')
  assert.equal(onlineAlert({ bound: false, seat_lost: true }).kind, '')
  assert.equal(onlineAlert({ bound: true }).kind, '')
  assert.equal(onlineAlert({ bound: true, divergence: '   ' }).kind, '')
  assert.equal(onlineAlert({ bound: true, resumed_darts: 0 }).kind, '')
})

test('a refused dart is named, in words, with the hub\'s reason — never a status code', () => {
  const a = onlineAlert({
    bound: true,
    disputed: { what: 'throw', dart: 2, reason: 'rules engine rejected throw' },
  })
  assert.equal(a.kind, 'dispute')
  assert.equal(a.severe, true)
  assert.match(a.text, /dart 2/)
  assert.match(a.text, /rules engine rejected throw/)
  assert.match(a.text, /disagree/)
  assert.doesNotMatch(a.text, /422|409|visit_idx/)
})

test('each refused write says what actually happened to it', () => {
  assert.match(disputeText({ what: 'throw', dart: 1 }), /refused dart 1/)
  assert.match(disputeText({ what: 'correction', dart: 3 }), /fix to dart 3/)
  assert.match(disputeText({ what: 'removal', dart: 2 }), /take dart 2 back/)
  assert.match(disputeText({ what: 'pull' }), /did not take the pull/)
  // a dart we could not number is still reported — silence was the bug
  assert.match(disputeText({ what: 'throw', dart: null }), /refused a dart/)
  assert.match(disputeText({ what: 'something_new' }), /refused a change to this visit/)
  // no reason from the hub: no empty parentheses
  assert.doesNotMatch(disputeText({ what: 'throw', dart: 1, reason: '' }), /\(\)/)
})

test('a lost seat outranks a refused dart: nothing is reaching the site at all', () => {
  const a = onlineAlert({
    bound: true,
    seat_lost: true,
    disputed: { what: 'throw', dart: 2 },
    divergence: 'hub journal diverged at seq 9',
  })
  assert.equal(a.kind, 'seat')
  assert.equal(a.text, SEAT_LOST_TEXT)
  assert.match(a.text, /re-seat/)
  // and it must promise what the bridge actually does — freeze, not drop
  assert.match(a.text, /nothing has been thrown away/)
})

test('divergence finally reaches a screen, below a live dispute', () => {
  const both = onlineAlert({
    bound: true,
    disputed: { what: 'throw', dart: 1 },
    divergence: 'hub journal diverged at seq 9',
  })
  assert.equal(both.kind, 'dispute')
  const only = onlineAlert({ bound: true, divergence: 'hub journal diverged at seq 9' })
  assert.equal(only.kind, 'divergence')
  assert.equal(only.severe, true)
  assert.match(only.text, /seq 9/)
  assert.match(divergenceText('x'), /End the match on the site/)
})

test('a restart mid-visit is a heads-up, not an alarm, and counts the darts it means', () => {
  const a = onlineAlert({ bound: true, resumed_darts: 2 })
  assert.equal(a.kind, 'resumed')
  assert.equal(a.severe, false)
  assert.match(a.text, /darts 1–2/)
  assert.match(a.text, /cannot be corrected here/)
  assert.match(resumedText(1), /dart 1 is/)
  // ... and it never outranks a real disagreement
  assert.equal(onlineAlert({ bound: true, resumed_darts: 2, seat_lost: true }).kind, 'seat')
})

test('a dart refused because it was not this board’s turn says the board re-syncs itself', async () => {
  const { disputeText } = await import('./online_alert.ts')
  const t = disputeText({ what: 'throw', dart: 1, code: 'not_your_turn' })
  assert.match(t, /not your turn/)
  assert.match(t, /re-syncs itself after the pull/)
})

test('a dart from before the leg ended is said plainly, not as a disagreement', () => {
  const t = disputeText({ what: 'throw', dart: 1, code: 'stale_throw', reason: 'hub 409: whatever' })
  assert.equal(t, '⚠ dart 1 came after the leg ended and does not count — pull it.')
})
