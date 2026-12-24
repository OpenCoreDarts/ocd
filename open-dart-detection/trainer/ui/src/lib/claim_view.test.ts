import { test } from 'node:test'
import assert from 'node:assert/strict'
import { CLAIM_PARTS, claimState, claimView } from './claim_view.ts'

const ways = ['claim-new', 'claim-have', 'claim-intro'] as const

test('a player who has an ID is never offered Create my player ID or I already have one', () => {
  for (const st of [
    { claimed: true, made_here: true, backed_up: false, npub: 'npub1x' },
    { claimed: true, made_here: true, backed_up: true, npub: 'npub1x' },
    { claimed: true, npub: 'npub1x' },
    { claimed: false, guest: true, exp: 9e9 },
    { claimed: false, guest: true, locked: true },
    { claimed: false, household: true },
  ]) {
    const v = claimView(st)
    for (const w of ways) assert.equal(v.show.has(w), false, v.state + ' shows ' + w)
  }
  const none = claimView({ claimed: false })
  assert.equal(none.state, 'none')
  for (const w of ways) assert.equal(none.show.has(w), true)
})

test('every state is one of the matrix, in the old order of precedence', () => {
  assert.equal(claimState(null), 'unknown')
  assert.equal(claimState({ claimed: false }), 'none')
  assert.equal(claimState({ claimed: true, made_here: true }), 'made')
  assert.equal(claimState({ claimed: true, made_here: true, backed_up: true }), 'made_backed')
  assert.equal(claimState({ claimed: true }), 'key')
  assert.equal(claimState({ claimed: false, guest: true }), 'guest')
  assert.equal(claimState({ claimed: false, guest: true, locked: true, closed: true }), 'ended_guest')
  assert.equal(claimState({ claimed: false, household: true }), 'household')
  assert.equal(claimState({ claimed: false, closed: true }), 'closed')
})

test('one primary action at most, and only where something asks to be done next', () => {
  assert.equal(claimView({ claimed: false }).primary, 'claim-new')
  assert.equal(claimView({ claimed: true, made_here: true }).primary, 'claim-backup-show')
  assert.equal(claimView({ claimed: false, closed: true }).primary, 'claim-closed-guest')
  for (const st of [{ claimed: true, made_here: true, backed_up: true }, { claimed: true },
                    { claimed: false, guest: true }, { claimed: false, household: true }, null])
    assert.equal(claimView(st).primary, null)
})

test('a board that did not answer offers no way in at all', () => {
  assert.equal(claimView(null).show.size, 0)
})

test('a board with no stats server hides Restore', () => {
  for (const st of [{ claimed: true, made_here: true }, { claimed: true, made_here: true, backed_up: true }, { claimed: true }]) {
    assert.equal(claimView({ ...st, central: false }).show.has('claim-restore'), false)
    assert.equal(claimView(st).show.has('claim-restore'), true)
  }
  assert.equal(claimView({ claimed: true, central: true }).show.has('claim-restore'), true)
})

test('a name nobody plays with offers the no while its waiting games still go out', () => {
  const closed = { claimed: false, closed: true }, ended = { claimed: false, guest: true, locked: true }
  for (const st of [closed, ended]) {
    assert.equal(claimView({ ...st, still_sends: true }).show.has('claim-still'), true)
    assert.equal(claimView(st).show.has('claim-still'), false)
  }
  assert.equal(claimView({ claimed: true, still_sends: true }).show.has('claim-still'), false)
})

test('Restore says what it sends, wherever it is offered', () => {
  for (const st of [{ claimed: true }, { claimed: true, central: false }, { claimed: false }, { claimed: false, closed: true }]) {
    const show = claimView(st).show
    assert.equal(show.has('claim-restore-say'), show.has('claim-restore'))
  }
})

test('Use a different ID only while the board-made ID is not backed up; Restore for every key', () => {
  assert.equal(claimView({ claimed: true, made_here: true }).show.has('claim-other'), true)
  assert.equal(claimView({ claimed: true, made_here: true, backed_up: true }).show.has('claim-other'), false)
  assert.equal(claimView({ claimed: true }).show.has('claim-other'), false)
  for (const st of [{ claimed: true, made_here: true }, { claimed: true, made_here: true, backed_up: true }, { claimed: true }])
    assert.equal(claimView(st).show.has('claim-restore'), true)
  assert.equal(claimView({ claimed: false, guest: true }).show.has('claim-restore'), false)
})

test('personal archive is a more row and never the primary', () => {
  const states = [
    { claimed: false },
    { claimed: true, made_here: true, backed_up: false },
    { claimed: true, made_here: true, backed_up: true },
    { claimed: true },
    { claimed: false, guest: true },
    { claimed: false, guest: true, locked: true },
    { claimed: false, household: true },
    { claimed: false, closed: true },
    null,
  ]
  for (const st of states) {
    const v = claimView(st)
    assert.notEqual(v.primary, 'claim-archive')
    const row = v.show.has('claim-archive')
    if (row) {
      assert.equal(v.show.has('claim-more'), true, v.state)
      assert.ok(v.state === 'made' || v.state === 'made_backed' || v.state === 'key'
        || v.state === 'closed' || v.state === 'household', v.state)
    }
  }
  assert.equal(claimView({ claimed: true }).show.has('claim-archive'), true)
  assert.equal(claimView({ claimed: true, made_here: true }).show.has('claim-archive'), true)
  assert.equal(claimView({ claimed: true, made_here: true, backed_up: true }).show.has('claim-archive'), true)
  assert.equal(claimView({ claimed: false, closed: true }).show.has('claim-archive'), true)
  assert.equal(claimView({ claimed: false, household: true }).show.has('claim-archive'), true)
  assert.equal(claimView({ claimed: false }).show.has('claim-archive'), false)
  assert.equal(claimView({ claimed: false, guest: true }).show.has('claim-archive'), false)
  assert.equal(claimView({ claimed: false, guest: true, locked: true }).show.has('claim-archive'), false)
  assert.equal(claimView(null).primary, null)
  // one primary at most, still, with the new row in the folded list
  for (const st of states) {
    const v = claimView(st)
    const primaries = [...v.show].filter(id => id === v.primary)
    assert.ok(primaries.length <= 1, v.state)
  }
})

test('every part a view shows is a known part of the screen', () => {
  const known = new Set<string>(CLAIM_PARTS)
  for (const st of [{ claimed: false }, { claimed: true, made_here: true }, { claimed: true }, { claimed: false, closed: true },
                    { claimed: false, guest: true }, { claimed: false, guest: true, locked: true }, { claimed: false, household: true }])
    for (const p of claimView(st).show) assert.ok(known.has(p), p)
})
