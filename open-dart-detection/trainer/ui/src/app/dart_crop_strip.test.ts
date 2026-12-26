import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  cropSpans, flushHighFinishHoldForTest, flushVisitViewerHoldForTest,
  hasPreviousVisit, initCropStrip, isReviewingPrevious, noteBoardTick, noteVisitWarp, offerCrop,
  onHighFinishCam, openPreviousVisit, resetCropStripForTest, setCropPerf, syncCropStrip,
} from './dart_crop_strip.ts'

const ME = 0, OPP = 1
const D = (score: string, x = 0) => ({ score, ring: 'single', sector: 20, x, y: 50 })
const opp = (...darts: unknown[]) => ({ slot: ME, is_my_turn: false, open_visit: { seat: OPP, darts } })
const mine = (...darts: unknown[]) => ({ slot: ME, is_my_turn: true, open_visit: { seat: ME, darts } })
const idle = (myTurn: boolean) => ({ slot: ME, is_my_turn: myTurn, open_visit: { seat: null, darts: [] } })
const crop = (idx: number, over: Record<string, unknown> = {}) =>
  ({ visit: 'm1:4', idx, from: 'board-opp', ...over }) as any
const BYTES = [new Uint8Array([0xff, 0xd8, 1])]

type FakeEl = {
  hidden: boolean; src: string | null; text: string; onclick: (() => void) | null
  onload: (() => void) | null
  classList: { add(...c: string[]): void; remove(...c: string[]): void; contains(c: string): boolean }
  removeAttribute(n: string): void; textContent: string; innerHTML: string
}

/** node --test has no DOM: the cover (#dart-crops), its one image and its caption. */
function withDom<T>(fn: (dom: { el: (id: string) => FakeEl; made: string[]; revoked: string[] }) => T): T {
  const g = globalThis as any
  const prevDoc = g.document, prevCreate = URL.createObjectURL, prevRevoke = URL.revokeObjectURL
  const els = new Map<string, FakeEl>()
  const mk = (): FakeEl => {
    const cls = new Set<string>(['hidden'])
    const e: any = {
      src: null, onclick: null, onload: null, textContent: '', innerHTML: '',
      classList: {
        add: (...c: string[]) => { c.forEach(x => cls.add(x)) }, remove: (...c: string[]) => { c.forEach(x => cls.delete(x)) },
        contains: (c: string) => cls.has(c),
      },
      removeAttribute(n: string) { if (n === 'src') e.src = null },
    }
    Object.defineProperty(e, 'hidden', {
      get: () => cls.has('hidden'),
      set: (v: boolean) => { if (v) cls.add('hidden'); else cls.delete('hidden') },
    })
    Object.defineProperty(e, 'text', { get: () => e.textContent })
    return e
  }
  const ids = ['dart-crops', 'dart-crop-img', 'dart-crop-svg', 'dart-crop-cap', 'dart-crop-switch', 'dart-view-photo', 'dart-view-board',
    'dart-prev', 'dart-next', 'dart-crop-hint', 'dart-pills', 'dart-crop-review', 'dart-crop-review-bar',
    'dart-crop-review-close', 'bull-screen']
  for (const id of ids) els.set(id, mk())
  // the four pills under the picture (dart 1 · 2 · 3 · All), as index.html has them
  const pills = [0, 1, 2, 3].map((k) => {
    const p: any = mk()
    p.dataset = { pos: String(k) }; p.innerHTML = ''; p.attrs = {} as Record<string, string>
    p.setAttribute = (n: string, v: string) => { p.attrs[n] = v }
    return p
  })
  ;(els.get('dart-pills') as any).querySelectorAll = () => pills
  for (const [k, p] of pills.entries()) els.set('pill' + k, p)
  g.document = { getElementById: (id: string) => els.get(id) ?? null }
  const made: string[] = [], revoked: string[] = []
  let n = 0
  URL.createObjectURL = (() => { const u = `blob:${n++}`; made.push(u); return u }) as any
  URL.revokeObjectURL = ((u: string) => { revoked.push(u) }) as any
  try {
    return fn({ el: (id) => els.get(id)!, made, revoked })
  } finally {
    resetCropStripForTest()
    g.document = prevDoc
    URL.createObjectURL = prevCreate
    URL.revokeObjectURL = prevRevoke
  }
}

test('before initCropStrip, syncCropStrip and offerCrop do nothing', () => {
  withDom(({ el, made }) => {
    syncCropStrip(opp(D('T20')))
    offerCrop(crop(0), BYTES)
    assert.equal(el('dart-crops').hidden, true)
    assert.deepEqual(made, [])                       // the LAN build never even makes a blob
  })
})

test('the opponent\'s dart covers the board: one picture, its score under it', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20')))
    offerCrop(crop(0), BYTES)
    assert.equal(el('dart-crops').hidden, false)
    assert.equal(el('dart-crop-img').src, 'blob:0')
    assert.equal(el('dart-crop-cap').text, 'T20')
  })
})

test('it is always the LAST dart: a new one replaces the picture and the score', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20', 1)))
    offerCrop(crop(0), BYTES)
    offerCrop(crop(1), BYTES)                         // the crop beats the journal
    assert.equal(el('dart-crop-img').src, 'blob:1')
    assert.equal(el('dart-crop-cap').text, '')        // dart 2's score is not known yet
    syncCropStrip(opp(D('T20', 1), D('5', 2)))
    assert.equal(el('dart-crop-img').src, 'blob:1')
    assert.equal(el('dart-crop-cap').text, '5')
  })
})

test('a last dart with no picture shows the BOARD, never the previous dart\'s photo', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20', 1)))
    offerCrop(crop(0), BYTES)
    syncCropStrip(opp(D('T20', 1), D('MISS', 2)))     // a bounce-out: no crop comes
    assert.equal(el('dart-crops').hidden, true)
    assert.equal(el('dart-crop-img').src, null)
  })
})

test('a corrected score repaints the caption and leaves the picture alone', () => {
  withDom(({ el, made }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('20', 1)))
    offerCrop(crop(0), BYTES)
    syncCropStrip(opp(D('T20', 1)))
    assert.equal(el('dart-crop-cap').text, 'T20')
    assert.equal(el('dart-crop-img').src, 'blob:0')
    assert.equal(made.length, 1)
  })
})

test('a tap takes the picture away — the whole board, all markers — until the next dart', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20', 1)))
    offerCrop(crop(0), BYTES)
    el('dart-crops').onclick!()
    assert.equal(el('dart-crops').hidden, true)
    syncCropStrip(opp(D('T20', 1)))                   // the next envelope must not bring it back
    assert.equal(el('dart-crops').hidden, true)
    syncCropStrip(opp({ ...D('20', 1), ring: 'single' }))   // nor a correction of that dart
    assert.equal(el('dart-crops').hidden, true)
    offerCrop(crop(1), BYTES)                         // the next dart does
    assert.equal(el('dart-crops').hidden, false)
    assert.equal(el('dart-crop-img').src, 'blob:1')
  })
})

test('own visit: nothing covers the board and an own-board crop is revoked, not painted', () => {
  withDom(({ el, revoked }) => {
    initCropStrip('board-me')
    syncCropStrip(mine(D('T20')))
    offerCrop(crop(0, { from: 'board-me' }), BYTES)
    assert.equal(el('dart-crops').hidden, true)
    assert.deepEqual(revoked, ['blob:0'])
  })
})

test('the pull uncovers the board and lets go of the picture', () => {
  withDom(({ el, revoked }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20')))
    offerCrop(crop(0), BYTES)
    syncCropStrip(idle(true))
    assert.equal(el('dart-crops').hidden, true)
    assert.equal(el('dart-crop-img').src, null)
    assert.equal(el('dart-crop-cap').text, '')
    assert.deepEqual(revoked, [], 'kept for previous-visit review')
    syncCropStrip(null)
    assert.deepEqual(revoked, ['blob:0'])
  })
})

test('not in a match any more: the cover goes', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20')))
    offerCrop(crop(0), BYTES)
    syncCropStrip(null)
    assert.equal(el('dart-crops').hidden, true)
  })
})

test('a page re-boot lets go of the old pictures', () => {
  withDom(({ el, revoked }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20')))
    offerCrop(crop(0), BYTES)
    initCropStrip('board-me')
    assert.equal(el('dart-crops').hidden, true)
    assert.deepEqual(revoked, ['blob:0'])
  })
})

test('cropSpans: score-to-painted on the page clock, the board stamps kept beside it', () => {
  withDom(({ el }) => {
    let now = 1000
    initCropStrip('board-me', { now: () => now })
    setCropPerf(true)
    syncCropStrip(opp(D('T20')))                     // the score appears at 1000
    now = 1180
    offerCrop(crop(0, { tHoldMs: 1_700_000_000_000, tSentMs: 1_700_000_000_040 }), BYTES)
    assert.deepEqual(cropSpans(), [])                // not painted until the image loaded
    now = 1215
    el('dart-crop-img').onload!()
    assert.deepEqual(cropSpans(), [{
      visit: 'm1:4', idx: 0, scoreToPaintedMs: 215,
      tHoldMs: 1_700_000_000_000, tSentMs: 1_700_000_000_040,
      tickToScoreMs: null,                           // no board tick came before that score
    }])
    assert.equal((globalThis as any).__dartCropSpans, cropSpans())
  })
})

test('cropSpans: a picture that beat its score gets a NEGATIVE span once the score arrives', () => {
  withDom(({ el }) => {
    let now = 500
    initCropStrip('board-me', { now: () => now })
    setCropPerf(true)
    syncCropStrip(idle(false))
    offerCrop(crop(0), BYTES)
    el('dart-crop-img').onload!()                    // painted at 500
    assert.equal(cropSpans()[0]!.scoreToPaintedMs, null)
    now = 760
    syncCropStrip(opp(D('T20')))                     // the score arrives 260 ms later
    assert.equal(cropSpans()[0]!.scoreToPaintedMs, -260)
  })
})

test('cropSpans: the second dart is measured against ITS score, not the first one\'s', () => {
  withDom(({ el }) => {
    let now = 0
    initCropStrip('board-me', { now: () => now })
    setCropPerf(true)
    syncCropStrip(opp(D('T20', 1)))
    offerCrop(crop(0), BYTES); el('dart-crop-img').onload!()
    now = 5000
    syncCropStrip(opp(D('T20', 1), D('5', 2)))        // dart 2's score at 5000 (the board shows)
    now = 5120
    offerCrop(crop(1), BYTES); el('dart-crop-img').onload!()
    assert.deepEqual(cropSpans().map((r) => [r.idx, r.scoreToPaintedMs]), [[0, 0], [1, 120]])
  })
})

test('cropSpans records nothing while perf is off', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    setCropPerf(false)
    syncCropStrip(opp(D('T20')))
    offerCrop(crop(0), BYTES)
    el('dart-crop-img').onload?.()
    assert.deepEqual(cropSpans(), [])
  })
})

test('a crop right after a page re-boot is taken: the last online view is replayed', () => {
  // initCropStrip builds a fresh strip; without the replay it knows no seat or turn until
  // the next /status render, and the first close-up after a re-boot is refused.
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20')))
    initCropStrip('board-me')                         // the lane restarted
    offerCrop(crop(0), BYTES)
    assert.equal(el('dart-crops').hidden, false)
    assert.equal(el('dart-crop-cap').text, 'T20')
  })
})

// ---- the score the board says, and the page's own share of the delay ----------------------

test('the caption is there WITH the picture when the board said the score', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(idle(false))
    offerCrop(crop(0, { score: 'T20' }), BYTES)
    assert.equal(el('dart-crops').hidden, false)
    assert.equal(el('dart-crop-cap').text, 'T20')
    syncCropStrip(opp(D('S20')))                     // the journal says otherwise: it wins
    assert.equal(el('dart-crop-cap').text, 'S20')
  })
})

test('cropSpans still measures against the JOURNAL score, not the one the board said', () => {
  withDom(({ el }) => {
    let now = 500
    initCropStrip('board-me', { now: () => now })
    setCropPerf(true)
    syncCropStrip(idle(false))
    offerCrop(crop(0, { score: 'T20' }), BYTES)
    el('dart-crop-img').onload!()                    // painted at 500, captioned by the board
    assert.equal(cropSpans()[0]!.scoreToPaintedMs, null)
    now = 760
    syncCropStrip(opp(D('T20')))
    assert.equal(cropSpans()[0]!.scoreToPaintedMs, -260)
  })
})

test('cropSpans: tickToScoreMs is the page\'s own part — board tick heard to score shown', () => {
  withDom(({ el }) => {
    let now = 1000
    initCropStrip('board-me', { now: () => now })
    setCropPerf(true)
    syncCropStrip(idle(false))
    offerCrop(crop(0), BYTES)
    el('dart-crop-img').onload!()
    now = 1400
    noteBoardTick()                                  // the board says: my state moved
    now = 1450
    noteBoardTick()                                  // a second tick must not shorten the span
    now = 1730
    syncCropStrip(opp(D('T20')))                     // the re-read it caused has landed
    assert.equal(cropSpans()[0]!.tickToScoreMs, 330)
  })
})

test('cropSpans: a tick already answered by an earlier read is not counted again', () => {
  withDom(({ el }) => {
    let now = 0
    initCropStrip('board-me', { now: () => now })
    setCropPerf(true)
    noteBoardTick()                                  // the pull's tick…
    now = 200
    syncCropStrip(idle(false))                       // …answered: no score in it
    now = 20_000
    offerCrop(crop(0), BYTES)
    el('dart-crop-img').onload!()
    syncCropStrip(opp(D('T20')))                     // a timer read, no tick before it
    assert.equal(cropSpans()[0]!.tickToScoreMs, null)
  })
})


// while the opponent checks their darts, their photo is full size, with a
// Photo/Board switch to compare with the drawn board, and the dart fields show the corrections.
// It lasts until they pull.
const ev = { stopPropagation() {} }

/** What a button under the picture says (only which dart, 1 · 2 · 3 · All). */
const pillText = (el: (id: string) => FakeEl, k: number) =>
  String((el('pill' + k) as any).textContent) + String((el('pill' + k) as any).innerHTML)   // the fake keeps both apart
/** A score token: T20, D16, S5, MISS, BULL, 25, BO — none of them belongs on a button. */
const SCORE = /\b([TDS]\d+|MISS|BULL|BO|25|50)\b/
const pillOn = (el: (id: string) => FakeEl, k: number) => el('pill' + k).classList.contains('is-on')

function fullVisitWithPhoto(el: (id: string) => FakeEl) {
  initCropStrip('board-me')
  syncCropStrip(opp(D('T20', 1), D('T20', 2), D('S5', 3)))
  offerCrop(crop(0), BYTES); offerCrop(crop(1), BYTES)
  noteVisitWarp('blob:warp-early')                  // a board picture from mid-visit: not yet
  offerCrop(crop(2), BYTES)
  assert.equal(el('dart-crop-img').src, 'blob:2', 'the last dart until their board arrives')
  assert.equal(el('dart-crop-switch').hidden, true, 'no switch before their board is here')
  noteVisitWarp('blob:warp')
  flushVisitViewerHoldForTest()                       // dart 3 first, then All
}

test('while they check their darts: their photo full size, buttons 1 · 2 · 3 · All under it, with the Photo/Board switch', () => {
  withDom(({ el }) => {
    fullVisitWithPhoto(el)
    assert.equal(el('dart-crops').hidden, false)
    assert.equal(el('dart-crop-img').src, 'blob:warp')
    assert.deepEqual([0, 1, 2, 3].map(k => pillText(el, k)), ['1', '2', '3', 'All'])
    assert.equal(el('dart-crop-switch').hidden, false)
  })
})

// A three-seat match on the phone.
test('their visit: each dart\'s score once — in the slots; no caption repeats it, no hint line', () => {
  withDom(({ el }) => {
    fullVisitWithPhoto(el)                                  // opens on the whole board
    assert.equal(el('dart-crop-cap').text, '', 'no "T20 · T20 · S5" under the photo')
    assert.equal(el('dart-crop-hint').text, '', 'no "◀ ▶ dart 1 · 2 · 3 …" line: the ? help has it')
    assert.equal(pillOn(el, 3), true, 'the lit pill says which picture is shown')
    ;(el('dart-next').onclick as any)(ev)                    // dart 1's close-up
    assert.equal(el('dart-crop-img').src, 'blob:0')
    assert.equal(el('dart-crop-cap').text, '', 'no "Dart 1 · T20" either: pill 1 is lit')
    assert.equal(pillOn(el, 0), true)
    assert.equal(pillOn(el, 3), false)
  })
})

test('the viewer gives the caption\'s and the hint\'s room to the picture: is-visit, and only while it shows', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20', 1)))
    offerCrop(crop(0), BYTES)
    assert.equal(el('dart-crops').classList.contains('is-visit'), false, 'a dart as it lands: its caption stays')
    assert.equal(el('dart-crop-cap').text, 'T20')
  })
  withDom(({ el }) => {
    fullVisitWithPhoto(el)
    assert.equal(el('dart-crops').classList.contains('is-visit'), true, 'their visit: the viewer')
    el('dart-view-board').onclick!()
    assert.equal(el('dart-crops').classList.contains('is-visit'), false, 'the drawn board')
    el('dart-view-photo').onclick!()
    assert.equal(el('dart-crops').classList.contains('is-visit'), true)
    syncCropStrip(idle(true))                               // they pulled
    assert.equal(el('dart-crops').classList.contains('is-visit'), false, 'after the pull')
    assert.equal(el('dart-crop-hint').text, "Opponent's last dart · tap to see the board", 'the live hint is back')
  })
  withDom(({ el }) => {
    fullVisitWithPhoto(el)
    syncCropStrip(null)                                     // not in a match any more
    assert.equal(el('dart-crops').classList.contains('is-visit'), false)
  })
})

test('the switch goes to the drawn board and back; a tap on the photo is the board too', () => {
  withDom(({ el }) => {
    fullVisitWithPhoto(el)
    el('dart-view-board').onclick!()
    assert.equal(el('dart-crops').hidden, true, 'the drawn board')
    assert.equal(el('dart-crop-switch').hidden, false, 'the switch stays reachable on the board')
    el('dart-view-photo').onclick!()
    assert.equal(el('dart-crops').hidden, false)
    assert.equal(el('dart-crop-img').src, 'blob:warp')
    el('dart-crops').onclick!()
    assert.equal(el('dart-crops').hidden, true, 'a tap on the photo: the board')
  })
})

// A correction shows in the dart slots (the panel's, not this module's); the viewer keeps its
// picture and its buttons, which never carried the score.
test('a correction leaves the picture and the buttons as they are: the slots carry the score', () => {
  withDom(({ el }) => {
    fullVisitWithPhoto(el)
    ;(el('dart-prev').onclick as any)(ev)                    // dart 3's close-up
    assert.equal(el('dart-crop-img').src, 'blob:2')
    syncCropStrip(opp(D('T20', 1), D('T20', 2), D('S1', 3)))
    assert.equal(el('dart-crop-img').src, 'blob:2', 'the corrected dart\'s picture stays up')
    assert.equal(pillOn(el, 2), true, 'and stays marked')
    assert.deepEqual([0, 1, 2, 3].map(k => pillText(el, k)), ['1', '2', '3', 'All'])
    assert.equal(el('dart-crop-cap').text, '')
  })
})

// The buttons under the picture
// name which dart; its score is in the dart slots right below, once.
test('the buttons under the picture name only which dart: no score on them, the shown one marked', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    const BO = { score: 'MISS', ring: 'miss', sector: null, x: 2, y: 50, bounce: true }
    syncCropStrip(opp({ ...D('D16', 1), ring: 'double', sector: 16 }, BO, { ...D('BULL', 3), ring: 'bull', sector: 25 }),
      { lastAtDouble: true })
    offerCrop(crop(0), BYTES); offerCrop(crop(2), BYTES)
    noteVisitWarp('blob:warp')
    for (const k of [0, 1, 2, 3]) {
      const p = el('pill' + k) as any
      assert.doesNotMatch(pillText(el, k), SCORE, 'button ' + k + ' carries a score')
      assert.doesNotMatch(String(p.attrs['aria-label']), SCORE, 'button ' + k + "'s label carries a score")
    }
    assert.deepEqual([0, 1, 2, 3].map(k => pillText(el, k)), ['1', '2', '3', 'All'])
    assert.equal((el('pill2') as any).attrs['aria-label'], 'Dart 3')
    assert.equal((el('pill3') as any).attrs['aria-label'], 'Their whole board')
    assert.equal(pillOn(el, 2), true, 'the viewer opens on dart 3, and its button is lit')
    assert.equal((el('pill2') as any).attrs['aria-pressed'], 'true')
    ;(el('pill1').onclick as any)(ev)                        // the bounce-out: no picture
    assert.equal(pillOn(el, 1), true)
    assert.equal(pillOn(el, 2), false)
    assert.equal(el('dart-crop-cap').text, 'No picture for this dart')
    assert.equal(pillText(el, 1), '2')
  })
})

test('their photo goes the moment they pull: my board is back before I throw', () => {
  // the photo switches back when the other player has confirmed or pulled,
  // so the board is ready before the next throw.
  withDom(({ el, revoked }) => {
    fullVisitWithPhoto(el)
    syncCropStrip(idle(true))                       // they pulled: my turn, no dart yet
    assert.equal(el('dart-crops').hidden, true, 'my board, ready to throw')
    assert.equal(el('dart-crop-switch').hidden, true, 'no switch on my turn')
    assert.equal(revoked.includes('blob:warp'), false, 'kept for previous-visit review')
    syncCropStrip(null)
    assert.ok(revoked.includes('blob:warp'), 'the photo is let go when the match ends')
  })
})

test('an incomplete visit never shows a board picture', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20', 1)))
    offerCrop(crop(0), BYTES)
    noteVisitWarp('blob:warp')
    assert.equal(el('dart-crop-img').src, 'blob:0')
  })
})

test('the Photo/Board switch never covers their photo: the photo starts below it', () => {
  withDom(({ el }) => {
    fullVisitWithPhoto(el)
    assert.equal(el('dart-crop-switch').hidden, false)
    assert.equal(el('dart-crops').classList.contains('has-switch'), true, 'room made for the switch')
    syncCropStrip(idle(true))                    // they pulled: the photo and the switch go
    assert.equal(el('dart-crop-switch').hidden, true)
    assert.equal(el('dart-crops').classList.contains('has-switch'), false)
  })
})

test('a dart they correct to a bounce-out keeps its button "3"; the slots say BO', () => {
  withDom(({ el }) => {
    fullVisitWithPhoto(el)
    // the third dart was seen (it has its close-up), then its player said it bounced out
    const BO = { score: 'MISS', ring: 'miss', sector: null, x: null, y: null, bounce: true }
    syncCropStrip(opp(D('T20', 1), D('T20', 2), BO))
    assert.equal(el('dart-crops').hidden, false)
    assert.equal(pillText(el, 2), '3')
    assert.equal((el('pill2') as any).attrs['aria-label'], 'Dart 3')
  })
})


// Their visit one picture at a time — dart 1, 2, 3, the whole
// board — with ◀ ▶. It opens on dart 3, then after 1 s switches to All, unless the
// third dart checked out.

test('the viewer opens on dart 3, then after 1 s switches to All', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('S5', 1), D('S16', 2), D('MISS', 3)), { lastAtDouble: true, checkout: false })
    offerCrop(crop(0), BYTES); offerCrop(crop(1), BYTES); offerCrop(crop(2), BYTES)
    noteVisitWarp('blob:warp')
    assert.equal(el('dart-crop-img').src, 'blob:2')
    assert.equal(pillOn(el, 2), true, 'dart 3 is the one shown')
    assert.equal(pillText(el, 2), '3')
    assert.equal(el('dart-prev').hidden, false)
    assert.equal(el('dart-next').hidden, false)
    flushVisitViewerHoldForTest()
    assert.equal(el('dart-crop-img').src, 'blob:warp', 'after 1 s: All')
    assert.equal(pillOn(el, 3), true)
  })
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20', 1), D('T20', 2), D('S5', 3)), { lastAtDouble: false, checkout: false })
    offerCrop(crop(0), BYTES); offerCrop(crop(1), BYTES); offerCrop(crop(2), BYTES)
    noteVisitWarp('blob:warp')
    assert.equal(el('dart-crop-img').src, 'blob:2', 'a scoring visit also opens on dart 3')
    flushVisitViewerHoldForTest()
    assert.equal(el('dart-crop-img').src, 'blob:warp')
  })
})

test('a checkout third dart stays on dart 3: no auto-switch to All', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('S20', 1), D('S4', 2), D('D8', 3)), { lastAtDouble: true, checkout: true })
    offerCrop(crop(0), BYTES); offerCrop(crop(1), BYTES); offerCrop(crop(2), BYTES)
    noteVisitWarp('blob:warp')
    assert.equal(el('dart-crop-img').src, 'blob:2')
    flushVisitViewerHoldForTest()
    assert.equal(el('dart-crop-img').src, 'blob:2', 'checkout keeps dart 3')
    assert.equal(pillOn(el, 2), true)
  })
})

test('a manual tap on a pill or arrow cancels the auto-switch to All', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20', 1), D('T20', 2), D('S5', 3)), { checkout: false })
    offerCrop(crop(0), BYTES); offerCrop(crop(1), BYTES); offerCrop(crop(2), BYTES)
    noteVisitWarp('blob:warp')
    assert.equal(el('dart-crop-img').src, 'blob:2')
    ;(el('pill0').onclick as any)(ev)
    assert.equal(el('dart-crop-img').src, 'blob:0')
    flushVisitViewerHoldForTest()
    assert.equal(el('dart-crop-img').src, 'blob:0', 'the tap pinned dart 1')
  })
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20', 1), D('T20', 2), D('S5', 3)), { checkout: false })
    offerCrop(crop(0), BYTES); offerCrop(crop(1), BYTES); offerCrop(crop(2), BYTES)
    noteVisitWarp('blob:warp')
    ;(el('dart-next').onclick as any)(ev)                 // dart 3 → All, by hand
    assert.equal(el('dart-crop-img').src, 'blob:warp')
    flushVisitViewerHoldForTest()
    assert.equal(el('dart-crop-img').src, 'blob:warp')
  })
})

test('pull, a new visit, and disconnect cancel the pending switch to All', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20', 1), D('T20', 2), D('S5', 3)), { checkout: false })
    offerCrop(crop(0), BYTES); offerCrop(crop(1), BYTES); offerCrop(crop(2), BYTES)
    noteVisitWarp('blob:warp')
    assert.equal(el('dart-crop-img').src, 'blob:2')
    syncCropStrip(idle(true))                            // they pulled
    assert.equal(el('dart-crops').hidden, true)
    flushVisitViewerHoldForTest()
    assert.equal(el('dart-crops').hidden, true, 'the cancelled hold does not paint All')
  })
  withDom(({ el }) => {
    initCropStrip('board-me')
    syncCropStrip(opp(D('T20', 1), D('T20', 2), D('S5', 3)), { checkout: false })
    offerCrop(crop(0), BYTES); offerCrop(crop(1), BYTES); offerCrop(crop(2), BYTES)
    noteVisitWarp('blob:warp')
    syncCropStrip(null)                                  // disconnect
    flushVisitViewerHoldForTest()
    assert.equal(el('dart-crops').hidden, true)
  })
})

test('the arrows step through dart 1, 2, 3 and the whole board, and wrap around', () => {
  withDom(({ el }) => {
    fullVisitWithPhoto(el)                                  // opens on the whole board
    ;(el('dart-next').onclick as any)(ev)
    assert.equal(el('dart-crop-img').src, 'blob:0', 'after the whole board: dart 1')
    assert.equal(pillOn(el, 0), true)
    ;(el('dart-next').onclick as any)(ev)
    assert.equal(el('dart-crop-img').src, 'blob:1')
    ;(el('dart-prev').onclick as any)(ev); (el('dart-prev').onclick as any)(ev)
    assert.equal(el('dart-crop-img').src, 'blob:warp', 'before dart 1: the whole board')
  })
})

test('a bounce-out has no picture: it keeps its place, says so, and their board still shows', () => {
  withDom(({ el }) => {
    initCropStrip('board-me')
    const missedBounce = { score: 'MISS', ring: 'miss', sector: null, x: 2, y: 50, bounce: true }
    syncCropStrip(opp(D('T20', 1), missedBounce, D('S5', 3)), { lastAtDouble: false })
    offerCrop(crop(0), BYTES); offerCrop(crop(2), BYTES)    // a bounce-out sends no close-up
    noteVisitWarp('blob:warp')
    flushVisitViewerHoldForTest()
    assert.equal(el('dart-crop-img').src, 'blob:warp')
    ;(el('dart-next').onclick as any)(ev); (el('dart-next').onclick as any)(ev)
    assert.equal(el('dart-crop-img').src, null)
    assert.equal(el('dart-crop-cap').text, 'No picture for this dart', 'said over the empty frame, no score')
    assert.equal(pillOn(el, 1), true)
    assert.equal(pillText(el, 1), '2')
  })
})

test('after they pull, previous visit photos stay reviewable until a newer visit replaces them', () => {
  withDom(({ el, revoked }) => {
    fullVisitWithPhoto(el)
    syncCropStrip(idle(true))
    assert.equal(el('dart-crops').hidden, true)
    assert.equal(hasPreviousVisit(), true)
    assert.equal(el('dart-crop-review').hidden, false)
    openPreviousVisit()
    assert.equal(isReviewingPrevious(), true)
    assert.equal(el('dart-crops').hidden, false)
    assert.equal(el('dart-crop-img').src, 'blob:2', 'review opens on dart 3, no auto-switch to All')
    assert.equal(el('dart-pills').hidden, false)
    assert.equal(el('dart-crop-review-bar').hidden, false)
    flushVisitViewerHoldForTest()
    assert.equal(el('dart-crop-img').src, 'blob:2', 'review never runs the live 1 s switch')
    ;(el('dart-next').onclick as any)(ev)
    assert.equal(el('dart-crop-img').src, 'blob:warp')
    ;(el('dart-crop-review-close').onclick as any)({ stopPropagation() {} })
    assert.equal(isReviewingPrevious(), false)
    assert.equal(el('dart-crops').hidden, true)
    openPreviousVisit()
    el('dart-crops').onclick!()
    assert.equal(isReviewingPrevious(), false)
    openPreviousVisit()
    syncCropStrip(mine(D('T20')))
    assert.equal(isReviewingPrevious(), false, 'a dart on this board closes the review')
    assert.equal(hasPreviousVisit(), true)
    assert.equal(revoked.includes('blob:0'), false)
  })
})

test('the previous-visit button stays hidden on LAN, during their live visit, and under the bull-off', () => {
  withDom(({ el }) => {
    syncCropStrip(opp(D('T20')))
    assert.equal(el('dart-crop-review').hidden, true, 'LAN: strip never inited')
    resetCropStripForTest()                          // LAN envelope must not replay into the hosted boot
    fullVisitWithPhoto(el)
    assert.equal(el('dart-crop-review').hidden, true, 'live visit viewer is open')
    syncCropStrip(idle(true))
    assert.equal(el('dart-crop-review').hidden, false)
    el('bull-screen').classList.remove('hidden')
    syncCropStrip(idle(true))
    assert.equal(el('dart-crop-review').hidden, true, 'bull-off cover wins')
  })
})

test('a high finish keeps dart 3 for 1 s, then asks for the thrower camera', () => {
  withDom(({ el }) => {
    const cuts: Array<number | null> = []
    initCropStrip('board-me')
    onHighFinishCam((seat) => { cuts.push(seat) })
    syncCropStrip(opp(D('T20', 1), D('T20', 2), D('D20', 3)), {
      checkout: true, visitTotal: 100, opponentAvg: 50, throwerSeat: 1,
    })
    offerCrop(crop(0), BYTES); offerCrop(crop(1), BYTES); offerCrop(crop(2), BYTES)
    noteVisitWarp('blob:warp')
    assert.equal(el('dart-crop-img').src, 'blob:2')
    flushVisitViewerHoldForTest()
    assert.equal(el('dart-crop-img').src, 'blob:2', 'checkout still does not switch to All')
    flushHighFinishHoldForTest()
    assert.deepEqual(cuts, [1])
    onHighFinishCam(null)
  })
})

// Pictures a visit without a camera brings along: the hosted build hands them in.
const PICS = {
  covers: (o: any) => !!o && o.no_camera === true,
  svg: (o: any, pos: number) => `<svg data-pos="${pos}" data-darts="${o.open_visit.darts.length}"/>`,
}
const noCam = (...darts: unknown[]) => ({ ...opp(...darts), no_camera: true })
const svgOf = (el: (id: string) => FakeEl) => String(el('dart-crop-svg').innerHTML)

test('a visit without a camera shows the picture it brings along', () => {
  withDom(({ el }) => {
    initCropStrip('board-me', { visitPictures: PICS })
    syncCropStrip(noCam(D('T20')))
    assert.equal(el('dart-crops').hidden, false)
    assert.equal(svgOf(el), '<svg data-pos="0" data-darts="1"/>')
    assert.equal(el('dart-crop-img').src, null)
    assert.equal(el('dart-crop-svg').hidden, false)
  })
})

test('its three pictures and the whole board work like photos: 1 · 2 · 3 · All, tap to the board, clear on the pull', () => {
  withDom(({ el }) => {
    initCropStrip('board-me', { visitPictures: PICS })
    syncCropStrip(noCam(D('T20', 1), D('T20', 2), D('S5', 3)), { checkout: false })
    assert.equal(el('dart-crops').hidden, false)
    assert.deepEqual([0, 1, 2, 3].map(k => pillText(el, k)), ['1', '2', '3', 'All'])
    assert.equal(pillOn(el, 2), true, 'opens on dart 3')
    assert.match(svgOf(el), /data-pos="2"/)
    flushVisitViewerHoldForTest()
    assert.equal(pillOn(el, 3), true, 'after 1 s: All')
    assert.match(svgOf(el), /data-pos="3"/)
    el('dart-crops').onclick!()
    assert.equal(el('dart-crops').hidden, true, 'a tap shows the board')
    el('dart-view-photo').onclick!()
    assert.equal(el('dart-crops').hidden, false)
    syncCropStrip(idle(true))
    assert.equal(el('dart-crops').hidden, true, 'the pull clears the cover')
  })
})

test('the same drawn picture is written once, however often the page polls', () => {
  withDom(({ el }) => {
    initCropStrip('board-me', { visitPictures: PICS })
    // A browser gives innerHTML back rewritten (`<a/>` becomes `<a></a>`), so comparing with
    // it never matches: count the writes instead.
    let writes = 0, html = ''
    Object.defineProperty(el('dart-crop-svg'), 'innerHTML', {
      get: () => html.replace('/>', '></svg>'), set: (v: string) => { html = v; if (v) writes++ },
    })
    for (let i = 0; i < 5; i++) syncCropStrip(noCam(D('T20')))
    assert.equal(writes, 1)
    syncCropStrip(noCam(D('T20'), D('T19')))
    assert.equal(writes, 2, 'a new dart draws again')
    syncCropStrip(idle(true))
    syncCropStrip(noCam(D('T20')))
    assert.equal(writes, 3, 'and so does the next visit')
  })
})

test('an opponent with a camera and no photo yet shows no cover', () => {
  withDom(({ el }) => {
    initCropStrip('board-me', { visitPictures: PICS })
    syncCropStrip(opp(D('T20')))
    assert.equal(el('dart-crops').hidden, true)
    assert.equal(svgOf(el), '')
  })
})

test('the board\'s own page has no such pictures and shows no cover', () => {
  withDom(({ el }) => {
    syncCropStrip(noCam(D('T20')))
    assert.equal(el('dart-crops').hidden, true, 'strip never started')
    resetCropStripForTest()
    initCropStrip('board-me')
    syncCropStrip(noCam(D('T20')))
    assert.equal(el('dart-crops').hidden, true, 'started without pictures handed in')
    assert.equal(svgOf(el), '')
  })
})

test('a real photo always wins over a drawn picture', () => {
  withDom(({ el }) => {
    initCropStrip('board-me', { visitPictures: PICS })
    syncCropStrip(noCam(D('T20')))
    offerCrop(crop(0), BYTES)
    assert.equal(el('dart-crop-img').src, 'blob:0')
    assert.equal(el('dart-crop-svg').hidden, true)
  })
})
