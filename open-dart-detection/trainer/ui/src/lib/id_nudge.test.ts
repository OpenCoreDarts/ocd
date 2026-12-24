import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ID_EXPLAINER, NUDGE_HEAD, WORDS_ASK, WORDS_HOW, canNudge, explainerHtml, strongNudge, wordsCheckDue,
         type NudgeSeat } from './id_nudge.ts'

const seat = (name: string, strong: NudgeSeat['strong'], statsOff = false): NudgeSeat =>
  ({ name, display: name[0].toUpperCase() + name.slice(1), strong, statsOff })
const best = { kinds: ['best'], text: 'Personal best (score 95, before 80)' }
const s180 = { kinds: ['180'], text: '180' }
const none = { claimed: false }

test('the explainer is the same words everywhere', () => {
  assert.equal(ID_EXPLAINER.title, 'Your Player ID: your darts, yours forever.')
  assert.deepEqual([...ID_EXPLAINER.points], [
    'Your stats survive anything: a new SD card, a new board, a new phone. Your history comes back with your 12 words.',
    'Play on another board as yourself: scan the code, and your games count for you, not for "Guest".',
    'Your name on the global leaderboard, provably yours, so nobody can claim your score.',
    'No account, no email, no password. Just 12 words that only you have.',
  ])
  const h = explainerHtml()
  assert.ok(h.indexOf('Your Player ID') < h.indexOf('<ul'))
  assert.equal((h.match(/<li>/g) || []).length, 4)
  assert.ok(h.includes('not for &quot;Guest&quot;.'))
})

test('a strong game of a player without an ID gets the card, worded with the reason', () => {
  // The card asks to back up the Player ID, not to save it.
  assert.equal(NUDGE_HEAD, 'Keep this one: back up your Player ID (30 s)')
  const c = strongNudge([seat('ann', s180)], { ann: none }, 'ann', false)
  assert.deepEqual(c, { name: 'ann', display: 'Ann', why: '180.' })
})

test('no card for a weak game, an ID, a pass, Stats off, a board that cannot tell, or the hosted page', () => {
  assert.equal(strongNudge([seat('ann', null)], { ann: none }, 'ann', false), null)
  for (const s of [{ claimed: true }, { claimed: false, guest: true }, { claimed: false, household: true }, null]) {
    assert.equal(strongNudge([seat('ann', s180)], { ann: s }, 'ann', false), null, JSON.stringify(s))
  }
  assert.equal(strongNudge([seat('ann', s180, true)], { ann: none }, 'ann', false), null)
  assert.equal(strongNudge([seat('ann', s180)], { ann: none }, 'ann', true), null)
})

test('"Not now" within the week asks nobody', () => {
  assert.equal(canNudge({ claimed: false, nudge_snoozed: true }), false)
  assert.equal(strongNudge([seat('ann', s180)], { ann: { claimed: false, nudge_snoozed: true } }, 'ann', false), null)
  assert.equal(canNudge({ claimed: false, nudge_snoozed: false }), true)
})

test('one card at most: the shown player first, then the result\'s order, each named', () => {
  const seats = [seat('ann', best), seat('bob', s180), seat('cat', s180)]
  const st = { ann: none, bob: none, cat: none }
  assert.deepEqual(strongNudge(seats, st, 'bob', false), { name: 'bob', display: 'Bob', why: 'Bob: 180.' })
  assert.equal(strongNudge(seats, { ...st, bob: { claimed: true } }, 'bob', false)!.name, 'ann')
})

test('the paper check is for a key on this board, once', () => {
  assert.equal(WORDS_ASK, 'Do you still have your 12 words on paper?')
  assert.equal(wordsCheckDue({ claimed: true }), true)
  assert.equal(wordsCheckDue({ claimed: true, words_checked: true }), false)
  assert.equal(wordsCheckDue({ claimed: false }), false)
  assert.equal(wordsCheckDue({ claimed: false, household: true }), false)
  assert.equal(wordsCheckDue(null), false)
  assert.ok(WORDS_HOW.some(l => l.includes('Settings → Backup') && l.includes('Export now')
    && l.includes('"Export now also takes this board\'s key and the player keys"')))
})
