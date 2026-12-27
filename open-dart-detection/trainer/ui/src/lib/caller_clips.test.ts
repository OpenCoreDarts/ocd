import { test } from 'node:test'
import assert from 'node:assert/strict'
import { clipUrl, legacyClipUrl } from './caller_clips.ts'

test('a clip is asked for without an extension, for the voice the call names', () => {
  assert.equal(clipUrl('t20', 'ljspeech'), '/caller/clips/t20?v=ljspeech')
  assert.equal(clipUrl('180+1', 'vd-british-mc-1'), '/caller/clips/180%2B1?v=vd-british-mc-1')
  assert.equal(clipUrl('gameon'), '/caller/clips/gameon')
})

test('a v2 player name keeps its folder and encodes only the name', () => {
  assert.equal(clipUrl('players/ada', 'british-mc'), '/caller/clips/players/ada?v=british-mc')
  assert.equal(clipUrl('players/a b', 'x'), '/caller/clips/players/a%20b?v=x')
  assert.equal(clipUrl('players/../etc'), '/caller/clips/players/..%2Fetc')
})

test('an older board gets the .wav URL it knows; a player clip has none', () => {
  assert.equal(legacyClipUrl('t20', 'thorsten'), '/caller/clips/t20.wav?v=thorsten')
  assert.equal(legacyClipUrl('players/ada', 'x'), null)
})

test('a player\'s own recording has its own address, whatever voice the call names', () => {
  assert.equal(clipUrl('callouts/0123456789abcdef', 'ljspeech'), '/caller/callouts/0123456789abcdef')
  assert.equal(legacyClipUrl('callouts/0123456789abcdef', 'ljspeech'), null)
})
