import { test } from 'node:test'
import assert from 'node:assert/strict'
import { MAX_BYTES, MAX_S, fmtElapsed, pickMime, recordLabel, voiceMode } from './voice_note.ts'

const env = { hosted: false, secure: false, getUserMedia: false, mediaRecorder: false, boardMic: false }

test('a plain http tablet with no board microphone gets no voice button', () => {
  assert.equal(voiceMode(env), null)
  assert.equal(voiceMode({ ...env, getUserMedia: true, mediaRecorder: true }), null, 'not secure')
})

test('a secure page records in the browser', () => {
  assert.equal(voiceMode({ ...env, secure: true, getUserMedia: true, mediaRecorder: true }), 'browser')
  assert.equal(voiceMode({ ...env, secure: true, getUserMedia: true, mediaRecorder: false }), null)
})

test('the board’s own microphone is offered only when it has one', () => {
  assert.equal(voiceMode({ ...env, boardMic: true }), 'board')
  assert.equal(recordLabel('board'), '🎙️ Record on the board’s mic')
  assert.equal(recordLabel('browser'), '🎙️ Record a voice note')
})

test('the hosted page offers neither', () => {
  assert.equal(voiceMode({ hosted: true, secure: true, getUserMedia: true, mediaRecorder: true, boardMic: true }), null)
})

test('the preferred audio container first, then whatever the browser records', () => {
  assert.equal(pickMime(() => true), 'audio/webm;codecs=opus')
  assert.equal(pickMime(t => t.startsWith('audio/ogg')), 'audio/ogg;codecs=opus')
  assert.equal(pickMime(t => t === 'audio/mp4'), 'audio/mp4')
  assert.equal(pickMime(() => false), '')
})

test('the timer and the caps', () => {
  assert.equal(fmtElapsed(0), '0:00')
  assert.equal(fmtElapsed(7.9), '0:07')
  assert.equal(fmtElapsed(60), '1:00')
  assert.equal(MAX_S, 60)
  assert.ok(MAX_BYTES <= 1_500_000)
})
