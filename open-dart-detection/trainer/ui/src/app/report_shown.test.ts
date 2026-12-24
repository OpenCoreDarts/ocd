// reportShown: the tablet tells the board, after painting, that a new dart is on screen
// (landing -> visible timing), from the board's page and the hosted page.
import { test } from 'node:test'
import assert from 'node:assert/strict'

async function run(relay: boolean): Promise<any[]> {
  const { setBoardTransport, lanTransport } = await import('../lib/transport.ts')
  const { reportShown } = await import('./shown.ts')
  const calls: any[] = []
  setBoardTransport({ relay, fetch: (p, o) => {
    calls.push({ path: p, body: JSON.parse(String(o?.body ?? '{}')) })
    return Promise.resolve(new Response('{}'))
  } })
  const frames: (() => void)[] = []
  ;(globalThis as any).requestAnimationFrame = (cb: () => void) => { frames.push(cb); return frames.length }
  try {
    reportShown(2, 41)
    assert.equal(calls.length, 0, 'nothing before the browser painted')
    frames.shift()!()
    assert.equal(calls.length, 0, 'one frame is not yet a paint')
    frames.shift()!()
    await new Promise((r) => setTimeout(r, 5))           // the response lands: a round trip is known
    reportShown(3, 42)
    frames.shift()!(); frames.shift()!()
    return calls
  } finally {
    delete (globalThis as any).requestAnimationFrame
    setBoardTransport(lanTransport())
  }
}

test('reportShown posts after two animation frames, the second with the first one\'s round trip', async () => {
  const calls = await run(false)
  assert.equal(calls.length, 2)
  assert.equal(calls[0].path, '/client/shown')
  assert.equal(calls[0].body.held_n, 2)
  assert.equal(calls[0].body.rev, 41)
  assert.equal(calls[0].body.hosted, false)
  assert.equal(typeof calls[0].body.paint_ms, 'number')
  assert.equal(typeof calls[1].body.rtt_ms, 'number', 'the previous report\'s round trip rides along')
})

test('the hosted page reports too, marked hosted', async () => {
  const calls = await run(true)
  assert.equal(calls.length, 2)
  assert.equal(calls[0].body.hosted, true)
})

// a real board answers /poll lean, so a dart reaches the screen through the rev-gap
// re-read of /status, and every paint goes through the visit row. One helper there reports it.
async function noted(steps: [number, number, string | null][]): Promise<any[]> {
  const { setBoardTransport, lanTransport } = await import('../lib/transport.ts')
  const { noteDartsOnScreen, resetDartsOnScreen } = await import('./shown.ts')
  const calls: any[] = []
  setBoardTransport({ relay: false, fetch: (_p, o) => {
    calls.push(JSON.parse(String(o?.body ?? '{}')))
    return Promise.resolve(new Response('{}'))
  } })
  delete (globalThis as any).requestAnimationFrame
  resetDartsOnScreen()
  try {
    let rev = 1
    for (const [own, relayed, src] of steps) noteDartsOnScreen(own, relayed, rev++, src)
    return calls
  } finally {
    setBoardTransport(lanTransport())
  }
}

test('the visit row reports each new dart once, never the darts already there at load', async () => {
  const calls = await noted([[2, 0, 'step3'], [2, 0, 'step3'], [3, 0, 'step3'], [0, 0, null], [1, 0, 'model']])
  assert.deepEqual(calls.map((c) => c.held_n), [3, 1])
  assert.ok(calls.every((c) => !c.relayed))
})

test('a dart a person typed in is no paint report', async () => {
  const calls = await noted([[0, 0, null], [1, 0, 'manual-add'], [2, 0, 'missed-board'], [3, 0, 'step3']])
  assert.deepEqual(calls.map((c) => c.held_n), [3])
})

test('the opponent\'s darts are reported apart, marked relayed', async () => {
  const calls = await noted([[0, 0, null], [0, 1, 'hub'], [0, 2, 'hub'], [1, 0, 'step3']])
  assert.deepEqual(calls.map((c) => [c.held_n, !!c.relayed]), [[1, true], [2, true], [1, false]])
})
