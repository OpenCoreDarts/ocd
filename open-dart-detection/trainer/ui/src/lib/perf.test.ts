import { test } from 'node:test'
import assert from 'node:assert/strict'
import { lanTransport, setBoardTransport } from './transport.ts'
import { setPerfEnabled, recordDrag, flush } from './perf.ts'

test('a refused speed report never reaches the player', async () => {
  const msg = { textContent: '' }
  const g = globalThis as any
  const prev = { document: g.document, window: g.window }
  g.document = { getElementById: (id: string) => (id === 'msg' ? msg : null) }
  g.window = { setTimeout: () => 0 }
  let asked = 0
  setBoardTransport({
    relay: true,
    fetch: async () => { asked++; return new Response(JSON.stringify({ detail: 'not relayed: POST /perf/client' }),
      { status: 403, headers: { 'content-type': 'application/json' } }) },
  })
  try {
    setPerfEnabled(true)
    recordDrag('tap', 10, 0, 5)
    await flush()
    assert.equal(asked, 1, 'the report was attempted')
    assert.equal(msg.textContent, '', 'and its refusal stayed off the status line')
  } finally {
    setPerfEnabled(false)
    g.document = prev.document; g.window = prev.window
    setBoardTransport(lanTransport())
  }
})
