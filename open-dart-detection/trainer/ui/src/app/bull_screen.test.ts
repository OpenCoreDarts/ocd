import { test } from 'node:test'
import assert from 'node:assert/strict'
import { HANDOVER_MS, initBullPics, offerBullCrop, resetBullScreenForTest, setBullClockForTest, syncBullScreen } from './bull_screen.ts'

/** node --test has no DOM: the cover and the elements the painter fills. */
function withDom<T>(fn: (dom: { el: (id: string) => any; revoked: string[] }) => T): T {
  const g = globalThis as any
  const prevDoc = g.document, prevCreate = URL.createObjectURL, prevRevoke = URL.revokeObjectURL
  const els = new Map<string, any>()
  const mk = (hidden = true) => {
    const cls = new Set<string>(hidden ? ['hidden'] : [])
    return {
      textContent: '', innerHTML: '', onclick: null, dataset: {} as Record<string, string>,
      className: '', id: '', parentNode: null as any,
      setAttribute: (_k: string, _v: string) => {},
      classList: {
        add: (c: string) => { cls.add(c) }, remove: (c: string) => { cls.delete(c) },
        contains: (c: string) => cls.has(c),
        toggle: (c: string, on: boolean) => { if (on) cls.add(c); else cls.delete(c) },
      },
    }
  }
  for (const id of ['bull-screen', 'bull-title', 'bull-game', 'bull-headline', 'bull-detail',
    'bull-lanes', 'bull-last', 'bull-out', 'save', 'bull-not-scoring', 'bull-starts',
    'match-ui-root', 'status-bar', 'match-board', 'online-banner', 'online-banner-meta']) {
    els.set(id, mk(id !== 'match-ui-root' && id !== 'status-bar' && id !== 'match-board'
      && id !== 'online-banner' && id !== 'online-banner-meta' && id !== 'bull-not-scoring'))
  }
  // The 501 cards the board paints from OnlineBull.state().remaining while the bull-off is open.
  const remaining = [mk(false), mk(false)]
  remaining[0].textContent = '501'
  remaining[1].textContent = '501'
  const matchRoot = els.get('match-ui-root')
  matchRoot.querySelectorAll = (sel: string) => (sel === "[data-mu='remaining']" ? remaining : [])
  const banner = els.get('online-banner')
  const meta = els.get('online-banner-meta')
  meta.parentNode = banner
  banner.firstChild = meta
  banner.insertBefore = (node: any, _ref: any) => { els.set(node.id, node); node.parentNode = banner; return node }
  g.document = {
    getElementById: (id: string) => els.get(id) ?? null,
    querySelectorAll: (sel: string) => (sel === "#match-ui-root [data-mu='remaining']" ? remaining : []),
    createElement: (_tag: string) => mk(false),
    body: { dataset: {} as Record<string, string>, classList: { add() {}, remove() {}, toggle() {}, contains: () => false } },
  }
  const revoked: string[] = []
  let n = 0
  URL.createObjectURL = (() => `blob:${n++}`) as any
  URL.revokeObjectURL = ((u: string) => { revoked.push(u) }) as any
  try { return fn({ el: (id) => els.get(id) ?? (id === 'remaining-0' ? remaining[0] : id === 'remaining-1' ? remaining[1] : undefined), revoked }) } finally {
    resetBullScreenForTest()
    g.document = prevDoc; URL.createObjectURL = prevCreate; URL.revokeObjectURL = prevRevoke
  }
}

const players = ['Ann', 'Bob']
const bullView = (bull: Record<string, unknown>, held: unknown[] = []) => ({
  online: { bound: true, slot: 0, bull: { round: 1, mine_in: false, opponent_in: false, ...bull } },
  state: { game: 'bulloff', players, legs: [0, 0], darts: [0, 0] }, held,
}) as any
const WON = { round: 2, darts: { '0': '25', '1': 'BULL' }, mm: { '0': 14.5, '1': 3.5 }, starter: 1, by: 'Bob' }
const matchView = (over: Record<string, unknown> = {}) => ({
  online: { bound: true, slot: 0, bull: null },
  state: { game: 'match501', players, legs: [0, 0], darts: [0, 0] }, held: [], bull_result: WON, ...over,
}) as any

test('the screen covers the board with one instruction and both players', () => withDom(({ el }) => {
  syncBullScreen(bullView({}))
  const cover = el('bull-screen')
  assert.equal(cover.classList.contains('hidden'), false)
  assert.equal(cover.dataset.action, 'throw')
  assert.equal(el('bull-headline').textContent, 'Throw one dart at the bull')
  assert.match(el('bull-title').textContent, /round 1/)
  assert.match(el('bull-lanes').innerHTML, /Ann.*you.*Bob/s)
  assert.equal(el('bull-last').classList.contains('hidden'), true)
}))

test('the bull-off says the match is not scoring yet, on the cover and while the board shows',
  () => withDom(({ el }) => {
    syncBullScreen(bullView({}))
    assert.equal(el('bull-not-scoring').textContent, 'Not scoring yet · Bull-off')
    assert.equal(el('bull-not-scoring').classList.contains('hidden'), false)
    assert.equal(el('bull-screen').dataset.scoring, 'off')
    // dart in: the cover steps aside so the board can be checked; the panel still says so
    syncBullScreen(bullView({ mine_in: true }, [{ score: 'S16' }]))
    assert.equal(el('bull-screen').classList.contains('hidden'), true)
    assert.equal(el('bull-screen').dataset.scoring, 'off')
    assert.equal(el('bull-board-flag').textContent, 'Not scoring yet · Bull-off')
    assert.equal(el('bull-board-flag').classList.contains('hidden'), false)
    assert.equal((globalThis as any).document.body.dataset.bullScoring, 'off')
  }))

test('a tap takes it away; the next instruction brings it back', () => withDom(({ el }) => {
  syncBullScreen(bullView({}))
  const cover = el('bull-screen')
  cover.onclick()
  assert.equal(cover.classList.contains('hidden'), true)
  syncBullScreen(bullView({ opponent_in: true }))          // same instruction: stays away
  assert.equal(cover.classList.contains('hidden'), true)
  syncBullScreen(bullView({}, [{ score: 'S13' }]))         // now: pull — the BOARD shows
  assert.equal(cover.classList.contains('hidden'), true)
  assert.equal(el('bull-headline').textContent, 'Pull your dart')   // the turn line says the same words
  syncBullScreen(bullView({ mine_in: true, mine_pulled: true }))   // pulled: the next instruction is back
  assert.equal(cover.classList.contains('hidden'), false)
}))

test('names and scores are text, never markup', () => withDom(({ el }) => {
  const v = bullView({}, [{ score: '<b>x</b>' }])
  v.state.players = ['<img src=x>', 'Bob']
  syncBullScreen(v)
  assert.doesNotMatch(el('bull-lanes').innerHTML, /<img src=x>|<b>x<\/b>/)
}))

test('the opponent’s picture waits for the reveal, shows with it, and is let go after the handover',
  () => withDom(({ el, revoked }) => {
    initBullPics('board-mine')
    syncBullScreen(bullView({ round: 2, opponent_in: true }))
    offerBullCrop({ bull: 2, seat: 1, from: 'board-theirs' }, [new Uint8Array([1])])
    assert.doesNotMatch(el('bull-lanes').innerHTML, /blob:/)             // the round is open
    syncBullScreen(matchView())                                          // decided: revealed
    assert.equal(el('bull-headline').textContent, 'Bob won the bull-off')
    assert.equal(el('bull-starts').textContent, 'Bob starts')
    assert.equal(el('bull-starts').classList.contains('hidden'), false)
    assert.match(el('bull-lanes').innerHTML, /bull-winner-focus/)
    assert.match(el('bull-lanes').innerHTML, /src="blob:0"/)
    assert.match(el('bull-lanes').innerHTML, /closest/)
    // whole millimetres: 14.5 and 3.5 are two boards' numbers, not a ruler's
    assert.match(el('bull-lanes').innerHTML, /15 mm from the centre/)
    assert.doesNotMatch(el('bull-lanes').innerHTML, /14\.5/)
    // leg 1 has a dart: the screen goes, and the picture with it
    syncBullScreen(matchView({ state: { game: 'match501', players, legs: [0, 0], darts: [1, 0] } }))
    assert.equal(el('bull-screen').classList.contains('hidden'), true)
    assert.deepEqual(revoked, ['blob:0'])
  }))

test('no screen when not in an online match', () => withDom(({ el }) => {
  syncBullScreen({ online: { bound: false } } as any)
  assert.equal(el('bull-screen').classList.contains('hidden'), true)
  syncBullScreen(null)
  assert.equal(el('bull-screen').classList.contains('hidden'), true)
}))

test('"who throws first" steps aside by itself so the board is what the thrower sees', () => {
  withDom(({ el }) => {
    let t = 1000
    setBullClockForTest(() => t)
    syncBullScreen(matchView())
    assert.equal(el('bull-screen').classList.contains('hidden'), false)
    t += HANDOVER_MS - 1
    syncBullScreen(matchView())
    assert.equal(el('bull-screen').classList.contains('hidden'), false)
    t += 2
    syncBullScreen(matchView())                       // the next status envelope
    assert.equal(el('bull-screen').classList.contains('hidden'), true)
    assert.equal(el('match-ui-root').classList.contains('bull-handover-enter'), true)
    assert.equal(el('status-bar').classList.contains('bull-handover-enter'), true)
  })
})

test('the decided screen names the winner and who starts, and the winner lane is focused',
  () => withDom(({ el }) => {
    syncBullScreen(matchView())
    assert.equal(el('bull-headline').textContent, 'Bob won the bull-off')
    assert.equal(el('bull-starts').textContent, 'Bob starts')
    assert.match(el('bull-lanes').innerHTML, /bull-lane[^"]*is-best bull-winner-focus/)
    assert.equal(el('bull-not-scoring').classList.contains('hidden'), true)
  }))

test('"pull your dart" never steps aside: there is still something to do', () => {
  withDom(({ el }) => {
    let t = 1000
    setBullClockForTest(() => t)
    syncBullScreen(matchView({ awaiting_pull: true, held: [{ score: 'S19' }] }))
    t += HANDOVER_MS * 3
    syncBullScreen(matchView({ awaiting_pull: true, held: [{ score: 'S19' }] }))
    assert.equal(el('bull-screen').classList.contains('hidden'), false)
    assert.equal(el('bull-headline').textContent, 'Pull your dart')
  })
})

test('the bull-off names the match being decided (hub settings)', async () => {
  const { setHubFacts } = await import('../lib/turn_view.ts')
  setHubFacts({ cfg: { legs_to_win: 2, start: 501, double_out: true } })
  try {
    withDom(({ el }) => {
      syncBullScreen(bullView({}))
      assert.equal(el('bull-game').textContent, '501 · double-out · first to 2 legs')
    })
  } finally { setHubFacts(null) }
})

test('while my bull dart is in, the board shows — the result screen comes back after the pull', () => {
  // while the dart is in, show the regular board until it is pulled.
  // The board's mark on the drawing is how a player checks where it was scored.
  withDom(({ el }) => {
    syncBullScreen(bullView({ mine_in: true }, [{ score: 'S16' }]))
    assert.equal(el('bull-screen').classList.contains('hidden'), true, 'the board, not the cover')
    syncBullScreen(bullView({ mine_in: true, mine_pulled: true, opponent_in: true }))
    assert.equal(el('bull-screen').classList.contains('hidden'), false, 'after the pull: the bull-off screen')
  })
})

test('three seats: every lane is painted, and an out seat reads out, never an empty dart', () => withDom(({ el }) => {
  syncBullScreen({
    online: { bound: true, slot: 2, bull: { round: 2, mine_in: false, opponent_in: false, out: true, in_play: [0, 1],
      seats_in: [true, false, false], seats_pulled: [false, false, false],
      last_round: { round: 1, darts: { '0': '25', '1': '25', '2': 'MISS' }, mm: { '0': 9.5, '1': 9.5, '2': 180 },
                    reason: 'the darts are too close to call — ann and bob throw again' } } },
    state: { game: 'bulloff', players: ['ann', 'bob', 'cam'], legs: [0, 0, 0], darts: [0, 0, 0] }, held: [],
  } as any)
  assert.equal(el('bull-headline').textContent, 'Out of the bull-off')
  const lanes = el('bull-lanes').innerHTML
  assert.match(lanes, /ann.*dart is in.*bob.*to throw.*cam.*you.*out of the bull-off/s)
  assert.match(el('bull-last').innerHTML, /ann <b>25<\/b>.*bob <b>25<\/b>.*cam <b>MISS<\/b>/s)
}))

test('three seats: the board in seat 2 still keeps its own close-up for the reveal', () => withDom(() => {
  initBullPics('board-cam')
  const v = {
    online: { bound: true, slot: 2, bull: { round: 1, mine_in: true, opponent_in: false, in_play: [0, 1, 2], out: false,
      seats_in: [false, false, true], seats_pulled: [false, false, true] } },
    state: { game: 'bulloff', players: ['ann', 'bob', 'cam'], legs: [0, 0, 0], darts: [0, 0, 0] }, held: [],
  } as any
  syncBullScreen(v)
  offerBullCrop({ bull: 1, seat: 2, from: 'board-cam' }, [new Uint8Array([1])])
  syncBullScreen({ ...v, online: { ...v.online, bull: null }, state: { ...v.state, game: 'match501' },
    bull_result: { round: 1, darts: { '0': '25', '1': 'S5', '2': 'BULL' }, mm: { '0': 9, '1': 40, '2': 1 }, starter: 2, by: 'cam' } })
  // the reveal's own lane carries its picture
  const g = globalThis as any
  assert.match(g.document.getElementById('bull-lanes').innerHTML, /cam.*bull-pic/s)
}))

test('my board while my dart is in, then both lanes with my dart shown once I pull',
  () => withDom(({ el }) => {
    initBullPics('board-mine')
    const cover = el('bull-screen')
    syncBullScreen(bullView({ mine_in: true }, [{ score: 'S20', confirmed: { x: 0, y: 30 } }]))
    assert.equal(cover.classList.contains('hidden'), true, 'the board, to check or correct the dart')
    offerBullCrop({ bull: 1, seat: 0, from: 'board-mine' }, [new Uint8Array([1])])
    syncBullScreen(bullView({ mine_in: true, mine_pulled: true }))            // pulled
    assert.equal(cover.classList.contains('hidden'), false)
    const lanes = el('bull-lanes').innerHTML
    assert.match(lanes, /is-you is-shown.*src="blob:0".*S20.*30 mm from the centre/s)
    assert.match(lanes, /Bob.*to throw/s)
    syncBullScreen(bullView({ mine_in: true, mine_pulled: true, opponent_in: true }))
    assert.match(el('bull-lanes').innerHTML, /Bob.*dart is in.*hidden until both are pulled/s)
  }))

// Every shown lane has the
// same rows in the same order, so the shared grid gives each photo the same square.
const lanesOf = (html: string) => html.split('<div class="bull-lane').slice(1)
const rowsOf = (lane: string) => [...lane.matchAll(/class="(bull-[a-z-]+)[ "]/g)].map((m) => m[1])

test('the decided screen: every lane the same rows, a frame for each photo, the player named on their colour',
  () => withDom(({ el }) => {
    initBullPics('board-mine')
    syncBullScreen(matchView())
    offerBullCrop({ bull: 2, seat: 1, from: 'board-theirs' }, [new Uint8Array([1])])   // only theirs arrived
    const lanes = lanesOf(el('bull-lanes').innerHTML)
    assert.equal(lanes.length, 2)
    // my lane keeps an empty frame of the same size, so the two photos stand side by side
    assert.deepEqual(rowsOf(lanes[0]!), ['bull-who', 'bull-who-name', 'bull-you', 'bull-pic', 'bull-score', 'bull-mm', 'bull-tag'])
    assert.deepEqual(rowsOf(lanes[1]!), ['bull-who', 'bull-who-name', 'bull-pic', 'bull-score', 'bull-mm', 'bull-tag'])
    assert.match(lanes[0]!, /class="bull-pic is-empty"/)
    assert.match(lanes[1]!, /class="bull-pic" alt="Bob’s bull-off dart" src="blob:/)
    // the tag row is there in both; only the winner's says it
    assert.match(lanes[1]!, /<div class="bull-tag">closest<\/div>/)
    assert.match(lanes[0]!, /<div class="bull-tag" aria-hidden="true">&nbsp;<\/div>/)
    // the player's name on the player's colour
    assert.match(lanes[0]!, /class="bull-who-name" style="background:#[0-9a-f]{6};color:#[0-9a-f]{6}">Ann</)
    // winner focus is a class on the lane, not an extra row
    assert.match(lanes[1]!, /^ is-best bull-winner-focus is-shown/)
  }))

test('no photo anywhere (the LAN page): no empty frames', () => withDom(({ el }) => {
  syncBullScreen(matchView())
  assert.doesNotMatch(el('bull-lanes').innerHTML, /bull-pic/)
}))

test('a tied round shows every photo at one size, each with its name', () => withDom(({ el }) => {
  initBullPics('board-mine')
  const v = bullView({ round: 2, last_round: { round: 1, darts: { '0': '25', '1': '25' }, mm: { '0': 10, '1': 10.4 }, reason: 'the darts tied' } })
  syncBullScreen(v)
  offerBullCrop({ bull: 1, seat: 1, from: 'board-theirs' }, [new Uint8Array([1])])
  offerBullCrop({ bull: 1, seat: 0, from: 'board-mine' }, [new Uint8Array([2])])
  const last = el('bull-last').innerHTML
  assert.equal((last.match(/class="bull-pic bull-pic-sm"/g) || []).length, 2, last)
}))

/** Live /status envelopes of one online match, in the four bull-off phases the board sees. */
const pendingBull = () => bullView({})
const oneThrown = () => bullView({ opponent_in: true })
const decided = () => matchView()
const leg1 = () => matchView({ state: { game: 'match501', players, legs: [0, 0], darts: [1, 0] } })
const scoresOf = (el: (id: string) => any) => [el('remaining-0').textContent, el('remaining-1').textContent]

test('phase a: bull-off pending — cover, scores hidden, badge on', () => withDom(({ el }) => {
  syncBullScreen(pendingBull())
  assert.equal(el('bull-screen').classList.contains('hidden'), false)
  assert.equal(el('bull-headline').textContent, 'Throw one dart at the bull')
  assert.deepEqual(scoresOf(el), ['—', '—'])
  assert.equal(el('bull-not-scoring').classList.contains('hidden'), false)
  assert.equal(el('bull-not-scoring').textContent, 'Not scoring yet · Bull-off')
}))

test('phase b: one bull dart in — cover, scores hidden, badge on', () => withDom(({ el }) => {
  syncBullScreen(oneThrown())
  assert.equal(el('bull-screen').classList.contains('hidden'), false)
  assert.match(el('bull-detail').textContent, /dart is in/)
  assert.deepEqual(scoresOf(el), ['—', '—'])
  assert.equal(el('bull-not-scoring').classList.contains('hidden'), false)
}))

test('phase c: bull-off decided — decided screen, badge off', () => withDom(({ el }) => {
  syncBullScreen(decided())
  assert.equal(el('bull-screen').classList.contains('hidden'), false)
  assert.equal(el('bull-headline').textContent, 'Bob won the bull-off')
  assert.equal(el('bull-starts').textContent, 'Bob starts')
  assert.equal(el('bull-not-scoring').classList.contains('hidden'), true)
}))

test('phase d: leg 1 running — no cover, no badge', () => withDom(({ el }) => {
  syncBullScreen(leg1())
  assert.equal(el('bull-screen').classList.contains('hidden'), true)
  assert.equal(el('bull-not-scoring').classList.contains('hidden'), true)
}))
