import { test } from 'node:test'
import assert from 'node:assert/strict'
import { reloadIfStale, peekBoardVersion, bundleOf, peekHostedBundle } from './stale_tab.ts'
import { lanTransport, setBoardTransport } from './transport.ts'
import { st } from './state.ts'

type Seen = { banner: string[]; reload: number; fetched: string[] }

/** stale_tab paints #stale-tab-banner and reads #start; node --test has no DOM. */
function withDom<T>(fn: (seen: Seen) => Promise<T>,
                   opts: { feBuild?: string; startVisible?: boolean } = {}): Promise<T> {
  const seen: Seen = { banner: [], reload: 0, fetched: [] }
  const g = globalThis as any
  const prev = { document: g.document, location: g.location, gcs: g.getComputedStyle }
  g.__FE_BUILD__ = opts.feBuild ?? '0.9.91-test'   // vite `define` — absent under node --test
  const banner = {
    classList: {
      add: (c: string) => { seen.banner.push('+' + c) },
      remove: (c: string) => { seen.banner.push('-' + c) },
    },
    dataset: {},
    addEventListener() {},
  }
  g.document = { getElementById: (id: string) => (id === 'stale-tab-banner' ? banner : id === 'start' ? {} : null) }
  g.getComputedStyle = () => ({ display: opts.startVisible ? 'block' : 'none' })
  g.location = { reload: () => { seen.reload++ } }
  return fn(seen).finally(() => {
    g.document = prev.document; g.location = prev.location; g.getComputedStyle = prev.gcs
    setBoardTransport(lanTransport())
    st.BACKEND_VER = null
  })
}

test('hosted: a rig version that differs from the hub bundle is NOT a stale tab', async () => {
  await withDom(async (seen) => {
    setBoardTransport({
      relay: true,
      fetch: async (p) => { seen.fetched.push(p); return new Response('{"version":"0.9.91"}') },
    })
    reloadIfStale('0.9.91')
    assert.deepEqual(seen.banner, [])          // neither shown nor hidden — untouched
    assert.equal(seen.reload, 0)
    assert.equal(st.BACKEND_VER, null)
    await peekBoardVersion()
    assert.deepEqual(seen.fetched, [])         // and no /status round-trip through the tunnel
  })
})

test('LAN: a version mismatch mid-game still paints the tap-to-reload banner', async () => {
  await withDom(async (seen) => {
    reloadIfStale('0.0.0-not-this-build')
    assert.ok(seen.banner.includes('-hidden'), String(seen.banner))
    assert.equal(seen.reload, 0)               // start hidden → never force-reload a live visit
  })
})

test('bundleOf reads the hashed main script from a served page', () => {
  const html = '<script src="/static/board/assets/inline-1.js"></script><script type="module" src="/static/board/assets/index-4N-8P0M0.js"></script>'
  assert.equal(bundleOf(html), 'index-4N-8P0M0.js')
  assert.equal(bundleOf('<html>no script</html>'), null)
})

test('hosted: a page whose served bundle changed shows the reload banner mid-game', async () => {
  await withDom(async (seen) => {
    setBoardTransport({ relay: true, fetch: async () => new Response('{}') })
    const page = (h: string) => async () => new Response('<script src="/static/board/assets/' + h + '"></script>')
    await peekHostedBundle(page('index-AAA.js'), 'index-AAA.js', 0)   // same bundle: stays hidden
    assert.deepEqual(seen.banner, ['+hidden'])
    await peekHostedBundle(page('index-BBB.js'), 'index-AAA.js', 0)   // new deploy
    assert.deepEqual(seen.banner, ['+hidden', '-hidden'])
    assert.equal(seen.reload, 0, 'never reload under a running game')
  })
})

test('hosted: a failed or odd fetch never paints the banner', async () => {
  await withDom(async (seen) => {
    setBoardTransport({ relay: true, fetch: async () => new Response('{}') })
    await peekHostedBundle(async () => { throw new Error('offline') }, 'index-AAA.js', 0)
    await peekHostedBundle(async () => new Response('gateway error', { status: 502 }), 'index-AAA.js', 0)
    await peekHostedBundle(async () => new Response('<html></html>'), 'index-AAA.js', 0)
    assert.deepEqual(seen.banner, [])
  })
})

test('LAN: the hosted bundle check does nothing', async () => {
  await withDom(async (seen) => {
    let called = 0
    await peekHostedBundle(async () => { called++; return new Response('') }, 'index-AAA.js', 0)
    assert.equal(called, 0)
    assert.deepEqual(seen.banner, [])
  })
})

// Dev builds (a maintainer tool): the page AND /status.version carry <VERSION>+dev.<sha>, so a tab
// still showing the released page under a dev install (or the reverse) is a different build and
// reloads — the tablet kept a stale page because a dev deb reported the plain version.
const PAIRS: Array<[string, string]> = [
  ['0.11.104', '0.11.104+dev.abc12345'],   // released page, dev server
  ['0.11.104+dev.abc12345', '0.11.104'],   // dev page, server rolled back to the release
  ['0.11.104+dev.abc12345', '0.11.104+dev.def67890'],   // one dev build to the next
]
for (const [page, server] of PAIRS) {
  test(`LAN: page ${page} under server ${server} reloads on the start screen`, async () => {
    await withDom(async (seen) => {
      reloadIfStale(server)
      assert.equal(seen.reload, 1)
    }, { feBuild: page, startVisible: true })
  })
  test(`LAN: page ${page} under server ${server} mid-game shows the banner, no reload`, async () => {
    await withDom(async (seen) => {
      reloadIfStale(server)
      assert.ok(seen.banner.includes('-hidden'), String(seen.banner))
      assert.equal(seen.reload, 0)
    }, { feBuild: page, startVisible: false })
  })
}

for (const v of ['0.11.104', '0.11.104+dev.abc12345']) {
  test(`LAN: page and server both ${v} — no reload, banner stays hidden`, async () => {
    await withDom(async (seen) => {
      reloadIfStale(v)
      assert.equal(seen.reload, 0)
      assert.deepEqual(seen.banner, ['+hidden'])
    }, { feBuild: v, startVisible: true })
  })
}

test('LAN: a desk server reporting "dev" is never a stale tab', async () => {
  await withDom(async (seen) => {
    reloadIfStale('dev')
    assert.equal(seen.reload, 0)
    assert.deepEqual(seen.banner, [])
  }, { feBuild: '0.11.104+dev.abc12345', startVisible: true })
})
