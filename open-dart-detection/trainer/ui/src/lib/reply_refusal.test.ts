import { test } from 'node:test'
import assert from 'node:assert/strict'
import { replyRefusedText } from './reply_refusal.ts'

test('a refused reply code says why on the board, in words', () => {
  assert.match(replyRefusedText('bad_expiry', 'live'), /clock/)
  assert.match(replyRefusedText('expired', 'photo'), /clock/)
  assert.match(replyRefusedText('wrong_venue', 'live'), /another board/)
  assert.match(replyRefusedText('unknown_challenge', 'live'), /expired|New code/)
  assert.match(replyRefusedText('already_answered', 'live'), /already/)
  assert.match(replyRefusedText('bad_event', 'live'), /signature/)
  assert.match(replyRefusedText('name_chars', 'live', 'That name has a character the board cannot show. Try plain letters.'), /character/)
})

test('what is not a reply code keeps the old words, by the way it was read', () => {
  assert.equal(replyRefusedText('no_code', 'photo'), 'That picture did not hold a guest pass reply — try again closer.')
  assert.equal(replyRefusedText('bad_answer', 'photo'), 'That picture did not hold a guest pass reply — try again closer.')
  assert.equal(replyRefusedText('bad_answer', 'live'), 'That code did not hold a guest pass reply — scan the reply code on the phone.')
  assert.equal(replyRefusedText(undefined, 'live'), 'That code did not hold a guest pass reply — scan the reply code on the phone.')
})
