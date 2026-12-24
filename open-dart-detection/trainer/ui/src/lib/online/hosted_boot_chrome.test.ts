import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  applyHostedBootChrome,
  hostedAutoRetryMs,
  hostedBootChrome,
  hostedGameReady,
  hostedPaintKind,
  waitForHostedGame,
} from './hosted_boot_chrome.ts'

test('while the match is coming up the empty start picker is hidden', () => {
  const c = hostedBootChrome('connecting')
  assert.equal(c.startHidden, true)
  assert.equal(c.overlayVisible, true)
  assert.equal(c.overlayKind, 'wait')
  assert.equal(c.message, 'Starting your match…')
  assert.equal(c.showRetry, false)
  assert.equal(c.showEnd, false)
})

test('a live-lane error keeps End match and optional retry, still no start picker', () => {
  const c = hostedBootChrome('error', { retryable: true })
  assert.equal(c.startHidden, true)
  assert.equal(c.overlayVisible, true)
  assert.equal(c.overlayKind, 'error')
  assert.equal(c.showRetry, true)
  assert.equal(c.showEnd, true)
})

test('a viewer with no seat gets "Claim seat 2 in the room", never End match', () => {
  const c = hostedBootChrome('error', { roomId: 'club 9', seated: false })
  assert.equal(c.showEnd, false)
  assert.equal(c.showRetry, false)
  assert.equal(c.claimHref, '/r/club%209')
  const toggles: string[] = []
  const t = (name: string) => ({ toggle: (cls: string, on: boolean) => { toggles.push(`${name}:${cls}=${on}`) } })
  const claim = { href: '', classList: t('claim') }
  const els = {
    start: { style: { display: '' } },
    overlay: { classList: { add() {}, remove() {} } },
    msg: { textContent: '', classList: t('msg') },
    retry: { classList: t('retry') },
    end: { classList: t('end') },
    claim,
  }
  applyHostedBootChrome(els, 'error', { roomId: 'club 9', seated: false }, 'you are not seated in this match')
  assert.equal(claim.href, '/r/club%209')
  assert.ok(toggles.includes('claim:hidden=false'))
  assert.ok(toggles.includes('end:hidden=true'))
  assert.equal(els.msg.textContent, 'you are not seated in this match')
  // a seated viewer's error keeps End match and no claim link
  toggles.length = 0
  applyHostedBootChrome(els, 'error', { roomId: 'club 9', retryable: true }, 'x')
  assert.ok(toggles.includes('claim:hidden=true'))
  assert.ok(toggles.includes('end:hidden=false'))
})

test('once the match is live the overlay goes away and the LAN picker stays hidden', () => {
  const c = hostedBootChrome('ready')
  assert.equal(c.startHidden, true)
  assert.equal(c.overlayVisible, false)
})

test('a retryable seat miss stays on the wait overlay instead of flashing the error', () => {
  assert.equal(hostedPaintKind({ retryable: true }, 0), 'wait')
  assert.equal(hostedAutoRetryMs({ retryable: true }, 0), 400)
  assert.equal(hostedPaintKind({ retryable: true }, 14_000), 'wait')
})

test('a retryable miss becomes an error after 15s so a missing board is not a spinner forever', () => {
  assert.equal(hostedPaintKind({ retryable: true }, 15_000), 'error')
  assert.equal(hostedAutoRetryMs({ retryable: true }, 15_000), null)
})

test('a non-retryable failure is an error immediately', () => {
  assert.equal(hostedPaintKind({ retryable: false }, 0), 'error')
  assert.equal(hostedAutoRetryMs(undefined, 0), null)
})

test('hostedGameReady is the live board state, not merely a seated identity', () => {
  assert.equal(hostedGameReady(null), false)
  assert.equal(hostedGameReady({}), false)
  assert.equal(hostedGameReady({ online: { bound: true } }), false)
  assert.equal(hostedGameReady({ state: { remaining: [501, 501] } }), true)
})

test('waitForHostedGame keeps waiting until /status carries a game', async () => {
  let t = 0
  const replies: unknown[] = [{}, { online: { bound: true } }, { state: { remaining: [501, 501] } }]
  let i = 0
  const out = await waitForHostedGame(
    async () => replies[Math.min(i++, replies.length - 1)],
    { now: () => t, sleep: async (ms) => { t += ms }, timeoutMs: 5_000, intervalMs: 250 },
  )
  assert.equal(out, 'ready')
  assert.ok(i >= 3)
})

test('waitForHostedGame times out rather than hanging on an idle board', async () => {
  let t = 0
  const out = await waitForHostedGame(
    async () => ({}),
    { now: () => t, sleep: async (ms) => { t += ms }, timeoutMs: 1_000, intervalMs: 400 },
  )
  assert.equal(out, 'timeout')
})

function fakeEl() {
  const cl = {
    on: new Set<string>(),
    add(...c: string[]) { for (const x of c) this.on.add(x) },
    remove(...c: string[]) { for (const x of c) this.on.delete(x) },
    toggle(c: string, on?: boolean) {
      if (on === undefined) on = !this.on.has(c)
      if (on) this.on.add(c); else this.on.delete(c)
    },
    has(c: string) { return this.on.has(c) },
  }
  return { style: { display: '' }, textContent: '', classList: cl }
}

test('applyHostedBootChrome hides the start picker while connecting', () => {
  const start = fakeEl()
  const overlay = fakeEl()
  overlay.classList.add('hidden')
  const msg = fakeEl()
  const retry = fakeEl()
  const end = fakeEl()
  applyHostedBootChrome(
    { start, overlay, msg, retry, end },
    'connecting',
  )
  assert.equal(start.style.display, 'none')
  assert.equal(overlay.classList.has('hidden'), false)
  assert.equal(overlay.classList.has('flex'), true)
  assert.equal(msg.textContent, 'Starting your match…')
  assert.equal(msg.classList.has('text-danger-text'), false)
  assert.equal(retry.classList.has('hidden'), true)
  assert.equal(end.classList.has('hidden'), true)
})

