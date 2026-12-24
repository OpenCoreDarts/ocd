/**
 * The shared-board turn line survives the writers that run after renderView.
 * node --test has no document: the stub is installed before the app modules load
 * (visit.ts pulls the board, which wants a document).
 */
import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import { register } from 'node:module'
import { setHubFacts } from '../lib/turn_view.ts'

type El = {
  id: string
  textContent: string
  innerHTML: string
  style: { color: string; display: string; borderColor: string }
  disabled: boolean
  title: string
  classList: { add: (c: string) => void; remove: (c: string) => void; contains: (c: string) => boolean; toggle: (c: string, on?: boolean) => boolean }
  getAttribute: (name: string) => string | null
  setAttribute: (name: string, value: string) => void
  removeAttribute: (name: string) => void
  querySelector: (sel: string) => null
}

function mkEl(id: string): El {
  const attrs: Record<string, string> = {}
  const cls = new Set<string>()
  return {
    id,
    textContent: '',
    innerHTML: '',
    style: { color: '', display: '', borderColor: '' },
    disabled: false,
    title: '',
    classList: {
      add: (c) => { cls.add(c) },
      remove: (c) => { cls.delete(c) },
      contains: (c) => cls.has(c),
      toggle: (c, on) => {
        const v = on === undefined ? !cls.has(c) : on
        if (v) cls.add(c); else cls.delete(c)
        return v
      },
    },
    getAttribute: (name) => (Object.prototype.hasOwnProperty.call(attrs, name) ? attrs[name]! : null),
    setAttribute: (name, value) => { attrs[name] = value },
    removeAttribute: (name) => { delete attrs[name] },
    querySelector: () => null,
  }
}

const IDS = ['msg', 'say', 'ready', 'status-bar']
let els: Map<string, El>
let prevDoc: unknown
let online: typeof import('./online_turn.ts')
let renderReviewHint: (held: unknown[]) => void
let st: typeof import('../lib/state.ts').st

before(async () => {
  els = new Map(IDS.map((id) => [id, mkEl(id)]))
  const g = globalThis as any
  prevDoc = g.document
  g.document = {
    getElementById: (id: string) => els.get(id) ?? null,
    documentElement: { dataset: {} },
    body: mkEl('body'),
  }
  // visit.ts registers a resize listener at import.
  g.window = g.window || {
    addEventListener() {},
    removeEventListener() {},
    devicePixelRatio: 1,
  }
  // The app graph is extensionless and aliases @ocd/matchview. node --test does not.
  register(new URL('./online_turn.resolve-hook.mjs', import.meta.url).href, {
    parentURL: import.meta.url,
  })
  online = await import('./online_turn.ts')
  renderReviewHint = (await import('./visit.ts')).renderReviewHint
  st = (await import('../lib/state.ts')).st
})

after(() => {
  setHubFacts(null)
  ;(globalThis as any).document = prevDoc
})

function idle(): void {
  st.STATUS_LINE = ''
  st.CLEARING = false
  st.BATCH = false
  st.SEL = null
  st.BOUNCE_TS = 0
  st.SAID_UNTIL = 0
  st.HOLD_MSG = ''
  els.get('msg')!.textContent = ''
}

function shared(over: { online?: Record<string, unknown>; state?: Record<string, unknown>; held?: unknown[] } = {}) {
  return {
    held: over.held || [],
    online: {
      bound: true, hub_status: 'live', name: 'Ann', slot: 0, is_my_turn: true,
      local_slots: [0, 2],
      ...(over.online || {}),
    },
    state: {
      game: 'match501',
      players: ['Ann', 'Bob', 'Max'], remaining: [501, 501, 320], legs: [0, 0, 0],
      current: 2, display_current: 2, legs_to_win: 2, score: 320,
      ...(over.state || {}),
    },
  }
}

/** syncOnlineTurn, then the review hint that used to wipe #msg on the same poll. */
function paint(view: ReturnType<typeof shared> | Record<string, unknown>): string {
  idle()
  st.VIEW = view as typeof st.VIEW
  online.syncOnlineTurn(view as any)
  renderReviewHint([])
  return els.get('msg')!.textContent
}

test('a shared board still says Max\'s turn after the review hint', () => {
  const text = paint(shared())
  assert.equal(text, "Max's turn")
  els.get('msg')!.textContent = ''
  assert.equal(online.reassertOnlineTurn(), true)
  assert.equal(els.get('msg')!.textContent, "Max's turn")
})

test('a shared board keeps a bust with no handover after the review hint', () => {
  const text = paint(shared({
    online: { last_visit: { seat: 1, darts: [{}, {}], busted: true } },
    state: { remaining: [501, 40, 320] },
  }))
  assert.equal(text, 'Bob busted — still on 40')
  els.get('msg')!.textContent = ''
  assert.equal(online.reassertOnlineTurn(), true)
  assert.equal(els.get('msg')!.textContent, 'Bob busted — still on 40')
})

test('a shared bull-off still says who throws after the review hint', () => {
  const text = paint(shared({
    online: { bull: { round: 1, mine_in: false, opponent_in: false } },
  }))
  assert.equal(text, 'Bull-off: Max throws')
})

test('a handover stays in the cell, bust and all, after the review hint', () => {
  const text = paint(shared({
    online: {
      local_handover: 'Max',
      last_visit: { seat: 1, darts: [{}, {}], busted: true },
    },
    state: { remaining: [501, 40, 320] },
  }))
  assert.ok(text.startsWith('Next at this board: Max'), text)
  assert.match(text, /Bob busted — still on 40/)
  els.get('msg')!.textContent = ''
  assert.equal(online.reassertOnlineTurn(), true)
  const back = els.get('msg')!.textContent
  assert.ok(back.startsWith('Next at this board: Max'), back)
  assert.match(back, /Bob busted — still on 40/)
})

test('a bull-off keeps who throws when another board is in the live room twice', () => {
  setHubFacts({
    status: 'live',
    seats: [
      { board_identity: 'board-a', online: true },
      { board_identity: 'board-b', online: true, connected_twice: true },
      { board_identity: 'board-c', online: true },
    ],
  })
  try {
    const text = paint(shared({
      online: { bull: { round: 1, mine_in: false, opponent_in: false } },
    }))
    assert.equal(text, 'Bull-off: Max throws. Bob’s board is in the live room twice — its pictures get lost until it is restarted.')
  } finally {
    setHubFacts(null)
  }
})

test('a one-seat board is not forced to say Your turn', () => {
  const text = paint({
    held: [],
    online: { bound: true, hub_status: 'live', name: 'Ann', slot: 0, is_my_turn: true },
    state: {
      game: 'match501',
      players: ['Ann', 'Bob'], remaining: [141, 441], legs: [0, 0],
      current: 0, display_current: 0, score: 141,
    },
  })
  assert.notEqual(text, 'Your turn')
})
