import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ID_HOWTO, howtoStepFor, howtoStepsHtml } from './id_howto.ts'
import { claimState } from './claim_view.ts'
import type { IdStatus } from './player_status.ts'

test('the how-to is one title and five steps, and names no app', () => {
  assert.equal(ID_HOWTO.link, 'How does this work?')
  assert.equal(ID_HOWTO.title, 'Your Player ID — how it works')
  assert.deepEqual(ID_HOWTO.steps.map(s => s.head), [
    'Make one here.', 'Play on another board.', 'A second board?', 'What stays where.',
    'Moving to another board?',
  ])
  const all = ID_HOWTO.steps.map(s => s.text).join(' ')
  assert.ok(all.includes('Player ID app'))
  assert.ok(all.includes('ocdarts.com/ocd/player-id.html'))
  assert.ok(!/amber|dart.room/i.test(all), all)
})

test('every state shows all five steps and marks at most the one that fits', () => {
  const states: Array<IdStatus | null> = [null, { claimed: false }, { claimed: true, made_here: true, npub: 'n' },
    { claimed: true, made_here: true, backed_up: true, npub: 'n' }, { claimed: true, npub: 'n' },
    { claimed: false, guest: true, exp: 9e9 }, { claimed: false, guest: true, locked: true },
    { claimed: false, household: true }, { claimed: false, closed: true }]
  for (const st of states) {
    const fit = howtoStepFor(st ? claimState(st) : null)
    const html = howtoStepsHtml(fit)
    assert.equal((html.match(/<li /g) || []).length, 5)
    assert.notEqual(fit, 5)
    assert.equal((html.match(/data-fit/g) || []).length, fit ? 1 : 0)
  }
  assert.equal(howtoStepFor('made'), 1)
  assert.equal(howtoStepFor('none'), 1)
  assert.equal(howtoStepFor('closed'), 2)
  assert.equal(howtoStepFor(null), 0)
})
