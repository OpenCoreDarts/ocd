import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  SESSION_IDLE_MS, STORAGE_KEY, activeSession, endSession, homeSessionView, isComplete, loadSession,
  nextBlock, planBlocks, recapSessionView, recordCompletion, saveSession, sessionOffered, startSession,
  touch,
} from './practice_session.ts'

const PLAN = [
  { key: 'warmup', title: 'Warm-up', mode: 'group_builder', label: 'Group Builder', config: {} },
  { key: 'focus', title: 'Focus', mode: 'bobs_27', label: "Bob's 27", config: {} },
  { key: 'match', title: 'Match', mode: 'x01', label: '501', config: { start: 501, double_out: true } },
]
const T0 = 1_800_000_000_000
const MIN = 60_000

function memStore() {
  const m = new Map<string, string>()
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => { m.set(k, v) },
    removeItem: (k: string) => { m.delete(k) }, m }
}

test('a session walks its three blocks, one finished result each', () => {
  let s = startSession('Ann ', planBlocks(PLAN)!, T0)
  assert.equal(s.player, 'ann')
  assert.equal(nextBlock(s)!.mode, 'group_builder')
  s = recordCompletion(s, 'run-1', 'group_builder', T0 + 10 * MIN, T0 + 2 * MIN)
  assert.equal(s.step, 1)
  s = recordCompletion(s, 'run-2', 'bobs_27', T0 + 25 * MIN, T0 + 12 * MIN)
  s = recordCompletion(s, 'run-3', 'x01', T0 + 60 * MIN, T0 + 27 * MIN)   // a 33-minute 501 still counts
  assert.ok(isComplete(s))
  assert.equal(nextBlock(s), null)
  assert.deepEqual(s.done.map(d => d.label), ['Group Builder', "Bob's 27", '501'])
})

test('the same result opened twice counts once, and another game does not count', () => {
  let s = startSession('ann', planBlocks(PLAN)!, T0)
  s = recordCompletion(s, 'run-1', 'group_builder', T0 + MIN)
  const again = recordCompletion(s, 'run-1', 'group_builder', T0 + 2 * MIN)
  assert.equal(again, s)
  assert.equal(recordCompletion(s, 'run-9', 'shanghai', T0 + 3 * MIN), s)      // not the block's game
  assert.equal(recordCompletion(s, '', 'bobs_27', T0 + 3 * MIN), s)
})

test('thirty idle minutes end it: on Home, and for a game started after the gap', () => {
  const s = startSession('ann', planBlocks(PLAN)!, T0)
  assert.equal(activeSession(s, 'ann', T0 + SESSION_IDLE_MS), s)
  assert.equal(activeSession(s, 'ann', T0 + SESSION_IDLE_MS + 1), null)
  assert.equal(recordCompletion(s, 'run-1', 'group_builder', T0 + 50 * MIN, T0 + 31 * MIN), s)
  // a launch of the next block restarts the gap
  const t = touch(s, T0 + 29 * MIN)
  assert.equal(activeSession(t, 'ann', T0 + 50 * MIN), t)
})

test('a session is one player\'s: another player sees none', () => {
  const s = startSession('ann', planBlocks(PLAN)!, T0)
  assert.equal(activeSession(s, 'ANN', T0 + MIN), s)
  assert.equal(activeSession(s, 'bob', T0 + MIN), null)
  assert.equal(activeSession(null, 'ann', T0), null)
})

test('Home offers a session, then says where it is; a finished one offers a new one', () => {
  const plan = planBlocks(PLAN)!
  assert.deepEqual(homeSessionView(plan, null), { kind: 'start', preview: "Group Builder → Bob's 27 → 501" })
  let s = recordCompletion(startSession('ann', plan, T0), 'r1', 'group_builder', T0 + MIN)
  const v = homeSessionView(plan, s)!
  assert.equal(v.kind, 'continue')
  assert.equal(v.kind === 'continue' && v.line, "Session 2/3 · Next: Bob's 27")
  s = recordCompletion(recordCompletion(s, 'r2', 'bobs_27', T0 + 2 * MIN), 'r3', 'x01', T0 + 3 * MIN)
  assert.equal(homeSessionView(plan, s)!.kind, 'start')
  assert.equal(homeSessionView(null, null), null)
  assert.equal(planBlocks(PLAN.slice(0, 2)), null)
  assert.equal(planBlocks([...PLAN.slice(0, 2), { key: 'x' }]), null)
})

test('the result shows the next block, then the finished session — plain facts, no advice', () => {
  let s = startSession('ann', planBlocks(PLAN)!, T0)
  assert.equal(recapSessionView(s), null)                         // nothing finished yet
  s = recordCompletion(s, 'r1', 'group_builder', T0 + MIN)
  assert.deepEqual(recapSessionView(s), { kind: 'next', block: PLAN[1], label: "Next block (2/3): Focus — Bob's 27" })
  s = recordCompletion(recordCompletion(s, 'r2', 'bobs_27', T0 + 2 * MIN), 'r3', 'x01', T0 + 3 * MIN)
  const done = recapSessionView(s)!
  assert.deepEqual(done, { kind: 'complete', line: 'Practice session complete (3/3)', done: ['Group Builder', "Bob's 27", '501'] })
  const words = JSON.stringify(done).toLowerCase()
  for (const w of ['tired', 'fatigue', 'stop', 'rest', 'break']) assert.ok(!words.includes(w), w)
})

test('the session is offered only where a game may start: not hosted, not in an online match', () => {
  assert.equal(sessionOffered(false, false), true)
  assert.equal(sessionOffered(false, true), false)
  assert.equal(sessionOffered(true, false), false)
})

test('storage round-trips, ends on End, and never throws without storage', () => {
  const st = memStore()
  const s = startSession('ann', planBlocks(PLAN)!, T0)
  saveSession(s, st)
  assert.deepEqual(loadSession(st), s)
  endSession(st)
  assert.equal(st.m.has(STORAGE_KEY), false)
  assert.equal(loadSession(st), null)
  st.setItem(STORAGE_KEY, '{not json')
  assert.equal(loadSession(st), null)
  const broken = { getItem() { throw new Error('denied') }, setItem() { throw new Error('denied') }, removeItem() { throw new Error('denied') } }
  assert.equal(loadSession(broken), null)
  saveSession(s, broken)
  endSession(broken)
  assert.equal(loadSession(null), null)
})
