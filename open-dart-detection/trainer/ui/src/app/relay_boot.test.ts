import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  LANE_DOWN_MSG, LANE_RETRY_CAP_MS, laneBackoffMs, relayBoot, revGate, seatIndexFor,
  setLaneStatus, showVisitWarp, viewerNpub, warpSourceFilter,
} from './relay_boot.ts'
import { relayTransport } from '../lib/online/relay_transport.ts'

/** relayBoot arms the safety poll floor; a live interval would hold the test runner open. */
function withStubbedInterval<T>(fn: () => Promise<T>): Promise<T> {
  const real = globalThis.setInterval
  ;(globalThis as any).setInterval = () => 0
  return fn().finally(() => { (globalThis as any).setInterval = real })
}

const SEATS = [
  { rig_id: 'rigA', board_identity: 'board-rigA', caps: [] },
  { rig_id: 'rigB', board_identity: 'board-rigB', caps: [] },
]

function deps(over: Partial<Parameters<typeof relayBoot>[0]> & { npub?: string } = {}) {
  const npub = over.npub ?? 'npub1bbb'
  const seen: any = { errors: [], ticks: 0, onData: null as any, identity: '' }
  const d: any = {
    hubJson: async (u: string, _init?: { method?: string; body?: string }) => (
      u.includes('/board-http')
        ? { s: 200, h: { 'content-type': 'application/json' }, b: '{"ok":true}' }
        : u.includes('/live-token')
        ? { url: 'wss://lk', token: 'jwt', identity: `${npub}.conn1234`, role: 'member' }
        : { seats: SEATS, player_npubs: ['npub1aaa', 'npub1bbb'], room_id: 'room-1' }),
    connect: async (_u: string, _t: string, onData: any) => {
      seen.onData = onData
      return { close() {}, performRpc: async (dest: string) => { seen.identity = dest; return '{}' } }
    },
    matchId: 'm1',
    connId: 'conn1234',
    onTick: () => { seen.ticks++ },
    onError: (m: string, extra?: any) => { seen.errors.push(m); seen.extra = extra },
    ...over,
  }
  delete d.npub
  return { d, seen }
}

test('the SECOND seat still requires the SECOND board to be seated', async () => {
  const { d, seen } = deps({ npub: 'npub1bbb' })       // seat 1
  const ok = await withStubbedInterval(() => relayBoot(d))
  assert.equal(ok, true)
  assert.deepEqual(seen.errors, [])
})

test('seat 0 still boots when board 0 is seated', async () => {
  const { d, seen } = deps({ npub: 'npub1aaa' })
  assert.equal(await withStubbedInterval(() => relayBoot(d)), true)
  assert.deepEqual(seen.errors, [])
})

test('a successful boot remembers the match room so New match can leave to the lobby', async () => {
  const { hostedRoomHref, setHostedRoomId } = await import('../lib/online/hosted_player.ts')
  setHostedRoomId('')
  const { d } = deps({ npub: 'npub1aaa' })
  assert.equal(await withStubbedInterval(() => relayBoot(d)), true)
  assert.equal(hostedRoomHref(), '/r/room-1')
  setHostedRoomId('')
})

test('a viewer with no seat fails loudly instead of looping on 409s', async () => {
  const { d, seen } = deps({ npub: 'npub1zzz' })
  assert.equal(await withStubbedInterval(() => relayBoot(d)), false)
  assert.match(seen.errors[0], /not seated/)
  // the overlay must offer the room's claim card and hide End match (it would 403)
  assert.deepEqual(seen.extra, { roomId: 'room-1', seated: false })
  const { hostedBootChrome, claimSeatHref } = await import('../lib/online/hosted_boot_chrome.ts')
  const c = hostedBootChrome('error', seen.extra)
  assert.equal(c.showEnd, false)
  assert.equal(c.claimHref, '/r/room-1')
  assert.equal(claimSeatHref({ seated: false }), null)          // no room known → no link
  assert.equal(hostedBootChrome('error', { roomId: 'room-1', retryable: true }).showEnd, true)
})

test('a spectator token carries no npub — say so, do not guess a board', async () => {
  const { d, seen } = deps({
    hubJson: async (u: string) => (
      u.includes('/live-token')
        ? { url: 'wss://lk', token: 'jwt', identity: 'spec.conn1234', role: 'spectator' }
        : { seats: SEATS, player_npubs: ['npub1aaa', 'npub1bbb'], room_id: 'room-1' }),
  } as any)
  assert.equal(await withStubbedInterval(() => relayBoot(d)), false)
  assert.match(seen.errors[0], /sign in/)
})

test('play still boots when live-lane connect throws — board.http rides the hub', async () => {
  const { d, seen } = deps({
    connect: async () => { throw new Error('ice failed') },
  })
  assert.equal(await withStubbedInterval(() => relayBoot(d)), true)
  assert.deepEqual(seen.errors, [])
  const { boardFetch } = await import('../lib/transport.ts')
  const r = await boardFetch('/games')
  assert.equal(r.status, 200)
})

test('boot does not wait for the live lane — /games rides the hub immediately', async () => {
  let connectFinished = false
  let release: () => void = () => {}
  const lane = new Promise<void>(r => { release = r })   // the lane connects only when released
  const { d } = deps({
    connect: async () => {
      await lane
      connectFinished = true
      return { close() {}, performRpc: async () => { throw new Error('no rpc') } }
    },
  })
  assert.equal(await withStubbedInterval(() => relayBoot(d)), true)
  assert.equal(connectFinished, false)
  const { boardFetch } = await import('../lib/transport.ts')
  const r = await boardFetch('/games')
  assert.equal(r.status, 200)
  release()
})

test('a same-rev tick does NOT kick the poll (the self-sustaining-loop damper)', async () => {
  const { d, seen } = deps()
  assert.equal(await withStubbedInterval(() => relayBoot(d)), true)
  seen.onData('board.tick', { match_id: 'm1', rev: 7 })
  assert.equal(seen.ticks, 1)                       // first rev seen: read once
  seen.onData('board.tick', { match_id: 'm1', rev: 7 })
  seen.onData('board.tick', { match_id: 'm1', rev: 7 })
  assert.equal(seen.ticks, 1)                       // rev did not move: silent
  seen.onData('board.tick', { match_id: 'm1', rev: 8 })
  assert.equal(seen.ticks, 2)                       // rev moved: read again
  seen.onData('board.tick', { match_id: 'm1' })     // no rev at all: never kick
  seen.onData('match.held', { rev: 99 })            // a different topic: not our nudge
  assert.equal(seen.ticks, 2)
})

test('viewerNpub / seatIndexFor read the honest hub fields', () => {
  assert.equal(viewerNpub({ role: 'member', identity: 'NPUB1AbC.tab7' }), 'npub1abc')
  assert.equal(viewerNpub({ role: 'spectator', identity: 'spec.tab7' }), '')
  assert.equal(viewerNpub(null), '')
  assert.equal(seatIndexFor(['npub1aaa', 'npub1bbb'], 'npub1bbb'), 1)
  assert.equal(seatIndexFor([null, 'npub1bbb'], 'npub1bbb'), 1)
  assert.equal(seatIndexFor(['npub1aaa', null], 'npub1bbb'), -1)
  assert.equal(seatIndexFor(undefined, 'npub1bbb'), -1)
})

test('revGate ignores a missing or non-numeric rev', () => {
  const g = revGate()
  assert.equal(g({}), false)
  assert.equal(g({ rev: 'x' }), false)
  assert.equal(g(null), false)
  assert.equal(g({ rev: 3 }), true)
  assert.equal(g({ rev: 3 }), false)
})

test('revGate is per publisher: interleaved A/B ticks do not defeat the damper', () => {
  const g = revGate()
  assert.equal(g({ rev: 1 }, 'board-a'), true)
  assert.equal(g({ rev: 7 }, 'board-b'), true)
  assert.equal(g({ rev: 1 }, 'board-a'), false)   // A unchanged
  assert.equal(g({ rev: 7 }, 'board-b'), false)   // B unchanged
  assert.equal(g({ rev: 2 }, 'board-a'), true)
  assert.equal(g({}, 'board-a'), false)
})

test('a connect throw is not fatal — the hub tunnel still plays', async () => {
  const { d, seen } = deps({
    connect: async () => { throw new Error('could not establish pc connection') },
  } as any)
  assert.equal(await withStubbedInterval(() => relayBoot(d)), true)
  assert.deepEqual(seen.errors, [])
})

test('no board seated is retryable and names the room so the overlay can leave', async () => {
  const { d, seen } = deps({
    hubJson: async () => ({
      seats: [{}, {}],
      player_npubs: ['npub1aaa', 'npub1bbb'],
      room_id: 'club-9',
    }),
  } as any)
  assert.equal(await withStubbedInterval(() => relayBoot(d)), false)
  assert.match(seen.errors[0], /No board is playing this match yet.*Play on my board/)
  assert.deepEqual(seen.extra, { roomId: 'club-9', retryable: true })
})

test('relayTransport is what relayBoot installs — geometry reaches the board RPC', async () => {
  const t = relayTransport(async (_d, m) => JSON.stringify({
    s: 200, h: { 'content-type': 'application/json' }, b: JSON.stringify({ method: m }),
  }), 'board-rigB')
  assert.equal((await (await t.fetch('/board-geometry')).json()).method, 'board.http')
})

test('a still from another participant is ignored; the board\'s own is served', async () => {
  const { boardFetch } = await import('../lib/transport.ts')
  const handlers: Record<string, (reader: any, info: { identity: string }) => void> = {}
  const { d } = deps({
    npub: 'npub1bbb',
    connect: async () => ({
      close() {},
      performRpc: async () => '{"ok":true}',
      registerByteStreamHandler: (topic: string, cb: any) => { handlers[topic] = cb },
    }),
  } as any)
  assert.equal(await withStubbedInterval(() => relayBoot(d)), true)
  await yieldIO()
  const reader = (bytes: number[]) => ({
    info: { name: '0.jpg', mimeType: 'image/jpeg', attributes: {} },
    readAll: async () => [new Uint8Array(bytes)],
  })
  const still = handlers['board.still']!
  const pending = boardFetch('/calibrate/live/0.jpg')
  still(reader([9, 9, 9]), { identity: 'npub1aaa.tab' })   // the opponent's tablet
  still(reader([1]), { identity: 'board-rigB' })           // seat 1's board
  const r = await pending
  assert.equal(r.status, 200)
  assert.equal((await r.arrayBuffer()).byteLength, 1)
})

/** showVisitWarp feeds the recap's #recap-warp (the live view is the #dart-crops cover).
 * node --test has no DOM. Records every img.src set. */
function withWarpDom<T>(fn: (painted: string[]) => Promise<T>): Promise<T> {
  const painted: string[] = []
  const g = globalThis as any
  const prev = g.document
  const cls = () => ({ add() {}, remove() {}, toggle() {}, contains: () => true })
  const img = { set src(v: string) { painted.push(v) }, onload: null as any }
  const el = { classList: cls(), onclick: null as any }
  g.document = {
    getElementById: (id: string) => (id === 'recap-warp' ? el : id === 'recap-warp-img' ? img : null),
  }
  return fn(painted).finally(() => { g.document = prev })
}

/** Let pending promise callbacks run — setImmediate is outside mock.timers' default reach here. */
const yieldIO = () => new Promise<void>(r => setImmediate(r))

test('the visit warp renders from the OPPONENT board, not from a stranger; stills stay own-board', async (t) => {
  // The warp card's auto-hide and the safety tick run on mocked clocks: nothing real waits.
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] })
  t.after(() => t.mock.timers.reset())
  await withWarpDom(async (painted) => {
    const handlers: Record<string, (reader: any, info: { identity: string }) => void> = {}
    const { d } = deps({
      npub: 'npub1bbb',                                     // seat 1 → own board-rigB, opponent board-rigA
      connect: async () => ({
        close() {},
        performRpc: async () => '{"ok":true}',
        registerByteStreamHandler: (topic: string, cb: any) => { handlers[topic] = cb },
      }),
    } as any)
    assert.equal(await relayBoot(d), true)
    await yieldIO()
    const reader = (bytes: number[], name = 'visit.jpg') => ({
      info: { name, mimeType: 'image/jpeg', attributes: {} },
      readAll: async () => [new Uint8Array(bytes)],
    })
    const warp = handlers['board.still/visit.warp']!
    warp(reader([1]), { identity: 'board-rigA' })          // the opponent's board: this is the point
    await yieldIO()
    assert.equal(painted.length, 1)
    warp(reader([2]), { identity: 'npub1aaa.tab' })        // a tablet in the room
    warp(reader([3]), { identity: 'spec.conn9' })          // a spectator
    await yieldIO()
    assert.equal(painted.length, 1)
    // A board this tab did not know at boot: the opponent's board that seated after this
    // page opened, or one that re-seated. Only the two seated boards hold a token for this
    // room, so any board here is one of them.
    warp(reader([4]), { identity: 'board-rigZ' })
    await yieldIO()
    assert.equal(painted.length, 2)
    warp(reader([5]), { identity: 'board-rigB' })          // own board (checkout recap)
    await yieldIO()
    assert.equal(painted.length, 3)
    // a calibrate still from the opponent's board is NOT ours to serve
    const { boardFetch, setBoardTransport, lanTransport } = await import('../lib/transport.ts')
    const still = handlers['board.still']!
    let served = false
    const pending = boardFetch('/calibrate/live/0.jpg').then(() => { served = true })
    still(reader([9], '0.jpg'), { identity: 'board-rigA' })
    await yieldIO()
    assert.equal(served, false)
    still(reader([1], '0.jpg'), { identity: 'board-rigB' })
    await pending
    assert.equal(served, true)
    setBoardTransport(lanTransport())
    t.mock.timers.tick(8000)                               // the card's timer ends under this clock
  })
})

test('three tunnel 504s in a row → "Your board is not answering" once, retryable; recovery clears it', async () => {
  const { HubRequestError, TUNNEL_DEAD_AFTER } = await import('../lib/online/hub_errors.ts')
  let down = true
  let recovered = 0
  const { d, seen } = deps({
    hubJson: async (u: string, _init?: any) => {
      if (u.includes('/board-http')) {
        if (down) throw new HubRequestError('board did not answer', 504)
        return { s: 200, h: { 'content-type': 'application/json' }, b: '{"ok":true}' }
      }
      if (u.includes('/live-token')) return { url: 'wss://lk', token: 'jwt', identity: 'npub1bbb.conn1234', role: 'member' }
      return { seats: SEATS, player_npubs: ['npub1aaa', 'npub1bbb'], room_id: 'room-1' }
    },
    onRecovered: () => { recovered++ },
  } as any)
  assert.equal(await withStubbedInterval(() => relayBoot(d)), true)
  const { boardFetch, setBoardTransport, lanTransport } = await import('../lib/transport.ts')
  for (let i = 0; i < TUNNEL_DEAD_AFTER - 1; i++) {
    const r = await boardFetch('/poll')
    assert.equal(r.status, 504)                          // "reconnecting", quietly
    assert.deepEqual(seen.errors, [])
  }
  await boardFetch('/poll')
  assert.deepEqual(seen.errors, ['Your board is not answering'])
  assert.deepEqual(seen.extra, { roomId: 'room-1', retryable: true })
  await boardFetch('/poll')
  assert.equal(seen.errors.length, 1)                    // said once per outage
  down = false
  assert.equal((await boardFetch('/poll')).status, 200)
  assert.equal(recovered, 1)
  setBoardTransport(lanTransport())
})

test('a hub refusal on /state is shown in the hub\'s words', async () => {
  const { HubRequestError } = await import('../lib/online/hub_errors.ts')
  const { d, seen } = deps({
    hubJson: async () => { throw new HubRequestError('this match no longer exists on ocdarts.com', 404) },
  } as any)
  assert.equal(await withStubbedInterval(() => relayBoot(d)), false)
  assert.match(seen.errors[0], /no longer exists/)
  const plain = deps({ hubJson: async () => { throw new TypeError('fetch failed') } } as any)
  assert.equal(await withStubbedInterval(() => relayBoot(plain.d)), false)
  assert.match(plain.seen.errors[0], /cannot reach/)
})

test('warpSourceFilter: a board passes even when no opponent was seated at boot; a tablet never', () => {
  // Go seats both boards at once and this page often opens first.
  // An opponent not seated yet was dropped, and the recap showed the previous visit.
  const f = warpSourceFilter('board-me', undefined)
  assert.equal(f({ identity: 'board-me' }), true)
  assert.equal(f({ identity: 'board-them' }), true)
  assert.equal(f({ identity: 'undefined' }), false)
  assert.equal(f({ identity: 'npub1aaa.conn1' }), false)
  assert.equal(warpSourceFilter('board-me', 'board-them')({ identity: 'board-them' }), true)
  assert.equal(warpSourceFilter('board-me', 'board-them')({ identity: 'someone-else' }), false)
})

test('the opponent board that seats AFTER this tab booted still paints its visit warp', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] })
  t.after(() => t.mock.timers.reset())
  await withWarpDom(async (painted) => {
    const handlers: Record<string, (reader: any, info: { identity: string }) => void> = {}
    const { d } = deps({
      npub: 'npub1bbb',
      hubJson: async (u: string) => (
        u.includes('/board-http')
          ? { s: 200, h: { 'content-type': 'application/json' }, b: '{"ok":true}' }
          : u.includes('/live-token')
          ? { url: 'wss://lk', token: 'jwt', identity: 'npub1bbb.conn1234', role: 'member' }
          // seat 0's board has not reported in yet: Go seated both, ours acked first
          : { seats: [{ rig_id: 'rigA', board_identity: null, caps: [] }, SEATS[1]],
              player_npubs: ['npub1aaa', 'npub1bbb'], room_id: 'room-1' }),
      connect: async () => ({
        close() {},
        performRpc: async () => '{"ok":true}',
        registerByteStreamHandler: (topic: string, cb: any) => { handlers[topic] = cb },
      }),
    } as any)
    assert.equal(await relayBoot(d), true)
    await yieldIO()
    const reader = (bytes: number[]) => ({
      info: { name: 'visit.jpg', mimeType: 'image/jpeg', attributes: {} },
      readAll: async () => [new Uint8Array(bytes)],
    })
    handlers['board.still/visit.warp']!(reader([1]), { identity: 'board-rigA' })
    await yieldIO()
    assert.equal(painted.length, 1, 'the opponent board that seated later is heard')
    t.mock.timers.tick(8000)
  })
})

// ── the live lane going down, and coming back ──────────────────────────────
//
// `onDown` was an empty function. A dropped lane left this tab holding a dead RPC
// port, so every still turned into a bare 409, the visit warp stopped arriving, and
// nothing on screen said the live view had gone — play kept working over the tunnel,
// which is exactly what made the loss invisible.

test('the lane backoff grows and is capped at 10 s while the board is bound', () => {
  assert.deepEqual([0, 1, 2, 3].map(laneBackoffMs), [1000, 2000, 4000, 8000])
  assert.equal(laneBackoffMs(4), LANE_RETRY_CAP_MS)
  assert.equal(laneBackoffMs(40), LANE_RETRY_CAP_MS)
  assert.equal(laneBackoffMs(-3), 1000)
})

/** setTimeout/setInterval under the test's control, so a backoff is a step not a wait. */
function withLaneTimers<T>(
  fn: (c: { fire: () => void; settle: () => Promise<void>; pending: () => number }) => Promise<T>,
): Promise<T> {
  const g = globalThis as any
  const realT = g.setTimeout
  const realI = g.setInterval
  let q: Array<() => void> = []
  g.setTimeout = (cb: any) => { q.push(cb); return { unref() {} } }
  g.setInterval = () => 0
  const settle = () => new Promise<void>(r => realT(r, 5))
  const fire = () => { const b = q; q = []; for (const cb of b) cb() }
  return fn({ fire, settle, pending: () => q.length })
    .finally(() => { g.setTimeout = realT; g.setInterval = realI })
}

/** Enough DOM for the "live view reconnecting" strip, and a record of what it says. */
function withBannerDom<T>(fn: (shown: () => string | null) => Promise<T>): Promise<T> {
  const g = globalThis as any
  const prev = g.document
  const nodes: Record<string, any> = {}
  g.document = {
    createElement: () => ({
      id: '', className: '', textContent: '',
      remove() { delete nodes[this.id] },
    }),
    getElementById: (id: string) => nodes[id] ?? null,
    body: { appendChild: (el: any) => { nodes[el.id] = el } },
  }
  return fn(() => nodes['relay-lane-status']?.textContent ?? null)
    .finally(() => { g.document = prev })
}

function laneDeps() {
  const seen: any = { tokens: 0, connects: 0, closed: 0, rpcs: 0, downs: [] as any[] }
  const d: any = {
    hubJson: async (u: string) => {
      if (u.includes('/board-http')) {
        return { s: 200, h: { 'content-type': 'application/json' }, b: '{"ok":true}' }
      }
      if (u.includes('/live-token')) {
        seen.tokens++
        return { url: 'wss://lk', token: 'jwt-' + seen.tokens, identity: 'npub1bbb.conn1234', role: 'member' }
      }
      return { seats: SEATS, player_npubs: ['npub1aaa', 'npub1bbb'], room_id: 'room-1' }
    },
    connect: async (_u: string, tokenUsed: string, _onData: any, onDown: any) => {
      seen.connects++
      seen.downs.push(onDown)
      seen.lastToken = tokenUsed
      return {
        close() { seen.closed++ },
        performRpc: async () => { seen.rpcs++; return '{"ok":true}' },
        registerByteStreamHandler: () => {},
      }
    },
    matchId: 'm1',
    connId: 'conn1234',
    onTick: () => {},
    onError: (m: string) => { seen.errors = [...(seen.errors ?? []), m] },
  }
  return { d, seen }
}

test('a dropped lane says so, re-mints a token, closes the old room and comes back', async () => {
  const { setBoardTransport, lanTransport } = await import('../lib/transport.ts')
  await withBannerDom(async (shown) => {
    await withLaneTimers(async (c) => {
      const { d, seen } = laneDeps()
      assert.equal(await relayBoot(d), true)
      await c.settle()
      assert.equal(seen.connects, 1)
      assert.equal(seen.tokens, 1, 'the seat check already minted one — do not mint twice')
      assert.equal(shown(), null, 'a healthy lane must not nag')

      seen.downs[0]()                                   // the room dropped
      assert.equal(shown(), LANE_DOWN_MSG, 'the loss is invisible')
      assert.equal(c.pending(), 1, 'no reconnect was scheduled')

      c.fire()                                          // the backoff elapsed
      await c.settle()
      assert.equal(seen.tokens, 2, 'the reconnect reused the token that just died')
      assert.equal(seen.lastToken, 'jwt-2')
      assert.equal(seen.connects, 2)
      assert.equal(seen.closed, 1, 'the previous room object was never closed')
      assert.equal(shown(), null, 'the banner outlived the outage')
      assert.deepEqual(seen.errors, undefined, 'a lane blip must not blank the board')
    })
  })
  setBoardTransport(lanTransport())
})

test('while the lane is down, a still does NOT go to the dead RPC port', async () => {
  const { boardFetch, setBoardTransport, lanTransport } = await import('../lib/transport.ts')
  await withBannerDom(async () => {
    await withLaneTimers(async (c) => {
      const { d, seen } = laneDeps()
      assert.equal(await relayBoot(d), true)
      await c.settle()
      seen.downs[0]()
      const r = await boardFetch('/camera/0.jpg')
      // the tunnel answered (and refuses the path on the board); the stale port did not
      assert.equal(seen.rpcs, 0, 'a still was handed to a room that no longer exists')
      assert.equal(r.status, 200)
    })
  })
  setBoardTransport(lanTransport())
})

test('a room that dropped AFTER it was replaced does not take the new one down', async () => {
  const { setBoardTransport, lanTransport } = await import('../lib/transport.ts')
  await withBannerDom(async (shown) => {
    await withLaneTimers(async (c) => {
      const { d, seen } = laneDeps()
      assert.equal(await relayBoot(d), true)
      await c.settle()
      seen.downs[0]()
      c.fire()
      await c.settle()
      assert.equal(seen.connects, 2)
      assert.equal(shown(), null)

      seen.downs[0]()                 // the OLD room's late funeral notice
      assert.equal(shown(), null, 'a stale room took the live one down with it')
      assert.equal(c.pending(), 0, 'a stale room scheduled a reconnect')
    })
  })
  setBoardTransport(lanTransport())
})

test('setLaneStatus is a no-op without a real document (LAN build never runs it)', () => {
  const g = globalThis as any
  const prev = g.document
  g.document = { getElementById: () => null }        // no createElement: node --test's stub
  try {
    setLaneStatus(true)                              // must not throw into the boot path
    setLaneStatus(false)
  } finally { g.document = prev }
})

test('warpSourceFilter FAILS OPEN when the SDK gives no identity', () => {
  // The relay's byte-stream callback can hand over an empty identity.
  // If the browser SDK ever does the same, a gate that fails closed drops
  // every still and the feature silently does nothing — the exact shape of the two bugs
  // that hid for months. An unattributable stream costs a wrong picture; rejecting one
  // costs the whole feature.
  const f = warpSourceFilter('board-me', 'board-them')
  assert.equal(f({ identity: '' }), true)
  assert.equal(f({}), true)
  assert.equal(f(undefined), true)
  // ...but a NAMED participant that is not a seated board is still refused.
  assert.equal(f({ identity: 'npub1abc.tab7' }), false)
})

// ── Try again after "board not answering" re-runs relayBoot ──────────────────────
//
// The overlay's Try again calls relayBoot() a second time on the same tab. The first
// boot's room object and its 5 s safety tick used to survive that: two rooms on one
// identity (the server kicks one) and two poll floors kicking every 5 s.

test('a second relayBoot (Try again) tears the first one down — one room, one safety tick', async (t) => {
  const { setBoardTransport, lanTransport } = await import('../lib/transport.ts')
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] })
  const settle = () => new Promise<void>(r => setImmediate(r))
  try {
    const { d, seen } = laneDeps()
    let ticks = 0
    d.onTick = () => { ticks++ }
    assert.equal(await relayBoot(d), true)
    await settle()
    assert.equal(seen.connects, 1)
    assert.equal(await relayBoot(d), true)            // Try again
    await settle()
    assert.equal(seen.connects, 2)
    assert.equal(seen.closed, 1, 'the first boot\'s room stayed open beside the second')
    t.mock.timers.tick(5000)
    assert.equal(ticks, 1, 'the first boot\'s safety tick kept firing')
    seen.downs[0]()                                   // the first room's late drop
    t.mock.timers.tick(20000)
    await settle()
    assert.equal(seen.connects, 2, 'a torn-down boot reconnected its lane')
  } finally {
    t.mock.timers.reset()
    setBoardTransport(lanTransport())
  }
})

test('a boot superseded while awaiting the hub never opens its lane', async (t) => {
  const { setBoardTransport, lanTransport } = await import('../lib/transport.ts')
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] })
  const settle = () => new Promise<void>(r => setImmediate(r))
  try {
    const { d, seen } = laneDeps()
    const realHub = d.hubJson
    let release: () => void = () => {}
    const gate = new Promise<void>(r => { release = r })
    d.hubJson = async (u: string) => { await gate; return realHub(u) }
    const first = relayBoot(d)                         // still waiting on /state
    d.hubJson = realHub
    assert.equal(await relayBoot(d), true)             // Try again wins
    release()
    assert.equal(await first, false)
    await settle()
    assert.equal(seen.connects, 1, 'the superseded boot opened a second room')
  } finally {
    t.mock.timers.reset()
    setBoardTransport(lanTransport())
  }
})

test('a lane host the page CSP refused is not retried (B8: each retry re-prints the token)', async () => {
  const { cspRefuses, noteCspViolation } = await import('./relay_boot.ts')
  assert.equal(cspRefuses('ws://relay.example/rtc'), false)
  noteCspViolation('inline')                      // no host: ignored
  noteCspViolation('http://relay.example/rtc/v1/validate?access_token=x')
  assert.equal(cspRefuses('ws://relay.example/rtc'), true, 'same host, any scheme')
  assert.equal(cspRefuses('wss://other.example/rtc'), false)
  assert.equal(cspRefuses('not a url'), false)
})

/** Elements with real class sets, so "shown" is what the classes say. */
test('the board photo feeds only the recap: no corner card and no enlarged view', () => {
  const g = globalThis as any
  const prev = g.document
  const asked: string[] = []
  const cls = () => ({ add() {}, remove() {}, toggle() {}, contains: () => true })
  const img = { src: '' }
  g.document = {
    getElementById: (id: string) => {
      asked.push(id)
      return id === 'recap-warp' ? { classList: cls() } : id === 'recap-warp-img' ? img : null
    },
  }
  try {
    showVisitWarp([new Uint8Array([1])])
    assert.ok(img.src.startsWith('blob:'), 'the recap has the photo')
    assert.ok(!asked.some(id => id.startsWith('visit-warp')), 'no corner card: ' + asked.join(','))
  } finally { g.document = prev }
})

function withCropDom<T>(fn: (shown: { src: string | null; cap: () => string }) => Promise<T>): Promise<T> {
  const g = globalThis as any
  const prev = g.document
  const cls = () => ({ add() {}, remove() {}, toggle() {}, contains: () => false })
  const el = () => ({ classList: cls(), onclick: null as any, textContent: '' })
  const cap = el()
  const shown: { src: string | null; cap: () => string } = { src: null, cap: () => cap.textContent }
  const img = {
    classList: cls(), onload: null as any,
    set src(v: string) { shown.src = v }, removeAttribute() { shown.src = null },
  }
  g.document = {
    getElementById: (id: string) => (id === 'dart-crop-img' ? img
      : id === 'dart-crop-cap' ? cap : /^dart-crop/.test(id) ? el() : null),
  }
  return fn(shown).finally(() => { g.document = prev })
}

test('close-ups: painted from the opponent\'s board, never from this page\'s own', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] })
  t.after(() => t.mock.timers.reset())
  const { syncCropStrip, resetCropStripForTest } = await import('./dart_crop_strip.ts')
  t.after(() => resetCropStripForTest())
  await withCropDom(async (shown) => {
    const handlers: Record<string, (reader: any, info?: { identity: string }) => void> = {}
    const { d } = deps({
      npub: 'npub1bbb',                                     // seat 1 → own board-rigB
      connect: async () => ({
        close() {},
        performRpc: async () => '{"ok":true}',
        registerByteStreamHandler: (topic: string, cb: any) => { handlers[topic] = cb },
      }),
    } as any)
    assert.equal(await relayBoot(d), true)
    await yieldIO()
    const crop = handlers['board.still/dart.crop']
    assert.ok(crop, 'the lane registers a handler on board.still/dart.crop')
    const reader = (attributes: Record<string, string>) => ({
      info: { name: 'dart.jpg', mimeType: 'image/jpeg', attributes },
      readAll: async () => [new Uint8Array([0xff, 0xd8])],
    })
    const A = (idx: number, seat?: number) => ({
      kind: 'dart.crop', visit: 'm1:4', idx: String(idx), cam: '0',
      t_hold_ms: '1700000000000', t_sent_ms: '1700000000040',
      ...(seat === undefined ? {} : { seat: String(seat) }),
    })
    // the opponent (seat 0) is throwing; this page is seat 1
    syncCropStrip({ slot: 1, is_my_turn: false, open_visit: { seat: 0, darts: [{ score: 'T20' }] } })
    crop(reader(A(0, 0)), { identity: 'board-rigB' })       // this page's OWN board
    await yieldIO()
    assert.equal(shown.src, null, 'the thrower\'s page painted its own board\'s crop')
    crop(reader(A(0, 1)), undefined)                        // no identity, names MY seat
    await yieldIO()
    assert.equal(shown.src, null, 'a crop naming this seat was painted')
    crop(reader(A(0, 0)), { identity: 'npub1aaa.tab' })     // a tablet in the room, not a board
    await yieldIO()
    assert.equal(shown.src, null, 'a non-board participant painted over the board')
    crop(reader({ kind: 'dart.crop', visit: 'm1:4', seat: '0' }), { identity: 'board-rigA' })   // no idx
    await yieldIO()
    assert.equal(shown.src, null, 'a crop with no index was painted')
    crop(reader(A(0, 0)), { identity: 'board-rigA' })       // the opponent's board
    await yieldIO()
    const first = shown.src
    assert.match(String(first), /^blob:/)
    crop(reader(A(1, 0)), undefined)                        // no identity at all: fail OPEN in their visit
    await yieldIO()
    assert.match(String(shown.src), /^blob:/)
    assert.notEqual(shown.src, first, 'the next dart did not replace the picture')
    assert.equal(shown.cap(), '', 'dart 2 is not in the journal and its board said no score')
    crop(reader({ ...A(1, 0), score: 'S5' }), { identity: 'board-rigA' })   // bridge >= 0.2.30
    await yieldIO()
    assert.equal(shown.cap(), 'S5', 'the score the board sent with the picture is the caption')
  })
})

test('a close-up whose read never finishes still shows in the report', async (t) => {
  // the opponent's page counted no close-up at all from the middle of
  // leg 1 on, while whole-board pictures kept coming. A crop was noted only AFTER its read
  // finished, so a read that hangs, or a handler that drops it, left no trace at all.
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] })
  t.after(() => t.mock.timers.reset())
  const { resetCropStripForTest } = await import('./dart_crop_strip.ts')
  const { picStats, resetPicStats } = await import('../lib/online/pic_stats.ts')
  t.after(() => { resetCropStripForTest(); resetPicStats() })
  resetPicStats()
  await withCropDom(async () => {
    const handlers: Record<string, (reader: any, info?: { identity: string }) => void> = {}
    const { d } = deps({
      npub: 'npub1bbb',
      connect: async () => ({
        close() {},
        performRpc: async () => '{"ok":true}',
        registerByteStreamHandler: (topic: string, cb: any) => { handlers[topic] = cb },
      }),
    } as any)
    assert.equal(await relayBoot(d), true)
    await yieldIO()
    const hang = { info: { name: 'dart.jpg', mimeType: 'image/jpeg',
                           attributes: { kind: 'dart.crop', visit: 'm1:4', idx: '0', seat: '0' } },
                   readAll: () => new Promise(() => {}) }
    handlers['board.still/dart.crop']!(hang, { identity: 'board-rigA' })
    await yieldIO()
    const s = picStats()
    assert.equal(s.counts['crop:arrived'], 1, 'a crop that arrived was not counted')
    assert.equal(s.reading?.crop, 1, 'a crop still being read is not visible in the report')
  })
})

test('a read that fails is counted, and the reading count goes back down', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] })
  t.after(() => t.mock.timers.reset())
  const { resetCropStripForTest } = await import('./dart_crop_strip.ts')
  const { picStats, resetPicStats } = await import('../lib/online/pic_stats.ts')
  t.after(() => { resetCropStripForTest(); resetPicStats() })
  resetPicStats()
  await withCropDom(async () => {
    const handlers: Record<string, (reader: any, info?: { identity: string }) => void> = {}
    const { d } = deps({
      npub: 'npub1bbb',
      connect: async () => ({
        close() {},
        performRpc: async () => '{"ok":true}',
        registerByteStreamHandler: (topic: string, cb: any) => { handlers[topic] = cb },
      }),
    } as any)
    assert.equal(await relayBoot(d), true)
    await yieldIO()
    const bad = { info: { name: 'dart.jpg', mimeType: 'image/jpeg', attributes: { kind: 'dart.crop' } },
                  readAll: async () => { throw new Error('stream aborted') } }
    handlers['board.still/dart.crop']!(bad, { identity: 'board-rigA' })
    const warpBad = { info: { name: 'visit.jpg', mimeType: 'image/jpeg', attributes: {} },
                      readAll: async () => { throw new Error('stream aborted') } }
    handlers['board.still/visit.warp']!(warpBad, { identity: 'board-rigA' })
    await yieldIO()
    const s = picStats()
    assert.equal(s.counts['crop:read_failed'], 1)
    assert.equal(s.counts['warp:read_failed'], 1)
    assert.equal(s.reading?.crop ?? 0, 0)
    assert.equal(s.reading?.warp ?? 0, 0)
  })
})

test('a 403 from /live-token asks the viewer to sign in, and is not retryable', async () => {
  const { HubRequestError } = await import('../lib/online/hub_errors.ts')
  const base = deps().d.hubJson
  const { d, seen } = deps({
    hubJson: async (u: string, init?: any) => {
      if (u.includes('/live-token')) throw new HubRequestError('watch_auth_required', 403, null)
      return base(u, init)
    },
  } as any)
  assert.equal(await withStubbedInterval(() => relayBoot(d)), false)
  assert.equal(seen.errors[0], 'sign in as one of this match’s players to see the board')
  assert.deepEqual(seen.extra, { roomId: 'room-1', seated: false })
  // Anything else on /live-token stays the retryable "live lane unavailable".
  const other = deps({
    hubJson: async (u: string, init?: any) => {
      if (u.includes('/live-token')) throw new HubRequestError('board did not answer', 503)
      return base(u, init)
    },
  } as any)
  assert.equal(await withStubbedInterval(() => relayBoot(other.d)), false)
  assert.equal(other.seen.errors[0], 'live lane unavailable')
  assert.deepEqual(other.seen.extra, { roomId: 'room-1', retryable: true })
})

// ---- lane health → rebuild (live report v79: close-ups stopped after a tab switch) ----

/** laneDeps, with each lane's watchHealth callback captured. */
function healthDeps() {
  const base = laneDeps()
  const health: Array<(reason: string) => void> = []
  const connect = base.d.connect
  base.d.connect = async (...a: any[]) => {
    const c = await connect(...a)
    return { ...c, watchHealth: (cb: (reason: string) => void) => { health.push(cb) } }
  }
  return { ...base, health }
}

test('an unhealthy lane (stuck reconnect) is rebuilt through the normal start path — once', async () => {
  const { setBoardTransport, lanTransport } = await import('../lib/transport.ts')
  const { picStats, resetPicStats } = await import('../lib/online/pic_stats.ts')
  resetPicStats()
  await withBannerDom(async () => {
    await withLaneTimers(async (c) => {
      const { d, seen, health } = healthDeps()
      let ticks = 0
      d.onTick = () => { ticks++ }
      assert.equal(await relayBoot(d), true)
      await c.settle()
      assert.equal(health.length, 1, 'the lane never armed its health watchdog')

      health[0]!('stuck')
      health[0]!('stuck')                              // a second signal must not stack
      assert.equal(c.pending(), 1, 'one rebuild in flight, no more')
      c.fire()
      await c.settle()
      assert.equal(seen.connects, 2, 'the lane was not rebuilt')
      assert.equal(seen.tokens, 2, 'a rebuild mints a fresh token like a fresh load')
      assert.equal(seen.closed, 1, 'the unhealthy room was not closed')
      assert.equal(picStats().counts['lane:rebuild'], 1, 'the Feedback report cannot see the rebuild')
      assert.ok(ticks >= 1, 'the rebuilt page did not re-read the match')

      health[0]!('visible_after_reconnect')            // the OLD lane's watchdog, late
      assert.equal(c.pending(), 0, 'a replaced lane triggered a rebuild')
    })
  })
  setBoardTransport(lanTransport())
})

test('repeated health rebuilds back off — they never loop at the 1 s floor', async () => {
  const { setBoardTransport, lanTransport } = await import('../lib/transport.ts')
  const g = globalThis as any
  const realT = g.setTimeout
  const realI = g.setInterval
  const waits: number[] = []
  let q: Array<() => void> = []
  g.setTimeout = (cb: any, ms: number) => { waits.push(ms); q.push(cb); return { unref() {} } }
  g.setInterval = () => 0
  const settle = () => new Promise<void>(r => realT(r, 5))
  try {
    await withBannerDom(async () => {
      const { d, health } = healthDeps()
      assert.equal(await relayBoot(d), true)
      await settle()
      for (let i = 0; i < 4; i++) {
        health[health.length - 1]!('stuck')
        const b = q; q = []; for (const cb of b) cb()
        await settle()
      }
      assert.equal(health.length, 5)
      assert.deepEqual(waits, [1000, 2000, 4000, 8000], 'a successful reconnect reset the rebuild back-off')
    })
  } finally {
    g.setTimeout = realT; g.setInterval = realI
  }
  setBoardTransport(lanTransport())
})
