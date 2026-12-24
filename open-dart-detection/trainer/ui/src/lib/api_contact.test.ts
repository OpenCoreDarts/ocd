import { test } from 'node:test'
import assert from 'node:assert/strict'
import { lanTransport, setBoardTransport } from './transport.ts'
import { provesContact, req } from './api.ts'
import { st } from './state.ts'

function jsonRes(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

function withMsg(fn: (msg: { textContent: string }) => Promise<void>): Promise<void> {
  const msg = { textContent: '' }
  const g = globalThis as any
  const prev = g.document
  g.document = { getElementById: (id: string) => (id === 'msg' ? msg : null) }
  return fn(msg).finally(() => { g.document = prev; setBoardTransport(lanTransport()) })
}

test('hosted: a tunnel 504 does NOT count as contact, so the no-contact banner can fire', async () => {
  await withMsg(async (msg) => {
    setBoardTransport({ relay: true, fetch: async () => jsonRes(504, { detail: 'reconnecting — your board is not answering' }) })
    st.LAST_CONTACT_TS = 12345
    assert.equal(await req('/status'), null)
    assert.equal(st.LAST_CONTACT_TS, 12345)          // untouched
    assert.match(msg.textContent, /not answering/)   // and the tablet reads a sentence, not "504"
  })
})

test('hosted: a 409 refusal IS contact (the board answered) — only 502/504 are withheld', async () => {
  await withMsg(async () => {
    setBoardTransport({ relay: true, fetch: async () => jsonRes(409, { detail: 'not your seat' }) })
    st.LAST_CONTACT_TS = 12345
    await req('/status')
    assert.notEqual(st.LAST_CONTACT_TS, 12345)
  })
})

test('LAN: a 504 from the board itself still proves the board is there', () => {
  setBoardTransport(lanTransport())
  assert.equal(provesContact({ status: 504 }), true)
  setBoardTransport({ relay: true, fetch: async () => new Response('') })
  assert.equal(provesContact({ status: 504 }), false)
  assert.equal(provesContact({ status: 502 }), false)
  assert.equal(provesContact({ status: 200 }), true)
  setBoardTransport(lanTransport())
})
