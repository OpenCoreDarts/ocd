import { test } from 'node:test'
import assert from 'node:assert/strict'
import { flushHighFinishCamForTest, paintOppCam, resetOppCamForTest, syncOppCam } from './opp_cam.ts'
import {
  flushHighFinishHoldForTest, initCropStrip, noteVisitWarp, offerCrop, resetCropStripForTest, syncCropStrip,
} from './dart_crop_strip.ts'

// Two seats, this board is seat 0, and it is the opponent's turn with no dart yet.
const waiting = (over: Record<string, unknown> = {}) => ({
  bound: true, slot: 0, match_id: 'm1', opponent_board: { name: 'Sam' }, is_my_turn: false,
  waiting_on: 'opponent_throwing', bull: null, last_seq: 10, open_visit: { seat: null, darts: [] }, ...over,
})
const thrown = (seq: number) => waiting({ last_seq: seq, open_visit: { seat: 1, darts: [{ score: 'T20' }] } })
const mine = (seq: number) => waiting({ last_seq: seq, is_my_turn: true, waiting_on: null })

type El = {
  attrs: Map<string, string>; cls: Set<string>; onclick: (() => void) | null; onkeydown: any
  src: string | null; textContent: string
  getAttribute(n: string): string | null; setAttribute(n: string, v: string): void
  removeAttribute(n: string): void; hasAttribute(n: string): boolean
  classList: { add(c: string): void; remove(c: string): void; contains(c: string): boolean }
}

/** node --test has no DOM: the camera cover, and the close-up cover beside it. */
function withDom(fn: (el: (id: string) => El) => void): void {
  const g = globalThis as any
  const prev = g.document, prevCreate = URL.createObjectURL, prevRevoke = URL.revokeObjectURL
  const els = new Map<string, El>()
  const mk = (): El => {
    const attrs = new Map<string, string>(), cls = new Set<string>(['hidden'])
    return {
      attrs, cls, onclick: null, onkeydown: null, src: null, textContent: '',
      getAttribute: (n) => attrs.get(n) ?? null,
      setAttribute: (n, v) => { attrs.set(n, v) },
      removeAttribute: (n) => { attrs.delete(n) },
      hasAttribute: (n) => attrs.has(n),
      classList: { add: (c) => { cls.add(c) }, remove: (c) => { cls.delete(c) }, contains: (c) => cls.has(c) },
    }
  }
  for (const id of ['opp-cam', 'dart-crops', 'dart-crop-img', 'dart-crop-cap', 'dart-crop-switch',
    'dart-prev', 'dart-next', 'dart-pills', 'dart-crop-hint', 'dart-view-photo', 'dart-view-board',
    'dart-crop-review', 'dart-crop-review-bar', 'dart-crop-review-close', 'bull-screen']) els.set(id, mk())
  const pills = [0, 1, 2, 3].map((k) => {
    const p: any = mk()
    p.dataset = { pos: String(k) }; p.attrs = {} as Record<string, string>
    p.setAttribute = (n: string, v: string) => { p.attrs[n] = v }
    return p
  })
  ;(els.get('dart-pills') as any).querySelectorAll = () => pills
  g.document = { getElementById: (id: string) => els.get(id) ?? null }
  let n = 0
  URL.createObjectURL = (() => `blob:${n++}`) as any
  URL.revokeObjectURL = (() => {}) as any
  try { fn((id) => els.get(id)!) } finally {
    resetOppCamForTest(); resetCropStripForTest()
    g.document = prev; URL.createObjectURL = prevCreate; URL.revokeObjectURL = prevRevoke
  }
}
/** The camera is the picture on the board: not display:none, and not the warm (invisible) stream. */
const picture = (e: El) => !e.cls.has('hidden') && !e.cls.has('opp-warm')
const shown = picture
/** What the page's host does once the opponent's camera is playing in the cover's video. */
const feedLive = (e: El, on = true) => { if (on) e.setAttribute('data-feed', 'live'); else e.removeAttribute('data-feed'); paintOppCam() }

test('their turn, no dart yet: the page asks for their camera; it covers the board once it plays', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    syncOppCam(waiting())
    assert.equal(cam.hasAttribute('data-want'), true)
    assert.equal(shown(cam), false, 'not sharing (no feed): nothing changes')
    feedLive(cam)
    assert.equal(shown(cam), true)
    assert.equal(cam.cls.has('flex'), true)
  })
})

test('their first dart takes the camera away, and my turn never asks for it', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    syncOppCam(waiting()); feedLive(cam)
    syncOppCam(thrown(11))
    assert.equal(shown(cam), false)
    assert.equal(cam.hasAttribute('data-want'), false)
    syncOppCam(mine(12))
    assert.equal(shown(cam), false)
    assert.equal(cam.hasAttribute('data-want'), false)
  })
})

test('my turn keeps a playing camera warm: subscribed, not the picture', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    syncOppCam(waiting()); feedLive(cam)
    syncOppCam(mine(12))
    assert.equal(picture(cam), false)
    assert.equal(cam.cls.has('opp-warm'), true)
    assert.equal(cam.cls.has('hidden'), false, 'display:none would stop the picture decoding')
    assert.equal(cam.hasAttribute('data-arm'), true)
    assert.equal(cam.hasAttribute('data-want'), false)
    assert.equal(cam.getAttribute('aria-hidden'), 'true')
    assert.equal(cam.onclick, null)
  })
})

test('a bounce-out puts their camera over the close-up; a visible miss or scoring dart keeps the close-up', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    initCropStrip('board-me')
    syncCropStrip(waiting() as any)
    syncOppCam(waiting()); feedLive(cam)
    // A visible miss (e.g. near a double) keeps its board close-up instead of switching to the front cam.
    syncOppCam(waiting({ last_seq: 11, open_visit: { seat: 1, darts: [{ score: 'MISS' }] } }))
    offerCrop({ visit: 'm1:4', idx: 0, from: 'board-opp', seat: 1, score: 'MISS' } as any, [new Uint8Array([1])])
    assert.equal(picture(cam), false)
    assert.equal(shown(el('dart-crops')), true, 'visible miss keeps its close-up')
    // A bounce-out leaves no dart on the board, so their camera comes back over the close-up.
    syncOppCam(waiting({ last_seq: 12, open_visit: { seat: 1, darts: [{ score: 'MISS' }, { score: 'BO' }] } }))
    assert.equal(picture(cam), true)
    assert.equal(shown(el('dart-crops')), false, 'bounce-out switches back to their camera')
    syncOppCam(waiting({ last_seq: 13, open_visit: { seat: 1, darts: [{ score: 'MISS' }, { score: 'BO' }, { score: 'T20' }] } }))
    offerCrop({ visit: 'm1:4', idx: 2, from: 'board-opp', seat: 1, score: 'T20' } as any, [new Uint8Array([2])])
    assert.equal(picture(cam), false)
    assert.equal(shown(el('dart-crops')), true)
  })
})

test('their first close-up, before the journal has the dart, takes the camera away too', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    initCropStrip('board-me')
    syncCropStrip(waiting() as any)
    syncOppCam(waiting()); feedLive(cam)
    assert.equal(shown(cam), true)
    offerCrop({ visit: 'm1:4', idx: 0, from: 'board-opp', seat: 1, score: 'T20' } as any, [new Uint8Array([1])])
    assert.equal(shown(el('dart-crops')), true, 'the close-up is the one picture')
    assert.equal(shown(cam), false)
  })
})

test('a tap shows the board, and it stays the board until their next visit', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    syncOppCam(waiting()); feedLive(cam)
    cam.onclick!()
    assert.equal(shown(cam), false)
    assert.equal(cam.hasAttribute('data-want'), false, 'the camera may be let go')
    syncOppCam(waiting({ last_seq: 11 }))
    feedLive(cam)
    assert.equal(shown(cam), false)
    syncOppCam(thrown(12)); syncOppCam(mine(13)); syncOppCam(waiting({ last_seq: 20 }))
    assert.equal(shown(cam), true, 'their next visit brings it back')
  })
})

test('the feed going away (they stop sharing, the lane drops) shows the board at once', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    syncOppCam(waiting()); feedLive(cam)
    feedLive(cam, false)
    assert.equal(shown(cam), false)
    assert.equal(cam.onclick, null)
  })
})

test('without the cover in the page (an older host) nothing throws', () => {
  const g = globalThis as any
  const prev = g.document
  g.document = { getElementById: () => null }
  try { syncOppCam(waiting()); paintOppCam() } finally { resetOppCamForTest(); g.document = prev }
})

// Three seats ("yes, build it for 3+ players"): I am seat 0, Bea 1, Cid 2.
const three = (over: Record<string, unknown> = {}) => waiting({
  opponent_board: undefined, other_boards: [{ seat: 1, name: 'Bea' }, { seat: 2, name: 'Cid' }], ...over,
})
const at = (holder: number, next = holder) => ({ display_current: holder, current: next })
/** The host's camera now playing: whose (`data-feed-cam` is the publisher's identity). */
const feedFrom = (e: El, identity: string) => { e.setAttribute('data-feed-cam', identity); feedLive(e) }

test('the page names the seat it wants and the one it keeps warm', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    syncOppCam(waiting())
    assert.equal(cam.getAttribute('data-want'), 'seat-1')
    assert.equal(cam.getAttribute('data-arm'), 'seat-1')
    syncOppCam(waiting({ slot: 1, last_seq: 11 }))
    assert.equal(cam.getAttribute('data-want'), 'seat-0', 'from seat 1 the opponent is seat 0')
  })
})

test('three seats: B throws, B\'s camera; C throws, C\'s camera; my visit, none', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    syncOppCam(three(), at(1)); feedFrom(cam, 'cam-seat-1-abc')
    assert.equal(cam.getAttribute('data-want'), 'seat-1')
    assert.equal(picture(cam), true)
    syncOppCam(three({ last_seq: 11, waiting_on: 'opponent_not_pulled',
      open_visit: { seat: 1, darts: [{ score: 'T20' }, { score: 'T20' }, { score: 'T20' }] } }), at(1, 2))
    assert.equal(cam.getAttribute('data-arm'), 'seat-2', 'B is done: C is warmed next')
    assert.equal(picture(cam), false)
    syncOppCam(three({ last_seq: 12 }), at(2)); feedFrom(cam, 'cam-seat-2-board-x')
    assert.equal(cam.getAttribute('data-want'), 'seat-2')
    assert.equal(picture(cam), true)
    syncOppCam(three({ last_seq: 13, waiting_on: null, is_my_turn: true }), at(0))
    assert.equal(cam.hasAttribute('data-want'), false)
    assert.equal(picture(cam), false)
    assert.equal(cam.getAttribute('data-arm'), 'seat-1')
  })
})

test('three seats: another seat\'s camera playing is never the thrower\'s picture', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    syncOppCam(three(), at(2)); feedFrom(cam, 'cam-seat-1-abc')
    assert.equal(picture(cam), false, 'C throws, B\'s feed still on: the board')
    feedFrom(cam, 'cam-seat-2-def')
    assert.equal(picture(cam), true)
  })
})

test('three seats: a thrower without a camera, nothing; a bounce-out brings theirs back', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    syncOppCam(three(), at(2))
    assert.equal(cam.getAttribute('data-want'), 'seat-2')
    assert.equal(shown(cam), false, 'C shares nothing: no other seat\'s camera instead')
    feedFrom(cam, 'cam-seat-2-def')
    syncOppCam(three({ last_seq: 11, open_visit: { seat: 2, darts: [{ score: 'T20' }] } }), at(2))
    assert.equal(picture(cam), false)
    syncOppCam(three({ last_seq: 12, open_visit: { seat: 2, darts: [{ score: 'T20' }, { score: 'MISS' }] } }), at(2))
    assert.equal(picture(cam), false, 'visible miss keeps the board')
    syncOppCam(three({ last_seq: 13, open_visit: { seat: 2, darts: [{ score: 'T20' }, { score: 'MISS' }, { score: 'BO' }] } }), at(2))
    assert.equal(picture(cam), true)
  })
})

test('a high finish shows the winning dart first, then cuts to Player Cam', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    initCropStrip('board-me')
    const checking = waiting({
      last_seq: 14, waiting_on: 'opponent_not_pulled',
      open_visit: { seat: 1, darts: [{ score: 'T20' }, { score: 'T20' }, { score: 'D20' }] },
    })
    syncCropStrip(checking as any, { checkout: true, visitTotal: 100, opponentAvg: 50, throwerSeat: 1 })
    offerCrop({ visit: 'm1:4', idx: 0, from: 'board-opp', seat: 1 } as any, [new Uint8Array([1])])
    offerCrop({ visit: 'm1:4', idx: 1, from: 'board-opp', seat: 1 } as any, [new Uint8Array([2])])
    offerCrop({ visit: 'm1:4', idx: 2, from: 'board-opp', seat: 1 } as any, [new Uint8Array([3])])
    noteVisitWarp('blob:warp')
    syncOppCam(checking); feedLive(cam)
    assert.equal(shown(el('dart-crops')), true, 'winning dart first')
    assert.equal(picture(cam), false)
    flushHighFinishHoldForTest()
    assert.equal(cam.getAttribute('data-want'), 'seat-1')
    assert.equal(picture(cam), true, 'then Player Cam')
    cam.onclick!()
    assert.equal(picture(cam), false, 'a tap releases Player Cam')
    assert.equal(shown(el('dart-crops')), true, 'winning dart is back')
  })
})

test('a high finish without a live camera keeps the winning dart close-up', () => {
  withDom((el) => {
    const cam = el('opp-cam')
    initCropStrip('board-me')
    const checking = waiting({
      last_seq: 14, waiting_on: 'opponent_not_pulled',
      open_visit: { seat: 1, darts: [{ score: 'T20' }, { score: 'T20' }, { score: 'D20' }] },
    })
    syncCropStrip(checking as any, { checkout: true, visitTotal: 100, opponentAvg: 50, throwerSeat: 1 })
    offerCrop({ visit: 'm1:4', idx: 0, from: 'board-opp', seat: 1 } as any, [new Uint8Array([1])])
    offerCrop({ visit: 'm1:4', idx: 1, from: 'board-opp', seat: 1 } as any, [new Uint8Array([2])])
    offerCrop({ visit: 'm1:4', idx: 2, from: 'board-opp', seat: 1 } as any, [new Uint8Array([3])])
    noteVisitWarp('blob:warp')
    syncOppCam(checking)
    flushHighFinishHoldForTest()
    assert.equal(cam.getAttribute('data-want'), 'seat-1')
    assert.equal(picture(cam), false, 'no feed: camera stays hidden')
    assert.equal(shown(el('dart-crops')), true, 'never a blank screen')
    flushHighFinishCamForTest()
    syncOppCam(null)
    assert.equal(cam.hasAttribute('data-want'), false)
  })
})
