import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  abandonStep, Latest, disputePrompt, clearVisitLine, reviewVerbsOffered,
  DISPUTE_PROMPTS, PROMPT_PULL, PROMPT_UNANSWERED, PROMPT_STALE, PROMPT_BULL, CLEAR_DIRTY, CLEAR_DONE,
} from './board_prompts.ts'

// ── New game: ask only about a game that is running ─────────────────────────────────

test('New game on a running game asks first', () => {
  assert.equal(abandonStep({ mode: 'shanghai', state: {}, is_over: false }, null), 'ask')
})

test('New game on a finished game lets it go without asking', () => {
  assert.equal(abandonStep({ mode: 'gotcha', state: {}, is_over: true }, null), 'release')
})

test('New game when the board has no game runs on, whatever the tab still remembers', () => {
  // Gotcha released 21:52, the tab still had mode gotcha at 23:14
  const stale = { mode: 'gotcha', state: {}, is_over: false }
  assert.equal(abandonStep({ mode: null, state: null, is_over: false }, stale), 'run')
})

test('offline, the last view decides — a known running game is asked about', () => {
  assert.equal(abandonStep(null, { mode: 'x01', state: {}, is_over: false }), 'ask')
  assert.equal(abandonStep(null, { mode: 'x01', state: {}, is_over: true }), 'release')
  assert.equal(abandonStep(null, null), 'run')
})

test('an ask that answers while a game is starting does nothing', () => {
  // the start was slow (camera wake 3.7 s); an older ask's /status, read before
  // the start, must neither lay the question over the new game nor run its `then` a second time
  assert.equal(abandonStep({ mode: null, state: null }, null, true), 'drop')
  assert.equal(abandonStep({ mode: 'shanghai', state: {}, is_over: false }, null, true), 'drop')
})

test('only the newest ask may act: an older /status answering late does nothing', () => {
  const l = new Latest()
  const first = l.next()
  const second = l.next()
  assert.equal(l.current(first), false)
  assert.equal(l.current(second), true)
})

// ── the PULL prompt ─────────────────────────────────────────────────────────────────

test('a fresh dispute asks for the pull', () => {
  assert.equal(disputePrompt({}), PROMPT_PULL)
})

test('a dispute the board re-read with no answer says the way out outright', () => {
  assert.equal(disputePrompt({ unanswered: true }), PROMPT_UNANSWERED)
  assert.match(PROMPT_UNANSWERED, /pull ALL/)
  // the key beside the cell is named by its first word (a short instruction)
  assert.match(PROMPT_UNANSWERED, /🖐 Pulled/)
})

test('every pull prompt is a short instruction that fits the status cell', () => {
  // title size, a short instruction — so the copy is cut to
  // the cell, not the type. 75 characters is three lines of the phone's status cell.
  for (const p of DISPUTE_PROMPTS) assert.ok(p.length <= 75, p)
})

test('the wedged prompt names the pull first, the cameras last', () => {
  assert.equal(disputePrompt({ suspect: true, unanswered: true }), PROMPT_STALE)
  assert.ok(PROMPT_STALE.indexOf('pull ALL darts') < PROMPT_STALE.indexOf('Cameras'))
  assert.doesNotMatch(PROMPT_STALE, /camera nudged/)
})

test('the bull-off keeps its own words', () => {
  assert.equal(disputePrompt({ bull: true }), PROMPT_BULL)
})

// ── Clear visit ─────────────────────────────────────────────────────────────────────

test('Clear visit says what the board found', () => {
  assert.equal(clearVisitLine({ warning: 'board not empty' }), CLEAR_DIRTY)
  assert.match(CLEAR_DIRTY, /pull the remaining darts/)
  assert.equal(clearVisitLine({}), CLEAR_DONE)
  assert.equal(clearVisitLine(null), null)
})

// ── a finished game ─────────────────────────────────────────────────────────────────

test('no ➕ Dart / 💥 / 👻 on a game that is over', () => {
  assert.equal(reviewVerbsOffered({ is_over: true }), false)
  assert.equal(reviewVerbsOffered({ is_over: false }), true)
  assert.equal(reviewVerbsOffered(null), true)
})
