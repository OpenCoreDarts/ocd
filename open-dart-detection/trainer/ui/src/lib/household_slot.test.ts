/**
 * Household slot key: kept on this screen so Remove still works after a restart.
 * Repo runner: node --experimental-strip-types --test (and npm test).
 */
import { test, beforeEach, afterEach } from 'node:test'
import assert from 'node:assert/strict'

const PREFIX = 'ocd-household-slot:'
const GRANT = 'ab'.repeat(16)

let store: Record<string, string>
let prevLS: unknown
let slot: typeof import('./household_slot.ts')

function memoryStore(blocked = false) {
  store = {}
  return {
    getItem: (k: string) => {
      if (blocked) throw new Error('blocked')
      return k in store ? store[k] : null
    },
    setItem: (k: string, v: string) => {
      if (blocked) throw new Error('blocked')
      store[k] = String(v)
    },
    removeItem: (k: string) => {
      if (blocked) throw new Error('blocked')
      delete store[k]
    },
  }
}

async function load(): Promise<typeof import('./household_slot.ts')> {
  const url = new URL('./household_slot.ts', import.meta.url)
  url.searchParams.set('t', String(Math.random()))
  return import(url.href)
}

beforeEach(async () => {
  const g = globalThis as any
  prevLS = g.localStorage
  g.localStorage = memoryStore()
  slot = await load()
})

afterEach(() => {
  const g = globalThis as any
  g.localStorage = prevLS
})

test('a household slot key in localStorage is still there after a reload', async () => {
  slot.rememberHouseholdSlot(GRANT, 'nonce-1', 'host-1')
  assert.equal(store[PREFIX + GRANT], JSON.stringify({ nonce: 'nonce-1', host_key: 'host-1' }))
  const again = await load()
  assert.deepEqual(again.householdSlot(GRANT), { nonce: 'nonce-1', host_key: 'host-1' })
})

test('a damaged household slot entry is the same as none', () => {
  store[PREFIX + GRANT] = '{not json'
  assert.equal(slot.householdSlot(GRANT), null)
  store[PREFIX + GRANT] = JSON.stringify({ nonce: 1, host_key: 'host-1' })
  assert.equal(slot.householdSlot(GRANT), null)
})

test('blocked storage does not throw, and ending still needs the PIN', async () => {
  const g = globalThis as any
  g.localStorage = memoryStore(true)
  const blocked = await load()
  blocked.rememberHouseholdSlot(GRANT, 'nonce-1', 'host-1')
  assert.equal(blocked.householdSlot(GRANT), null)
  blocked.forgetHouseholdSlot(GRANT)
})

test('forgetHouseholdSlot drops the stored key', () => {
  slot.rememberHouseholdSlot(GRANT, 'nonce-1', 'host-1')
  slot.forgetHouseholdSlot(GRANT)
  assert.equal(slot.householdSlot(GRANT), null)
})
