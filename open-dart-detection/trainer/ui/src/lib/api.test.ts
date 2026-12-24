import { test } from 'node:test'
import assert from 'node:assert/strict'
import { lanTransport, setBoardTransport } from './transport.ts'
import { boardJson, req, rosterPlayers } from './api.ts'

function jsonRes(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

/** req() writes #msg via $('msg'); node --test has no DOM. */
function withMsg(fn: (msg: { textContent: string }) => Promise<void>): Promise<void> {
  const msg = { textContent: '' }
  const g = globalThis as any
  const prev = g.document
  g.document = { getElementById: (id: string) => (id === 'msg' ? msg : null) }
  return fn(msg).finally(() => {
    g.document = prev
    setBoardTransport(lanTransport())
  })
}

test('a 403 JSON detail reaches #msg — hosted denials are not "server error 403"', async () => {
  await withMsg(async (msg) => {
    setBoardTransport({
      relay: true,
      fetch: async () => jsonRes(403, { detail: 'not relayed: GET /stats/board' }),
    })
    assert.equal(await req('/stats/board'), null)
    assert.match(msg.textContent, /not relayed/)
  })
})

test('a 413 JSON detail reaches #msg — oversize live-lane refusals are printable', async () => {
  await withMsg(async (msg) => {
    setBoardTransport({
      relay: true,
      fetch: async () => jsonRes(413, { detail: 'request too large for the live lane' }),
    })
    assert.equal(await req('/throw', { method: 'POST' }), null)
    assert.match(msg.textContent, /too large/)
  })
})

test('a 409 JSON detail still reaches #msg', async () => {
  await withMsg(async (msg) => {
    setBoardTransport({
      fetch: async () => jsonRes(409, { detail: 'board not empty (visit in progress)' }),
    })
    assert.equal(await req('/throw', { method: 'POST' }), null)
    assert.match(msg.textContent, /visit in progress/)
  })
})

test('a 200 JSON body is returned and #msg is left alone', async () => {
  await withMsg(async (msg) => {
    msg.textContent = 'ok'
    setBoardTransport({
      fetch: async () => jsonRes(200, { rev: 5, modes: ['x01'] }),
    })
    assert.deepEqual(await req('/games'), { rev: 5, modes: ['x01'] })
    assert.equal(msg.textContent, 'ok')
  })
})

test('boardJson: a transport failure is status 0, never throws, never writes #msg', async () => {
  await withMsg(async (msg) => {
    msg.textContent = 'untouched'
    setBoardTransport({ fetch: async () => { throw new TypeError('Failed to fetch') } })
    assert.deepEqual(await boardJson('/status'), { ok: false, status: 0, body: undefined, detail: null })
    assert.equal(msg.textContent, 'untouched')
  })
})

test('boardJson: a refusal keeps its status, body and detail', async () => {
  await withMsg(async () => {
    setBoardTransport({ fetch: async () => jsonRes(400, { detail: 'no group joined on this board' }) })
    const out = await boardJson('/leaderboard?scope=group')
    assert.equal(out.ok, false)
    assert.equal(out.status, 400)
    assert.equal(out.detail, 'no group joined on this board')
  })
})

test('req: network failure and a non-JSON 200 both say network error and return null', async () => {
  await withMsg(async (msg) => {
    setBoardTransport({ fetch: async () => { throw new TypeError('Failed to fetch') } })
    assert.equal(await req('/status'), null)
    assert.match(msg.textContent, /network/)
    msg.textContent = ''
    setBoardTransport({ fetch: async () => new Response('<html>', { status: 200 }) })
    assert.equal(await req('/status'), null)
    assert.match(msg.textContent, /network/)
  })
})

test('rosterPlayers: [] means no players, null means the board did not answer', async () => {
  await withMsg(async () => {
    setBoardTransport({ fetch: async () => jsonRes(200, { players: [] }) })
    assert.deepEqual(await rosterPlayers(), [])
    setBoardTransport({ fetch: async () => jsonRes(200, { players: [{ name: 'ann', color: 'tomato' }] }) })
    assert.deepEqual(await rosterPlayers(), [{ name: 'ann', color: 'tomato' }])
    setBoardTransport({ fetch: async () => jsonRes(500, { detail: 'boom' }) })
    assert.equal(await rosterPlayers(), null)
    setBoardTransport({ fetch: async () => { throw new TypeError('Failed to fetch') } })
    assert.equal(await rosterPlayers(), null)
  })
})
