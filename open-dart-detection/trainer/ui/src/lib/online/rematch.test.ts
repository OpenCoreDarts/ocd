import { test } from 'node:test'
import assert from 'node:assert/strict'
import { leaveAction, opponentPresent, paintRematch, secondsLeft, type RematchBlock } from './rematch.ts'

const NOW = Date.parse('2026-11-17T12:00:00.000Z')
const ANN = 'annnpub'
const BEN = 'bennpub'

function block(over: Partial<RematchBlock> = {}): RematchBlock {
  return {
    can_offer: true,
    computer: false,
    players: [ANN, BEN],
    settings: '501 · first to 2 · Ben starts',
    waiting: null,
    offer: null,
    ...over,
  }
}

test('the offer key stays hidden until the other page is in the room', () => {
  const hidden = paintRematch(block(), { me: ANN, members: [], now: NOW })
  assert.equal(hidden.show, false)
  assert.equal(hidden.go, false)

  const shown = paintRematch(block(), { me: ANN, members: [BEN], now: NOW })
  assert.equal(shown.show, true)
  assert.equal(shown.go, true)
  assert.equal(shown.line, '501 · first to 2 · Ben starts')
  assert.equal(shown.accept, false)
  assert.equal(shown.cancel, false)
})

test('a page that has not learned who it is shows nothing', () => {
  const paint = paintRematch(block(), { me: '', members: [BEN], now: NOW })
  assert.equal(paint.show, false)
  assert.equal(paint.navigate, null)
})

test('against the Computer the key does not wait for an opponent page', () => {
  const paint = paintRematch(block({
    computer: true, players: [ANN], settings: '501 · first to 2 · Computer starts',
  }), { me: ANN, members: [], now: NOW })
  assert.equal(paint.go, true)
  assert.equal(paint.line, '501 · first to 2 · Computer starts')
  assert.equal(opponentPresent(block({ computer: true, players: [ANN] }), ANN, []), true)
})

test('someone waiting replaces the key and keeps no buttons', () => {
  const paint = paintRematch(block({
    can_offer: false, waiting: 'Carla is waiting to play',
  }), { me: ANN, members: [BEN], now: NOW })
  assert.equal(paint.show, true)
  assert.equal(paint.line, 'Carla is waiting to play')
  assert.equal(paint.go, false)
  assert.equal(paint.accept, false)
  assert.equal(paint.cancel, false)
})

test('our open offer counts down and can be cancelled', () => {
  const paint = paintRematch(block({
    can_offer: false,
    offer: {
      id: 'o1', status: 'open', from_npub: ANN, to_npub: BEN, to_name: 'Ben',
      expires_at: new Date(NOW + 45_200).toISOString(),
    },
  }), { me: ANN, members: [], now: NOW })
  assert.equal(paint.line, 'Waiting for Ben… · 46s')
  assert.equal(paint.cancel, true)
  assert.equal(paint.counting, true)
  assert.equal(paint.go, false)
  assert.equal(paint.incoming, false)
})

test('a lapsed clock reads 0s and does not post', () => {
  assert.equal(secondsLeft(new Date(NOW - 1).toISOString(), NOW), 0)
  assert.equal(secondsLeft(new Date(NOW + 1).toISOString(), NOW), 1)
  assert.equal(secondsLeft(new Date(NOW + 1000).toISOString(), NOW), 1)
  const paint = paintRematch(block({
    can_offer: false,
    offer: {
      id: 'o1', status: 'open', from_npub: ANN, to_npub: BEN, to_name: 'Ben',
      expires_at: new Date(NOW - 5).toISOString(),
    },
  }), { me: ANN, members: [BEN], now: NOW })
  assert.equal(paint.line, 'Waiting for Ben… · 0s')
  assert.equal(paint.counting, true)
})

test('an offer for us shows Accept even when the member list is stale', () => {
  const paint = paintRematch(block({
    can_offer: false,
    offer: {
      id: 'o1', status: 'open', from_npub: ANN, to_npub: BEN, from_name: 'Ann',
    },
  }), { me: BEN, members: [], now: NOW })
  assert.equal(paint.line, 'Ann wants the same game again')
  assert.equal(paint.accept, true)
  assert.equal(paint.no, true)
  assert.equal(paint.incoming, true)
  assert.equal(paint.go, false)
})

test('an accepted offer with no match yet waits for the boards', () => {
  const paint = paintRematch(block({
    can_offer: false,
    offer: { id: 'o1', status: 'accepted', from_npub: ANN, to_npub: BEN, new_match_id: null },
  }), { me: BEN, members: [ANN], now: NOW })
  assert.equal(paint.line, 'Waiting for the boards…')
  assert.equal(paint.go, false)
  assert.equal(paint.accept, false)
  assert.equal(paint.cancel, false)
  assert.equal(paint.navigate, null)
})

test('a new match id sends both pages on, even before we know who we are', () => {
  const offer = { id: 'o1', status: 'accepted', new_match_id: 'match-new' }
  const known = paintRematch(block({ offer }), { me: ANN, members: [], now: NOW })
  const unknown = paintRematch(block({ offer }), { me: '', members: [], now: NOW })
  assert.equal(known.navigate, 'match-new')
  assert.equal(known.show, false)
  assert.equal(unknown.navigate, 'match-new')
})

test('a board that never sat says so, and the key can come back', () => {
  const stuck = paintRematch(block({
    can_offer: false,
    offer: { id: 'o1', status: 'unready', reason: 'board_not_ready' },
  }), { me: ANN, members: [BEN], now: NOW })
  assert.equal(stuck.line, 'A board is not ready')
  assert.equal(stuck.go, false)

  const again = paintRematch(block({
    can_offer: true,
    offer: { id: 'o1', status: 'unready', reason: 'room_busy' },
  }), { me: ANN, members: [BEN], now: NOW })
  assert.equal(again.line, 'This room already has a match on')
  assert.equal(again.go, true)
})

test('a withdrawn offer names who is waiting when the record does', () => {
  const named = paintRematch(block({
    can_offer: false,
    waiting: 'Carla is waiting to play',
    offer: { id: 'o1', status: 'withdrawn', reason: 'someone_ready' },
  }), { me: ANN, members: [BEN], now: NOW })
  assert.equal(named.line, 'Carla is waiting to play')
  assert.equal(named.go, false)

  const bare = paintRematch(block({
    can_offer: false, waiting: null,
    offer: { id: 'o1', status: 'withdrawn', reason: 'someone_ready' },
  }), { me: ANN, members: [BEN], now: NOW })
  assert.equal(bare.line, 'Someone is waiting to play')
})

test('other endings say what happened', () => {
  const cases: [string, string][] = [
    ['not_member', 'Someone left the room'],
    ['seating', 'The same game did not start'],
    ['nope', 'The same game did not start'],
  ]
  for (const [reason, line] of cases) {
    const paint = paintRematch(block({
      can_offer: false,
      offer: { id: 'o1', status: 'unready', reason },
    }), { me: ANN, members: [], now: NOW })
    assert.equal(paint.line, line, reason)
  }
})

test('the summary keys follow the record, and an incoming offer opens the pane', async () => {
  const prev = {
    document: globalThis.document,
    location: (globalThis as { location?: unknown }).location,
    fetch: globalThis.fetch,
  }
  const classes = (start: string[]) => {
    const set = new Set(start)
    return {
      toggle(name: string, on?: boolean) {
        const has = set.has(name)
        const next = on === undefined ? !has : on
        if (next) set.add(name)
        else set.delete(name)
        return next
      },
      contains: (name: string) => set.has(name),
      add: (name: string) => { set.add(name) },
      remove: (name: string) => { set.delete(name) },
    }
  }
  const clicks = new Map<string, () => void>()
  const nodes = new Map<string, { classList: ReturnType<typeof classes>; textContent: string; addEventListener: (t: string, fn: () => void) => void }>()
  const make = (id: string, start: string[]) => {
    const node = {
      classList: classes(start),
      textContent: '',
      addEventListener(t: string, fn: () => void) { if (t === 'click') clicks.set(id, fn) },
    }
    nodes.set(id, node)
    return node
  }
  make('summary-rematch', ['hidden'])
  make('summary-rematch-line', [])
  make('summary-rematch-go', ['hidden'])
  make('summary-rematch-accept', ['hidden'])
  make('summary-rematch-no', ['hidden'])
  make('summary-rematch-cancel', ['hidden'])
  const pane = make('summary-pane', ['hidden'])
  let opened = 0
  ;(globalThis as { document?: unknown }).document = {
    getElementById: (id: string) => nodes.get(id) || null,
  }
  ;(globalThis as { location?: { pathname: string; href: string } }).location = {
    pathname: '/board/m-old', href: '',
  }
  const posted: string[] = []
  globalThis.fetch = (async (url: string) => {
    posted.push(String(url))
    return { ok: true, json: async () => block({ can_offer: false, offer: {
      id: 'o1', status: 'open', from_npub: ANN, to_npub: BEN, to_name: 'Ben',
      expires_at: new Date(NOW + 30_000).toISOString(),
    } }) }
  }) as typeof fetch

  try {
    const { installRematch, noteHubState, setLaneMembers, setSummaryOpener, setViewerNpub } = await import('./rematch.ts')
    setSummaryOpener(() => { opened++; pane.classList.remove('hidden') })
    installRematch()
    setViewerNpub(ANN)
    setLaneMembers([BEN])
    noteHubState({ match_id: 'm-old', status: 'done', rematch: block() })
    const go = nodes.get('summary-rematch-go')!
    const box = nodes.get('summary-rematch')!
    assert.equal(box.classList.contains('hidden'), false)
    assert.equal(box.classList.contains('flex'), true)
    assert.equal(go.classList.contains('hidden'), false)
    assert.equal(nodes.get('summary-rematch-line')!.textContent, '501 · first to 2 · Ben starts')

    noteHubState({ match_id: 'm-old', status: 'done', rematch: block({
      can_offer: false,
      offer: { id: 'o1', status: 'open', from_npub: BEN, to_npub: ANN, from_name: 'Ben' },
    }) })
    assert.equal(opened, 1)
    assert.equal(nodes.get('summary-rematch-accept')!.classList.contains('hidden'), false)
    assert.equal(pane.classList.contains('hidden'), false)

    // The player closes the pane; the same offer must not open it again
    // (the countdown repaints every second, the hub watch every 5 s).
    pane.classList.add('hidden')
    noteHubState({ match_id: 'm-old', status: 'done', rematch: block({
      can_offer: false,
      offer: { id: 'o1', status: 'open', from_npub: BEN, to_npub: ANN, from_name: 'Ben' },
    }) })
    assert.equal(opened, 1, 'one offer opens the pane once')
    pane.classList.remove('hidden')

    await clicks.get('summary-rematch-accept')!()
    assert.ok(posted.some(u => u.endsWith('/rematch/o1')))

    noteHubState({ match_id: 'm-old', status: 'done', rematch: block({
      can_offer: false,
      offer: { id: 'o1', status: 'accepted', new_match_id: 'm-new' },
    }) })
    assert.equal((globalThis as { location: { href: string } }).location.href, '/board/m-new')
  } finally {
    const { noteHubState, setLaneMembers, setViewerNpub } = await import('./rematch.ts')
    noteHubState({ match_id: 'm-old', status: 'live' })
    setViewerNpub('')
    setLaneMembers([])
    ;(globalThis as { document?: unknown }).document = prev.document
    ;(globalThis as { location?: unknown }).location = prev.location
    globalThis.fetch = prev.fetch
  }
})

test('Back to room cancels our offer, declines theirs, and drops an unseated accept', () => {
  const open = block({
    offer: { id: 'o1', status: 'open', from_npub: ANN, to_npub: BEN },
  })
  assert.equal(leaveAction(open, ANN), 'cancel')
  assert.equal(leaveAction(open, BEN), 'decline')
  assert.equal(leaveAction(block({
    offer: { id: 'o1', status: 'accepted', from_npub: ANN, to_npub: BEN },
  }), BEN), 'cancel')
  assert.equal(leaveAction(block({
    offer: { id: 'o1', status: 'accepted', from_npub: ANN, to_npub: BEN, new_match_id: 'm2' },
  }), ANN), null)
  assert.equal(leaveAction(block({ offer: null }), ANN), null)
})

test('an offer that arrives before this page drew game over still opens the summary later', async () => {
  // Two-board proof (1 in 45): Ben's page heard Ann's offer before its own board
  // poll had drawn game over, so the summary had nothing to show and the leaderboard opened
  // instead; the offer counted as opened and Accept stayed inside a closed pane for good.
  const prev = { document: globalThis.document, location: (globalThis as { location?: unknown }).location }
  const hidden = new Set(['summary-pane', 'summary-rematch', 'summary-rematch-go', 'summary-rematch-accept',
    'summary-rematch-no', 'summary-rematch-cancel'])
  const node = (id: string) => ({
    textContent: '',
    addEventListener() {},
    classList: {
      contains: (n: string) => n === 'hidden' && hidden.has(id),
      toggle: (n: string, on?: boolean) => {
        if (n !== 'hidden') return !!on
        const next = on === undefined ? !hidden.has(id) : on
        if (next) hidden.add(id); else hidden.delete(id)
        return next
      },
      add: (n: string) => { if (n === 'hidden') hidden.add(id) },
      remove: (n: string) => { if (n === 'hidden') hidden.delete(id) },
    },
  })
  const nodes = new Map<string, ReturnType<typeof node>>()
  ;(globalThis as { document?: unknown }).document = {
    getElementById: (id: string) => { if (!nodes.has(id)) nodes.set(id, node(id)); return nodes.get(id) },
  }
  ;(globalThis as { location?: unknown }).location = { pathname: '/board/m-old', href: '' }
  let gameOverDrawn = false
  let calls = 0
  try {
    const { noteHubState, setSummaryOpener, setViewerNpub } = await import('./rematch.ts')
    setSummaryOpener(() => {
      calls++
      if (!gameOverDrawn) return false          // nothing to show yet: the pane stays closed
      hidden.delete('summary-pane')
      return true
    })
    setViewerNpub(ANN)
    const incoming = block({
      can_offer: false,
      offer: { id: 'o-late', status: 'open', from_npub: BEN, to_npub: ANN, from_name: 'Ben' },
    })
    noteHubState({ match_id: 'm-old', status: 'done', rematch: incoming })
    assert.equal(calls, 1)
    assert.equal(hidden.has('summary-pane'), true, 'not openable yet')

    gameOverDrawn = true                         // this page's board poll draws game over
    noteHubState({ match_id: 'm-old', status: 'done', rematch: incoming })  // the 5 s hub read
    assert.equal(calls, 2, 'tried again')
    assert.equal(hidden.has('summary-pane'), false, 'the summary is open, Accept with it')

    noteHubState({ match_id: 'm-old', status: 'done', rematch: incoming })
    assert.equal(calls, 2, 'once open, the same offer does not open it again')
  } finally {
    const { noteHubState, setSummaryOpener, setViewerNpub } = await import('./rematch.ts')
    noteHubState({ match_id: 'm-old', status: 'live' })
    setSummaryOpener(null)
    setViewerNpub('')
    ;(globalThis as { document?: unknown }).document = prev.document
    ;(globalThis as { location?: unknown }).location = prev.location
  }
})
