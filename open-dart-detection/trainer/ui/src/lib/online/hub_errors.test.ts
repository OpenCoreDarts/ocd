import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  BOARD_NOT_ANSWERING, HubRequestError, hubCode, hubErrorMessage, isTunnelDown, statusOf,
  tunnelWatch,
} from './hub_errors.ts'

test('a hub refusal is shown in the hub\'s words, never as a bare number', () => {
  assert.equal(hubErrorMessage(409, { error: 'no board seated for you', code: null }), 'no board seated for you')
  assert.equal(hubErrorMessage(409, { detail: 'the long one', error: 'short' }), 'the long one')
  assert.equal(hubErrorMessage(504, {}), BOARD_NOT_ANSWERING)
  assert.equal(hubErrorMessage(502, null), BOARD_NOT_ANSWERING)
  assert.match(hubErrorMessage(401, '<html>'), /sign in/)
  assert.match(hubErrorMessage(404, {}), /no longer exists/)
  assert.match(hubErrorMessage(418, {}), /418/)
  assert.equal(hubCode({ code: 'waiting_for_pull' }), 'waiting_for_pull')
  assert.equal(hubCode({ code: '' }), null)
  const e = new HubRequestError('x', 504)
  assert.equal(statusOf(e), 504)
  assert.equal(statusOf(new Error('plain')), null)
  assert.equal(isTunnelDown(504) && isTunnelDown(502) && !isTunnelDown(409), true)
})

test('tunnelWatch says "dead" once on the Nth failure and "recovered" once after', () => {
  const w = tunnelWatch(3)
  assert.equal(w.note(false), 'reconnecting')
  assert.equal(w.note(false), 'reconnecting')
  assert.equal(w.note(false), 'dead')
  assert.equal(w.note(false), 'reconnecting')   // not shouted twice per outage
  assert.equal(w.failures(), 4)
  assert.equal(w.note(true), 'recovered')
  assert.equal(w.note(true), 'ok')
  assert.equal(w.note(false), 'reconnecting')   // a fresh outage counts from zero
  assert.equal(w.note(true), 'ok')              // never announced → nothing to recover
})
