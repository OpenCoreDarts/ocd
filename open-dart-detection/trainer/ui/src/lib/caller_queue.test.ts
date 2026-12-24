import { test } from 'node:test'
import assert from 'node:assert/strict'
import { CallQueue, type CallEvent } from './caller_queue.ts'

function ev(over: Partial<CallEvent> = {}): CallEvent {
  return {
    cid: 1,
    clips: ['20'],
    sinks: ['tablet'],
    volume: 0.8,
    visit: 1,
    replaces: null,
    run_id: null,
    ts: 0,
    ...over,
  }
}

test('a call already older than 3 s on arrival is not returned', () => {
  const q = new CallQueue()
  q.accept(ev({ cid: 1, ts: 0 }), 3.001)
  assert.equal(q.next(3.001), null)
})

test('a call at age exactly 3.0 is returned; just over 3 is not', () => {
  const arrived = new CallQueue()
  const kept = ev({ cid: 1, ts: 0 })
  arrived.accept(kept, 3)
  assert.equal(arrived.next(3), kept)

  const late = new CallQueue()
  late.accept(ev({ cid: 2, ts: 0 }), 3.001)
  assert.equal(late.next(3.001), null)

  const waited = new CallQueue()
  const fresh = ev({ cid: 3, ts: 0 })
  waited.accept(fresh, 0)
  assert.equal(waited.next(3), fresh)

  const over = new CallQueue()
  over.accept(ev({ cid: 4, ts: 0 }), 0)
  assert.equal(over.next(3.001), null)
})

test('the same cid accepted twice is queued once', () => {
  const q = new CallQueue()
  const first = ev({ cid: 7, clips: ['20'] })
  q.accept(first, 0)
  q.accept(ev({ cid: 7, clips: ['t20'] }), 0)
  assert.equal(q.next(0), first)
  assert.equal(q.next(0), null)
})

test('replaces removes the still-queued call and next returns only the new one', () => {
  const q = new CallQueue()
  q.accept(ev({ cid: 1, clips: ['20'] }), 0)
  const corrected = ev({ cid: 2, clips: ['t20'], replaces: 1 })
  q.accept(corrected, 0)
  assert.equal(q.next(0), corrected)
  assert.equal(q.next(0), null)
})

test('a newer run_id clears the older queued call; the previous run is not queued again', () => {
  const q = new CallQueue()
  q.accept(ev({ cid: 1, run_id: 'run-b', clips: ['20'] }), 0)
  const newer = ev({ cid: 2, run_id: 'run-a', clips: ['t20'] })
  q.accept(newer, 0)
  assert.equal(q.next(0), newer)
  q.accept(ev({ cid: 3, run_id: 'run-b', clips: ['d20'] }), 0)
  assert.equal(q.next(0), null)
})

test('a call that waits past 3 s is dropped by next; a younger one behind it is returned', () => {
  const alone = new CallQueue()
  alone.accept(ev({ cid: 1, ts: 0 }), 0)
  assert.equal(alone.next(3.001), null)

  const q = new CallQueue()
  q.accept(ev({ cid: 1, ts: 0, clips: ['20'] }), 0)
  const younger = ev({ cid: 2, ts: 1, clips: ['t20'] })
  q.accept(younger, 1)
  assert.equal(q.next(3.001), younger)
  assert.equal(q.next(3.001), null)
})

test('pi-only calls are never queued; tablet and pi together are', () => {
  const q = new CallQueue()
  q.accept(ev({ cid: 1, sinks: ['pi'] }), 0)
  q.accept(ev({ cid: 2, sinks: [] }), 0)
  const both = ev({ cid: 3, sinks: ['tablet', 'pi'] })
  q.accept(both, 0)
  assert.equal(q.next(0), both)
  assert.equal(q.next(0), null)
})

test('empty clips clear a queued call and are not themselves returned', () => {
  const q = new CallQueue()
  q.accept(ev({ cid: 1, clips: ['20'] }), 0)
  const clear = ev({ cid: 2, clips: [], replaces: 1 })
  q.accept(clear, 0)
  assert.equal(q.next(0), null)
  q.accept(clear, 0)
  assert.equal(q.next(0), null)
  const after = ev({ cid: 3, clips: ['t20'] })
  q.accept(after, 0)
  assert.equal(q.next(0), after)
})

test('replaces of a call already returned does not block the new call', () => {
  const q = new CallQueue()
  const played = ev({ cid: 1, clips: ['20'] })
  q.accept(played, 0)
  assert.equal(q.next(0), played)
  const next = ev({ cid: 2, clips: ['t20'], replaces: 1 })
  q.accept(next, 0)
  assert.equal(q.next(0), next)
})

test('a null run_id does not change the newest run and is not treated as old', () => {
  const q = new CallQueue()
  const first = ev({ cid: 1, run_id: 'g1', clips: ['20'] })
  const gap = ev({ cid: 2, run_id: null, clips: ['t20'] })
  const same = ev({ cid: 3, run_id: 'g1', clips: ['d20'] })
  q.accept(first, 0)
  q.accept(gap, 0)
  q.accept(same, 0)
  assert.equal(q.next(0), first)
  assert.equal(q.next(0), gap)
  assert.equal(q.next(0), same)
})

test('a cid dropped on arrival is still a replay', () => {
  const q = new CallQueue()
  q.accept(ev({ cid: 5, ts: 0 }), 3.001)
  q.accept(ev({ cid: 5, ts: 10, clips: ['t20'] }), 10)
  assert.equal(q.next(10), null)
})

test('a newer run drops a still-queued call whose run_id is null', () => {
  const q = new CallQueue()
  q.accept(ev({ cid: 1, run_id: null, clips: ['20'] }), 0)
  const started = ev({ cid: 2, run_id: 'g1', clips: ['t20'] })
  q.accept(started, 0)
  assert.equal(q.next(0), started)
  assert.equal(q.next(0), null)
})

test('a stale call does not replace a phrase still inside the window', () => {
  const q = new CallQueue()
  const fresh = ev({ cid: 1, ts: 1, clips: ['20'] })
  q.accept(fresh, 1)
  q.accept(ev({ cid: 2, ts: 0, clips: ['t20'], replaces: 1 }), 3.001)
  assert.equal(q.next(3.001), fresh)
})

test('a stale empty clear does not remove a phrase still inside the window', () => {
  const q = new CallQueue()
  const fresh = ev({ cid: 1, ts: 1, clips: ['20'] })
  q.accept(fresh, 1)
  q.accept(ev({ cid: 2, ts: 0, clips: [], replaces: 1 }), 3.001)
  assert.equal(q.next(3.001), fresh)
})

test('a fresh pi-only correction replaces a queued tablet call and is not played', () => {
  const q = new CallQueue()
  q.accept(ev({ cid: 1, clips: ['20'], sinks: ['tablet'] }), 0)
  q.accept(ev({ cid: 2, clips: ['t20'], sinks: ['pi'], replaces: 1 }), 0)
  assert.equal(q.next(0), null)
})

test('a call at age exactly 3.0 still replaces and is queued', () => {
  const q = new CallQueue()
  q.accept(ev({ cid: 1, ts: 0, clips: ['20'] }), 0)
  const corrected = ev({ cid: 2, ts: 0, clips: ['t20'], replaces: 1 })
  q.accept(corrected, 3)
  assert.equal(q.next(3), corrected)
  assert.equal(q.next(3), null)
})
