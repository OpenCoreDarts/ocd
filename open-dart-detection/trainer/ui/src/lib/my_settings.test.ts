import { test } from 'node:test'
import assert from 'node:assert/strict'
import { claimView } from './claim_view.ts'
import { MY_SETTINGS_NOTE, SETTINGS_CORRECTION_NOTE, mySettingsView } from './my_settings.ts'

test('My settings shows on the Player ID screen of every player who plays here', () => {
  for (const st of [{ claimed: false }, { claimed: true, made_here: true }, { claimed: true, made_here: true, backed_up: true },
                    { claimed: true }, { claimed: false, guest: true }, { claimed: false, household: true }])
    assert.equal(claimView(st).show.has('claim-mine'), true, JSON.stringify(st))
  // a closed name, an ended pass and a board that did not answer: nobody plays under it now
  for (const st of [{ claimed: false, closed: true }, { claimed: false, guest: true, locked: true, closed: true }, null])
    assert.equal(claimView(st).show.has('claim-mine'), false, JSON.stringify(st))
})

test('a player with no style of their own shows the tablet\'s, said so', () => {
  const v = mySettingsView({}, { has_id: true, on_pass: false })
  assert.equal(v.style, '')
  assert.equal(v.checkout, 'd20')
  assert.equal(v.confirmDisabled, false, 'the tablet\'s may be crosshair: confirm is offered')
  const own = mySettingsView({ correction: { style: 'tap', confirm: 'timeout' }, checkout: 'd16' }, { has_id: true })
  assert.equal(own.style, 'tap')
  assert.equal(own.confirmDisabled, true, 'tap has no confirm')
  assert.equal(own.checkout, 'd16')
})

test('Stats and Global are the Players list\'s own switches: Global needs an ID', () => {
  const plain = mySettingsView({}, { has_id: false })
  assert.equal(plain.statsOn, true)
  assert.equal(plain.globalMuted, true)
  const off = mySettingsView({ no_stats: true, no_global: true }, { has_id: true })
  assert.equal(off.statsOn, false)
  assert.equal(off.globalOn, false)
})

test('the words say where a setting lives, plainly', () => {
  assert.equal(SETTINGS_CORRECTION_NOTE, 'Correction style is set per player on Player ID.')
  assert.match(MY_SETTINGS_NOTE, /follow you/)
})

test('Global in My settings is off while the player\'s games stay on this board', () => {
  assert.equal(mySettingsView({}, { has_id: true, sharing: 'no' }).globalMuted, true)
  assert.equal(mySettingsView({}, { has_id: true, sharing: 'no' }).globalOn, false)
  assert.equal(mySettingsView({}, { has_id: true, sharing: 'yes', global: 'yes' }).globalOn, true)
  const ask = mySettingsView({ no_global: true }, { has_id: true, sharing: 'yes', global: 'ask' })
  assert.deepEqual([ask.globalOn, ask.globalMuted, ask.globalAsks], [false, false, true])
})
