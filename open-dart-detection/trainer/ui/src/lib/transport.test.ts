import { test } from 'node:test'
import assert from 'node:assert/strict'
import { boardFetch, setBoardTransport, isRelay, lanTransport, pendingTransport } from './transport.ts'

test('lan transport is the default and forwards to global fetch', async () => {
  const seen: string[] = []
  const g = globalThis as any
  const prev = g.fetch
  g.fetch = async (p: string) => { seen.push(p); return new Response('{"ok":true}') }
  try {
    setBoardTransport(lanTransport())
    const r = await boardFetch('/status')
    assert.equal(await r.text(), '{"ok":true}')
    assert.deepEqual(seen, ['/status'])
    assert.equal(isRelay(), false)
  } finally { g.fetch = prev }
})

test('an absolute URL is refused — the board client never leaves the origin', async () => {
  setBoardTransport(lanTransport())
  await assert.rejects(
    () => boardFetch('https://example.com/status'),
    /board path must be relative/,
  )
  await assert.rejects(() => boardFetch('//evil.example/status'), /board path must be relative/)
})

test('a backslash-authority path is refused — WHATWG URL parsing treats \\ as / for special schemes', async () => {
  setBoardTransport(lanTransport())
  // '/\evil.example/status' — leading slash then a single backslash. Per the WHATWG
  // URL spec a backslash after the leading '/' moves the parser into authority state
  // exactly like '//' does, so fetch() would resolve this to host evil.example.
  await assert.rejects(
    () => boardFetch('/\\evil.example/status'),
    /board path must be relative/,
  )
  // '/\\evil.example/status' — leading slash then two backslashes; same bypass shape.
  await assert.rejects(
    () => boardFetch('/\\\\evil.example/status'),
    /board path must be relative/,
  )
})

test('control-character paths are refused — WHATWG URL parsing strips tab/CR/LF from ANYWHERE in the input before parsing structure', async () => {
  setBoardTransport(lanTransport())
  // These strings contain REAL tab / LF / CR characters (JS '\t' '\n' '\r' escapes
  // produce the actual control character, not two-character text). The WHATWG URL
  // parser strips ASCII tab/LF/CR from anywhere in the input before parsing, so
  // '/\t//evil.example' becomes '//evil.example' at parse time and would resolve
  // off-origin if only checked as a raw string.
  await assert.rejects(() => boardFetch('/\t//evil.example'), /board path must be relative/)
  await assert.rejects(() => boardFetch('/\n//evil.example'), /board path must be relative/)
  await assert.rejects(() => boardFetch('/\r//evil.example'), /board path must be relative/)
  await assert.rejects(() => boardFetch('/\t\\evil.example'), /board path must be relative/)
})

test('real app paths are still allowed — closing the bypass must not cost legitimate calls', async () => {
  const seen: string[] = []
  const g = globalThis as any
  const prev = g.fetch
  g.fetch = async (p: string) => { seen.push(p); return new Response('{"ok":true}') }
  try {
    setBoardTransport(lanTransport())
    const paths = [
      '/status',
      '/poll?dirty=1',
      '/tournament/abc-123',
      '/calibrate/live/0.jpg?t=123',
      '/identity/status?player=Ann%20B',
      '/review/correct',
    ]
    for (const p of paths) {
      await boardFetch(p)
    }
    assert.deepEqual(seen, paths)
  } finally { g.fetch = prev }
})

test('a path missing its leading slash is refused — same-origin is not enough once this page is hosted at a sub-path', async () => {
  setBoardTransport(lanTransport())
  // 'status' / 'review/correct' resolve same-origin against the sentinel's own
  // root, but a real fetch() resolves them against wherever this document lives
  // (e.g. ocdarts.com's /board/<match_id> mount) — silently misrouting instead
  // of loudly rejecting. '' / '?x=1' / '#frag' share the same root cause: none of
  // them anchor to an absolute path either.
  await assert.rejects(() => boardFetch('status'), /board path must be relative/)
  await assert.rejects(() => boardFetch('review/correct'), /board path must be relative/)
  await assert.rejects(() => boardFetch(''), /board path must be relative/)
  await assert.rejects(() => boardFetch('?x=1'), /board path must be relative/)
  await assert.rejects(() => boardFetch('#frag'), /board path must be relative/)
})

test('dot-segment references are refused — a \'..\' chain is not an absolute path', async () => {
  setBoardTransport(lanTransport())
  // These are relative references: they resolve against the document's own path,
  // so on a /board/<match_id> mount they walk somewhere other than '/status' —
  // and once the chain is long enough it lands at the origin root by accident,
  // which is exactly the misroute the leading-slash test exists to prevent.
  await assert.rejects(() => boardFetch('./status'), /board path must be relative/)
  await assert.rejects(() => boardFetch('../status'), /board path must be relative/)
  await assert.rejects(() => boardFetch('../../status'), /board path must be relative/)
  await assert.rejects(() => boardFetch('../../../status'), /board path must be relative/)
  await assert.rejects(() => boardFetch('./../../status'), /board path must be relative/)
  await assert.rejects(() => boardFetch('../../'), /board path must be relative/)
})

test('a leading tab before the slash is NOT a bypass — WHATWG strips it identically for the guard and for real fetch()', async () => {
  const seen: string[] = []
  const g = globalThis as any
  const prev = g.fetch
  g.fetch = async (p: string) => { seen.push(p); return new Response('{"ok":true}') }
  try {
    setBoardTransport(lanTransport())
    const r = await boardFetch('\t/status')
    assert.equal(await r.text(), '{"ok":true}')
    assert.deepEqual(seen, ['\t/status'])
  } finally { g.fetch = prev }
})

test('a swapped transport receives every call and marks relay mode', async () => {
  const calls: Array<[string, string]> = []
  setBoardTransport({
    relay: true,
    async fetch(p, o) {
      calls.push([p, String(o?.method ?? 'GET')])
      return new Response('{"rev":7}', { headers: { 'content-type': 'application/json' } })
    },
  })
  const r = await boardFetch('/poll')
  assert.deepEqual(await r.json(), { rev: 7 })
  assert.deepEqual(calls, [['/poll', 'GET']])
  assert.equal(isRelay(), true)
  setBoardTransport(lanTransport())
})

test('a state-changing call carries a content type a cross-site form cannot set', async () => {
  const seen: Array<[string, RequestInit | undefined]> = []
  setBoardTransport({
    async fetch(p, o) {
      seen.push([p, o])
      return new Response('{}')
    },
  })
  await boardFetch('/visit/new', { method: 'POST' })
  await boardFetch('/game/abandon', { method: 'post' })
  await boardFetch('/review/correct', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{"idx":0}',
  })
  const lock = { method: 'POST', headers: { 'X-OCD-Admin': 'tok' } }
  await boardFetch('/api/admin/v1/lock', lock)
  await boardFetch('/identity/archive/import', {
    method: 'POST',
    headers: { 'X-OCD-Player': 'ann' },
    body: 'cipher',
  })
  await boardFetch('/status')
  const hdr = (i: number) => (seen[i][1]?.headers ?? {}) as Record<string, string>
  assert.equal(hdr(0)['Content-Type'], 'application/json')
  assert.equal(seen[0][1]?.body, '{}')
  assert.equal(hdr(1)['Content-Type'], 'application/json')
  assert.equal(seen[1][1]?.body, '{}')
  assert.equal(hdr(2)['Content-Type'], 'application/json')
  assert.equal(seen[2][1]?.body, '{"idx":0}')
  assert.equal(hdr(3)['Content-Type'], 'application/json')
  assert.equal(hdr(3)['X-OCD-Admin'], 'tok')
  assert.equal('Content-Type' in lock.headers, false)
  assert.equal(hdr(4)['Content-Type'], 'application/octet-stream')
  assert.equal(hdr(4)['X-OCD-Player'], 'ann')
  assert.equal(seen[4][1]?.body, 'cipher')
  assert.equal(seen[5][1], undefined)
  setBoardTransport(lanTransport())
})

test('hosted before the seat: board calls fail locally and never reach the hub origin', async () => {
  const seen: string[] = []
  const g = globalThis as any
  const prev = g.fetch
  g.fetch = async (p: string) => { seen.push(p); return new Response('{}', { status: 404 }) }
  try {
    setBoardTransport(pendingTransport())
    assert.equal(isRelay(), true)
    await assert.rejects(() => boardFetch('/status'), /not seated/)
    assert.deepEqual(seen, [], 'no request may leave while unseated')
  } finally { g.fetch = prev; setBoardTransport(lanTransport()) }
})
