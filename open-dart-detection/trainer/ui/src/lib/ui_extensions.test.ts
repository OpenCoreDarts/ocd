import { test } from 'node:test'
import assert from 'node:assert/strict'
import { acceptExtensions, enabledNow, initUiExtensions, queryFlag, scriptAllowed, shareBoardEvent, subscribeBoardEvents } from './ui_extensions.ts'

const none = () => null

test('only a /plugins/ path is a script the page will load', () => {
  assert.equal(scriptAllowed('/plugins/foo/widget.js'), true)
  assert.equal(scriptAllowed('https://evil.example/x.js'), false)
  assert.equal(scriptAllowed('javascript:alert(1)'), false)
  assert.equal(scriptAllowed('../escape'), false)
  assert.equal(scriptAllowed('/plugins/../secret.js'), false)
  assert.equal(scriptAllowed('/other/widget.js'), false)
  assert.equal(scriptAllowed('/plugins/foo/widget.js\n'), false)
})

test('?ext=<id>=0|1 is the page override, and the last one wins', () => {
  assert.equal(queryFlag('?ext=foo=0', 'foo'), false)
  assert.equal(queryFlag('?ext=foo=1', 'foo'), true)
  assert.equal(queryFlag('?ext=foo=0&ext=foo=1', 'foo'), true)
  assert.equal(queryFlag('?ext=bar=0', 'foo'), null)
  assert.equal(queryFlag('', 'foo'), null)
})

test('localStorage ocd.ext.<id> turns an add-on on or off; the query beats it', () => {
  const read = (k: string) => (k === 'ocd.ext.foo' ? '0' : null)
  assert.equal(enabledNow('foo', true, '', read), false)
  assert.equal(enabledNow('foo', false, '', (k) => (k === 'ocd.ext.foo' ? '1' : null)), true)
  assert.equal(enabledNow('foo', true, '', none), true)
  assert.equal(enabledNow('foo', false, '', none), false)
  assert.equal(enabledNow('foo', true, '?ext=foo=0', (k) => (k === 'ocd.ext.foo' ? '1' : null)), false)
  assert.equal(enabledNow('other', true, '', read), true)
})

test('the boot list keeps same-origin scripts and drops the rest', () => {
  const read = (k: string) => (k === 'ocd.ext.stored' ? '0' : null)
  const planned = acceptExtensions([
    { id: 'evil', script: 'https://evil.example/x.js' },
    { id: 'js', script: 'javascript:alert(1)' },
    { id: 'dot', script: '../escape' },
    { id: 'climb', script: '/plugins/../secret.js' },
    { id: 'stored', label: 'Stored', script: '/plugins/stored/widget.js', default_enabled: true },
    { id: 'off', script: '/plugins/off/widget.js', default_enabled: false },
    { id: 'on', label: 'On', script: '/plugins/on/widget.js' },
    'nope',
    { id: '', script: '/plugins/x.js' },
  ], '?ext=on=0', read)
  assert.deepEqual(planned.map((p) => [p.ext.id, p.enabled]), [
    ['stored', false],
    ['off', false],
    ['on', false],
  ])
  assert.equal(planned[0].ext.label, 'Stored')
  assert.equal(planned[2].ext.default_enabled, true)
})

test('a relay build does not ask the board for add-ons', async () => {
  let fetched = false
  const orig = globalThis.fetch
  globalThis.fetch = (() => { fetched = true; return Promise.reject(new Error('no fetch')) }) as typeof fetch
  try {
    await initUiExtensions(true)
    assert.equal(fetched, false)
  } finally {
    globalThis.fetch = orig
  }
})

test('the page shares its /events stream with add-ons, and only when one is installed', () => {
  const target = new EventTarget()
  const got: unknown[] = []
  const off = subscribeBoardEvents((e) => { got.push(e) }, target)
  const env = { type: 'dart_landed', ts: 1, data: { score: 'T20' } }
  assert.equal(shareBoardEvent(env, target, false), false, 'no add-on: nothing dispatched')
  assert.equal(shareBoardEvent(env, target, true), true)
  assert.deepEqual(got, [env])
  assert.equal(shareBoardEvent({ data: 1 }, target, true), false, 'an envelope needs a type')
  assert.equal(shareBoardEvent('nope', target, true), false)
  off()
  shareBoardEvent(env, target, true)
  assert.equal(got.length, 1, 'unsubscribed')
})
