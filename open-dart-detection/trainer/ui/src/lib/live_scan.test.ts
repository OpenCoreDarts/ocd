import { test } from 'node:test'
import assert from 'node:assert/strict'
import { RESULT_HOOK, liveScanAvailable, scanLive } from './live_scan.ts'

// A stand-in window: the OCD Board app's bridge, when given, records the ids it was asked for.
function win(bridge?: (id: string) => void): Record<string, unknown> {
  const w: Record<string, unknown> = {}
  if (bridge) w.OCDBoard = { scanQr: bridge }
  return w
}

test('the live scanner is offered only where the tablet app puts its bridge', () => {
  assert.equal(liveScanAvailable(win() as never), false)
  assert.equal(liveScanAvailable({ OCDBoard: {} } as never), false)
  assert.equal(liveScanAvailable({ OCDBoard: { scanQr: 'x' } } as never), false)
  assert.equal(liveScanAvailable(win(() => {}) as never), true)
})

test('a scan asks the app with a request id and resolves with the text the app hands back', async () => {
  const asked: string[] = []
  const w = win((id) => asked.push(id))
  const p = scanLive(w as never)
  assert.equal(asked.length, 1)
  assert.match(asked[0], /^[A-Za-z0-9_-]{8,64}$/)
  ;(w[RESULT_HOOK] as (id: string, r: unknown) => void)(asked[0], { ok: true, text: '{"pubkey":"ab"}' })
  assert.deepEqual(await p, { ok: true, text: '{"pubkey":"ab"}' })
})

test('cancel and errors come back as they are; an unknown id or a junk result is ignored', async () => {
  const asked: string[] = []
  const w = win((id) => asked.push(id))
  const p = scanLive(w as never)
  const hook = w[RESULT_HOOK] as (id: string, r: unknown) => void
  hook('someone-else', { ok: true, text: 'not for us' })          // never resolves our scan
  hook(asked[0], { ok: false, reason: 'cancel' })
  assert.deepEqual(await p, { ok: false, reason: 'cancel' })
  const q = scanLive(w as never)
  ;(w[RESULT_HOOK] as (id: string, r: unknown) => void)(asked[1], 'garbage')
  assert.deepEqual(await q, { ok: false, reason: 'error' })
})

test('a second scan ends the first as cancelled', async () => {
  const w = win(() => {})
  const first = scanLive(w as never)
  void scanLive(w as never)
  assert.deepEqual(await first, { ok: false, reason: 'cancel' })
})

test('a bridge that throws is an error, never a hang', async () => {
  const w = win(() => { throw new Error('gone') })
  assert.deepEqual(await scanLive(w as never), { ok: false, reason: 'error' })
})
