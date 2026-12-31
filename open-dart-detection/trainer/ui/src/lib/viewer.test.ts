import assert from 'node:assert/strict'
import { test } from 'node:test'
import { IDLE, nextShown, RESULT_AFTER_MS, viewerAsked, viewerReads, viewerTransport } from './viewer.ts'

test('only viewer=1 in the query asks for a viewer', () => {
  assert.equal(viewerAsked('?viewer=1'), true)
  assert.equal(viewerAsked('?viewer=1&ext=mascot=1'), true)
  for (const no of ['', '?viewer', '?viewer=0', '?viewer=true', '?x=viewer=1']) assert.equal(viewerAsked(no), false, no)
})

test('the reads a viewer may make, in full', () => {
  for (const yes of ['/status', '/board-geometry', '/plugins/ui', '/stats/run/r1', '/stats/run/r1?diagnosis=later',
    '/stats/diagnosis/r1', '/tournament/0123abcd']) assert.equal(viewerReads(yes), true, yes)
  for (const no of ['/poll', '/poll?dirty=1', '/feedback/mic', '/guest/code', '/identity/status?player=Ann', '/roster',
    '/resumable', '/client/shown', '/camera/0', '/stats', '/stats/runs', '/tournaments', '/tournament/', '/follow', '/stats/players', '/statusx',
    '/stats/run/../../poll', '/stats/run/%2e%2e/%2e%2e/poll', '/a-route-from-tomorrow']) {
    assert.equal(viewerReads(no), false, no)
  }
})

test('a write to a listed path is refused too', () => {
  for (const method of ['POST', 'PUT', 'DELETE', 'post']) assert.equal(viewerReads('/status', method), false, method)
  assert.equal(viewerReads('/status', 'get'), true)
})

test('a refused call never reaches the board, and never answers: no error to show', async () => {
  const asked: string[] = []
  const t = viewerTransport({ fetch: (p) => { asked.push(p); return Promise.resolve(new Response('{}')) } })
  let settled = false
  const done = () => { settled = true }
  t.fetch('/poll').then(done, done)
  t.fetch('/client/shown', { method: 'POST', body: '{}' }).then(done, done)
  await t.fetch('/status')
  await new Promise((r) => setTimeout(r, 5))
  assert.deepEqual(asked, ['/status'])
  assert.equal(settled, false)
})

const live = (run: string) => ({ run, over: false })
const over = (run: string) => ({ run, over: true })

test('no game and no result: the waiting screen', () => {
  assert.equal(nextShown(IDLE, null, 0).shown, 'wait')
  assert.equal(nextShown(nextShown(IDLE, live('a'), 0), null, 1).shown, 'wait')
})

test('the winning dart is seen before the result opens', () => {
  let s = nextShown(IDLE, live('a'), 0)
  s = nextShown(s, over('a'), 1000)
  assert.equal(s.shown, 'game')
  assert.equal(nextShown(s, over('a'), 1000 + RESULT_AFTER_MS - 1).shown, 'game')
  assert.equal(nextShown(s, over('a'), 1000 + RESULT_AFTER_MS).shown, 'result')
})

test('a corrected false game over puts the game back, and its real end waits again', () => {
  let s = nextShown(nextShown(IDLE, over('a'), 0), over('a'), RESULT_AFTER_MS)
  s = nextShown(s, live('a'), 9000)
  assert.equal(s.shown, 'game')
  s = nextShown(s, over('a'), 10000)
  assert.equal(s.shown, 'game')
})

test('leaving the results elsewhere keeps the result up until the next game', () => {
  let s = nextShown(nextShown(IDLE, over('a'), 0), over('a'), RESULT_AFTER_MS)
  s = nextShown(s, null, 60_000)
  assert.equal(s.shown, 'result')
  s = nextShown(s, live('b'), 61_000)
  assert.equal(s.shown, 'game')
  assert.equal(nextShown(s, null, 62_000).shown, 'wait')      // b was given up: a's result is old news
})

test('results left at once still get their time on the winning dart', () => {
  let s = nextShown(IDLE, over('a'), 0)
  s = nextShown(s, null, 1000)
  assert.equal(s.shown, 'game')
  assert.equal(nextShown(s, null, RESULT_AFTER_MS).shown, 'result')
})

test('a second game that is over at its first read gets its own wait', () => {
  let s = nextShown(nextShown(IDLE, over('a'), 0), over('a'), RESULT_AFTER_MS)
  s = nextShown(s, over('b'), 9000)
  assert.equal(s.shown, 'game')
})
