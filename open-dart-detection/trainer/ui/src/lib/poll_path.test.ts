import assert from 'node:assert/strict'
import { test } from 'node:test'
import { holdPoll } from './poll_path.ts'

test('a quiet page asks for /poll and nothing else', () => {
  const h = holdPoll('p1')
  assert.equal(h.path(false), '/poll')
  h.answered()
  assert.equal(h.path(false), '/poll')
})

test('an open correction names the page that holds the pull back', () => {
  assert.equal(holdPoll('p1').path(true), '/poll?dirty=1&page=p1')
})

test('the end of the correction is said until the board has heard it', () => {
  const h = holdPoll('p1')
  h.path(true); h.answered()
  assert.equal(h.path(false), '/poll?dirty=0&page=p1')
  // no answer: the board may still hold the pull back for this page
  assert.equal(h.path(false), '/poll?dirty=0&page=p1')
  h.answered()
  assert.equal(h.path(false), '/poll')
})

test('an edit the board never heard about still ends with a release', () => {
  const h = holdPoll('p1')
  h.path(true)
  assert.equal(h.path(false), '/poll?dirty=0&page=p1')
})

test('two pages do not share an id', () => {
  assert.notEqual(holdPoll().path(true), holdPoll().path(true))
})
