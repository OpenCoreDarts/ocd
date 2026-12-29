import { test } from 'node:test'
import assert from 'node:assert/strict'
import { relayTransport, stillKeyFor, stillQueue } from './relay_transport.ts'

const reply = (s: number, body: unknown, h = { 'content-type': 'application/json' }) =>
  JSON.stringify({ s, h, b: typeof body === 'string' ? body : JSON.stringify(body) })

test('GET with query becomes one board.http RPC and a real Response', async () => {
  const seen: any[] = []
  const t = relayTransport(async (dest, method, payload) => { seen.push([dest, method, JSON.parse(payload)]); return reply(200, { rev: 5 }) }, 'board-1')
  const r = await t.fetch('/poll?dirty=1')
  assert.equal(r.status, 200); assert.equal((await r.json()).rev, 5)
  assert.deepEqual(seen, [['board-1', 'board.http', { m: 'GET', p: '/poll', q: 'dirty=1', b: null, h: {} }]])
})

test('POST forwards body and content-type', async () => {
  let got: any
  const t = relayTransport(async (_d, _m, p) => { got = JSON.parse(p); return reply(200, { ok: true }) }, 'b')
  await t.fetch('/review/correct', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ idx: 0 }) })
  assert.equal(got.m, 'POST'); assert.equal(got.b, '{"idx":0}'); assert.equal(got.h['content-type'], 'application/json')
})

test('a 403 from the board reaches req() as a printable detail', async () => {
  const t = relayTransport(async () => reply(403, { detail: 'not relayed: GET /identity/status' }), 'b')
  const r = await t.fetch('/identity/status')
  assert.equal(r.status, 403); assert.match((await r.json()).detail, /not relayed/)
})

test('non-JSON bodies pass through with their content-type', async () => {
  const t = relayTransport(async () => reply(200, ':root{--x:1}', { 'content-type': 'text/css' }), 'b')
  const r = await t.fetch('/theme.css')
  assert.equal(r.headers.get('content-type'), 'text/css'); assert.equal(await r.text(), ':root{--x:1}')
})

test('an oversize request is refused locally with 413', async () => {
  const t = relayTransport(async () => { throw new Error('must not be called') }, 'b')
  const r = await t.fetch('/throw', { method: 'POST', body: 'x'.repeat(16 * 1024) })
  assert.equal(r.status, 413)
})

test('a tunnel 504/502 is "reconnecting" with its status kept — not a 409 refusal', async () => {
  const { HubRequestError } = await import('./hub_errors.ts')
  for (const s of [504, 502]) {
    const t = relayTransport(async () => { throw new HubRequestError('board did not answer', s) }, 'b')
    const r = await t.fetch('/poll')
    assert.equal(r.status, 504)
    assert.match((await r.json()).detail, /reconnecting/)
  }
  const t = relayTransport(async () => { throw new HubRequestError('no board seated for you', 409) }, 'b')
  const r = await t.fetch('/poll')
  assert.equal(r.status, 409)
  assert.match((await r.json()).detail, /no board seated/)
})

test('an RPC failure becomes a 409 carrying the board its own words', async () => {
  const t = relayTransport(async () => { throw new Error('board not empty (visit in progress)') }, 'b')
  const r = await t.fetch('/status')
  assert.equal(r.status, 409); assert.match((await r.json()).detail, /visit in progress/)
})

test('calibrate live uses board.still, not board.http', async () => {
  const seen: string[] = []
  const q = stillQueue()
  const jpeg = new Uint8Array([0xff, 0xd8, 0x01])
  const t = relayTransport(async () => { throw new Error('board.http must not run') }, 'board-1', {
    rpc: async (dest, method, payload) => {
      seen.push(dest, method, payload)
      q.push('0.jpg', new Response(jpeg, { headers: { 'content-type': 'image/jpeg', 'x-cal-ok': '1' } }))
      return JSON.stringify({ ok: true, h: { 'x-cal-ok': '1' } })
    },
    waitStill: (k, ms) => q.waitStill(k, ms),
  })
  const r = await t.fetch('/calibrate/live/0.jpg')
  assert.equal(r.status, 200)
  assert.equal(r.headers.get('x-cal-ok'), '1')
  assert.deepEqual(new Uint8Array(await r.arrayBuffer()), jpeg)
  assert.equal(seen[0], 'board-1')
  assert.equal(seen[1], 'board.still')
  assert.match(seen[2], /calibrate\/live\/0\.jpg/)
})

test('a lost still does not leave a waiter that eats the next frame', async () => {
  const q = stillQueue()
  await assert.rejects(q.waitStill('0.jpg', 5).promise, /timed out/)
  const jpeg = new Uint8Array([0xff, 0xd8])
  q.push('0.jpg', new Response(jpeg))
  const r = await q.waitStill('0.jpg', 50).promise  // the fresh request gets it
  assert.deepEqual(new Uint8Array(await r.arrayBuffer()), jpeg)
})

test('stills are keyed by camera: cam1 never receives cam0 frame', async () => {
  const q = stillQueue()
  const p1 = q.waitStill('1.jpg', 100).promise
  q.push('0.jpg', new Response(new Uint8Array([0])))
  const r0 = await q.waitStill('0.jpg', 100).promise
  assert.equal((await r0.arrayBuffer()).byteLength, 1)
  q.push('1.jpg', new Response(new Uint8Array([1, 1])))
  assert.equal((await (await p1).arrayBuffer()).byteLength, 2)
})

// ── calibrating from the site ──────────────────────────────────────────────

test('every camera-bytes path is a still, and nothing else is', () => {
  assert.equal(stillKeyFor('/calibrate/live/0.jpg', 'GET'), '0.jpg')
  assert.equal(stillKeyFor('/camera/0.jpg', 'GET'), 'camera-0.jpg')
  assert.equal(stillKeyFor('/camera/2/overlay.jpg', 'GET'), 'camera-2-overlay.jpg')
  // a board may have more than three cameras
  assert.equal(stillKeyFor('/camera/3.jpg', 'GET'), 'camera-3.jpg')
  assert.equal(stillKeyFor('/camera/3/overlay.jpg', 'GET'), 'camera-3-overlay.jpg')
  assert.equal(stillKeyFor('/calibrate/live/3.jpg', 'GET'), '3.jpg')
  assert.equal(stillKeyFor('/calibrate/overlay/1/stage3_blueprint', 'GET'),
    'overlay-1-stage3_blueprint.png')
  assert.equal(stillKeyFor('/calibrate/orientation/preview', 'GET'),
    'orientation-preview.json')
  // not stills
  assert.equal(stillKeyFor('/poll', 'GET'), null)
  assert.equal(stillKeyFor('/camera/x.jpg', 'GET'), null)
  assert.equal(stillKeyFor('/camera/123.jpg', 'GET'), null)
  assert.equal(stillKeyFor('/calibrate/overlay/0/stage9_secret', 'GET'), null)
  assert.equal(stillKeyFor('/motion.jpg', 'GET'), null)
  // a write is never a still, whatever the path looks like
  assert.equal(stillKeyFor('/camera/0.jpg', 'POST'), null)
})

test('the still key never collides — a raw frame must not answer a solved one', () => {
  const paths = ['/calibrate/live/0.jpg', '/calibrate/live/1.jpg', '/calibrate/live/2.jpg',
    '/camera/0.jpg', '/camera/1.jpg', '/camera/2.jpg',
    '/camera/0/overlay.jpg', '/camera/1/overlay.jpg', '/camera/2/overlay.jpg',
    '/calibrate/overlay/0/stage3_blueprint', '/calibrate/overlay/1/stage3_blueprint',
    '/calibrate/overlay/0/stage2_wires', '/calibrate/orientation/preview']
  const keys = paths.map(p => stillKeyFor(p, 'GET'))
  assert.equal(keys.includes(null), false)
  assert.equal(new Set(keys).size, keys.length)
})

test('a camera frame rides board.still, not the tunnel that 403s it', async () => {
  const q = stillQueue()
  const jpeg = new Uint8Array([0xff, 0xd8, 0x09])
  let asked: any
  const t = relayTransport(async () => { throw new Error('board.http must not run') }, 'board-1', {
    rpc: async (_d, method, payload) => {
      asked = [method, JSON.parse(payload)]
      q.push('camera-1.jpg', new Response(jpeg, { headers: { 'content-type': 'image/jpeg', 'x-cal': 'saved' } }))
      return JSON.stringify({ ok: true })
    },
    waitStill: (k, ms) => q.waitStill(k, ms),
  })
  const r = await t.fetch('/camera/1.jpg?t=99', { cache: 'no-store' })
  assert.equal(r.status, 200)
  assert.equal(r.headers.get('x-cal'), 'saved')
  assert.deepEqual(new Uint8Array(await r.arrayBuffer()), jpeg)
  assert.equal(asked[0], 'board.still')
  assert.equal(asked[1].p, '/camera/1.jpg')
  assert.equal(asked[1].q, 't=99')
})

test('the orientation preview carries its k-overrides — the arrows must move it', async () => {
  const q = stillQueue()
  let asked: any
  const t = relayTransport(async () => { throw new Error('board.http must not run') }, 'b', {
    rpc: async (_d, _m, payload) => {
      asked = JSON.parse(payload)
      q.push('orientation-preview.json', new Response(JSON.stringify({ cams: { 0: { k: 3 } } }),
        { headers: { 'content-type': 'application/json' } }))
      return JSON.stringify({ ok: true })
    },
    waitStill: (k, ms) => q.waitStill(k, ms),
  })
  const r = await t.fetch('/calibrate/orientation/preview?k0=3&k1=0&k2=7')
  assert.equal(asked.p, '/calibrate/orientation/preview')
  assert.equal(asked.q, 'k0=3&k1=0&k2=7')
  assert.equal((await r.json()).cams[0].k, 3)
})

test('an RPC failure on a still is a 409 and leaves no waiter behind', async () => {
  const q = stillQueue()
  const t = relayTransport(async () => { throw new Error('no') }, 'b', {
    rpc: async () => { throw new Error('not your seat') },
    waitStill: (k, ms) => q.waitStill(k, ms),
  })
  const r = await t.fetch('/calibrate/live/2.jpg')
  assert.equal(r.status, 409)
  assert.match((await r.json()).detail, /not your seat/)
  q.push('2.jpg', new Response(new Uint8Array([7])))
  assert.equal((await (await q.waitStill('2.jpg', 50).promise).arrayBuffer()).byteLength, 1)
})
