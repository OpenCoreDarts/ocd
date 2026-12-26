import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderHome } from './home.ts'
import type { HomeView } from '../lib/home_model.ts'

/** A tiny DOM: enough elements, classes, children and click handlers for renderHome. */
function fakeDom() {
  const els = new Map<string, any>()
  const mk = (tag: string): any => {
    const cls = new Set<string>()
    const node: any = {
      tagName: tag.toUpperCase(), children: [] as any[], textContent: '', innerHTML: '', onclick: null,
      attrs: {} as Record<string, string>, dataset: {} as Record<string, string>,
      classList: { add: (...c: string[]) => c.forEach(x => cls.add(x)), remove: (...c: string[]) => c.forEach(x => cls.delete(x)),
        toggle: (c: string, on?: boolean) => { const v = on === undefined ? !cls.has(c) : on; if (v) cls.add(c); else cls.delete(c); return v },
        contains: (c: string) => cls.has(c) },
      set className(v: string) { cls.clear(); v.split(/\s+/).filter(Boolean).forEach(x => cls.add(x)) },
      get className() { return [...cls].join(' ') },
      appendChild(ch: any) { node.children.push(ch); return ch },
      replaceChildren(...ch: any[]) { node.children = ch },
      setAttribute(k: string, v: string) { node.attrs[k] = v },
    }
    return node
  }
  for (const id of ['home-who-line', 'resume-card', 'home-again', 'home-again-title', 'home-again-sub', 'home-again-past',
    'home-again-go', 'home-firstrun', 'home-firstrun-sub', 'firstrun-calib', 'show-guide', 'home-recents', 'modes', 'calib-start']) {
    const n = mk('div'); if (['resume-card', 'home-again', 'home-firstrun'].includes(id)) n.classList.add('hidden'); els.set(id, n)
  }
  ;(globalThis as any).document = { getElementById: (id: string) => els.get(id) || null, createElement: mk }
  return els
}

const base: HomeView = {
  who: { name: 'carla', line: '501 average 54.2 · last 10 games' },
  quick: { kind: 'first-run' }, recents: [],
  groups: [{ name: 'Scoring drills', modes: ['count_up', 'hs3', 'treble20'], column: false },
           { name: 'Around the board', modes: ['around_the_clock', 'around_the_world'], column: true },
           { name: 'Specialty', modes: ['bermuda'], column: true }],
  calibrate: 'ok', practice: null,
}
const noop = { play() {}, again() {}, help() {} }
const all = (n: any): any[] => [n, ...n.children.flatMap(all)]

test('first run shows the steps and hides Resume and Play again', () => {
  const els = fakeDom()
  renderHome(base, noop)
  assert.equal(els.get('home-firstrun').classList.contains('hidden'), false)
  assert.equal(els.get('resume-card').classList.contains('hidden'), true)
  assert.equal(els.get('home-again').classList.contains('hidden'), true)
  assert.equal(els.get('home-who-line').textContent, '501 average 54.2 · last 10 games')
})

test('a board without a calibration is asked to calibrate first, then to read the guide', () => {
  const els = fakeDom()
  renderHome({ ...base, calibrate: 'needed' }, noop)
  assert.equal(els.get('firstrun-calib').classList.contains('hidden'), false)
  assert.equal(els.get('show-guide').classList.contains('home-step-2'), true)
  assert.match(els.get('home-firstrun-sub').textContent, /Two steps/)
  renderHome(base, noop)
  assert.equal(els.get('firstrun-calib').classList.contains('hidden'), true)
  assert.equal(els.get('show-guide').classList.contains('home-step-2'), false)
  assert.doesNotMatch(els.get('home-firstrun-sub').textContent, /Two steps/)
})

test('every game tile has a D-handle rules key, small groups share one row', () => {
  const els = fakeDom()
  const helped: string[] = []
  renderHome(base, { ...noop, help: (m: string) => helped.push(m) })
  const nodes = all(els.get('modes'))
  const tiles = nodes.filter(n => n.classList.contains('home-tile'))
  assert.equal(tiles.length, 6)
  const handles = nodes.filter(n => n.classList.contains('home-help'))
  assert.equal(handles.length, 6)
  handles[0].onclick({ stopPropagation() {} })
  assert.deepEqual(helped, ['count_up'])
  const rows = nodes.filter(n => n.classList.contains('home-colrow'))
  assert.equal(rows.length, 1, 'the two column groups sit in one shared row')
})

test('Play again is a plain tile with a green key, never a filled card', () => {
  const els = fakeDom()
  let replayed: any = null
  renderHome({ ...base, quick: { kind: 'again', mode: 'x01', title: '301 · double-out', sub: 'today · solo', past: 'last time 21 · best 18',
    last: { mode: 'x01', players: ['carla'], cfg: { start: 301 } } } }, { ...noop, again: (g: any) => { replayed = g } })
  const tile = els.get('home-again')
  assert.equal(tile.classList.contains('hidden'), false)
  assert.equal(tile.classList.contains('home-go'), false, 'not a filled card')
  assert.equal(els.get('home-again-title').textContent, '301 · double-out')
  els.get('home-again-go').onclick()
  assert.equal(replayed.mode, 'x01')
})

test('resume shows only the in-progress card; calibrate lights up when needed', () => {
  const els = fakeDom()
  renderHome({ ...base, quick: { kind: 'resume', label: '501 · carla', left: 187 }, calibrate: 'needed' }, noop)
  assert.equal(els.get('resume-card').classList.contains('hidden'), false)
  assert.equal(els.get('home-again').classList.contains('hidden'), true)
  assert.equal(els.get('home-firstrun').classList.contains('hidden'), true)
  assert.equal(els.get('calib-start').classList.contains('needed'), true)
})

test('recent cards carry three lines', () => {
  const els = fakeDom()
  renderHome({ ...base, recents: [{ mode: 'bobs_27', title: "Bob's 27", when: 'yesterday · solo', last: '412', extra: 'best 655', config: {} }] }, noop)
  const cards = els.get('home-recents').children
  assert.equal(cards.length, 1)
  const text = all(cards[0]).map((n: any) => n.textContent).join('|')
  assert.match(text, /Bob's 27/); assert.match(text, /yesterday · solo/); assert.match(text, /412/); assert.match(text, /best 655/)
})

test('Play again with nothing exact to replay opens that game\'s setup', () => {
  const els = fakeDom()
  const opened: string[] = []
  renderHome({ ...base, quick: { kind: 'again', mode: 'cricket', title: 'Cricket', sub: 'today · vs Ned', past: 'last time won', last: null } },
    { ...noop, play: (m: string) => opened.push(m) })
  els.get('home-again-go').onclick()
  assert.deepEqual(opened, ['cricket'])
})

test('a recent card opens setup as that game was played', () => {
  const els = fakeDom()
  const opened: unknown[] = []
  renderHome({ ...base, recents: [
    { mode: 'around_the_clock', title: 'Around the Clock · doubles', when: 'Thursday · solo', last: '348', extra: 'best 267', config: { variant: 'doubles' } },
    { mode: 'around_the_clock', title: 'Around the Clock · any', when: 'Thursday · solo', last: '66', extra: 'best 44', config: { variant: 'any' } },
  ] }, { ...noop, play: (m: string, cfg?: Record<string, unknown>) => opened.push([m, cfg]) })
  const cards = els.get('home-recents').children
  cards[0].onclick(); cards[1].onclick()
  assert.deepEqual(opened, [['around_the_clock', { variant: 'doubles' }], ['around_the_clock', { variant: 'any' }]])
})


const practice = {
  counts: 'Scoring 19 · Doubles 9 · Around 16 · Match 31',
  line: 'Lowest double (last 30 games): D2 · 0 of 47',
  drill: { mode: 'checkout_routes', label: 'Practise D2', config: { routes: 'D2,D2,D2', rounds: 10 } },
  plan: null,
}

test('the practice tile takes the second recent\'s place, with an outlined key that opens setup', () => {
  const els = fakeDom()
  let opened: any = null
  renderHome({ ...base, practice }, { ...noop, practise: (m: string, c: any) => { opened = [m, c] } })
  const tile = els.get('home-recents').children.at(-1)
  assert.equal(tile.id, 'home-practice')
  assert.ok(tile.classList.contains('home-qtile') && !tile.classList.contains('home-go'))
  const texts = all(tile).map((n: any) => n.textContent)
  assert.ok(texts.includes('Last 7 days') && texts.includes(practice.counts) && texts.includes(practice.line))
  const key = all(tile).find((n: any) => n.id === 'home-practice-go')
  assert.ok(key.classList.contains('home-key-outline') && !key.classList.contains('home-key'))
  key.onclick()
  assert.deepEqual(opened, ['checkout_routes', { routes: 'D2,D2,D2', rounds: 10 }])
})

test('where no game may start from here the practice tile has no key', () => {
  const els = fakeDom()
  renderHome({ ...base, practice }, noop)
  const tile = els.get('home-recents').children.at(-1)
  assert.equal(all(tile).find((n: any) => n.id === 'home-practice-go'), undefined)
})

// ── the 3-block session on the practice tile ─────────────────────────────────────────
const NEXT = { key: 'focus', title: 'Focus', mode: 'bobs_27', label: "Bob's 27", config: {} }

test('the practice tile offers a 3-block session with its three games, outlined, never filled', () => {
  const els = fakeDom()
  let started = 0
  renderHome({ ...base, practice }, { ...noop, practise: () => {},
    session: { view: { kind: 'start', preview: "Group Builder → Bob's 27 → 501" },
      start: () => { started++ }, resume: () => {}, end: () => {} } })
  const tile = els.get('home-recents').children.at(-1)
  assert.ok(!tile.classList.contains('home-go'))
  const texts = all(tile).map((n: any) => n.textContent)
  assert.ok(texts.includes("Group Builder → Bob's 27 → 501"))
  const key = all(tile).find((n: any) => n.id === 'home-session-go')
  assert.equal(key.textContent, '3-block session')
  assert.ok(key.classList.contains('home-key-outline'))
  key.onclick()
  assert.equal(started, 1)
})

test('a running session says where it is, continues and ends from the tile', () => {
  const els = fakeDom()
  const calls: string[] = []
  renderHome({ ...base, practice }, { ...noop, practise: () => {},
    session: { view: { kind: 'continue', line: "Session 2/3 · Next: Bob's 27", next: NEXT },
      start: () => calls.push('start'), resume: () => calls.push('resume'), end: () => calls.push('end') } })
  const tile = els.get('home-recents').children.at(-1)
  assert.ok(all(tile).map((n: any) => n.textContent).includes("Session 2/3 · Next: Bob's 27"))
  all(tile).find((n: any) => n.id === 'home-session-go').onclick()
  all(tile).find((n: any) => n.id === 'home-session-end').onclick()
  assert.deepEqual(calls, ['resume', 'end'])
})

test('where no game may start from here there is no session key', () => {
  const els = fakeDom()
  renderHome({ ...base, practice }, noop)
  const tile = els.get('home-recents').children.at(-1)
  assert.equal(all(tile).find((n: any) => n.id === 'home-session-go'), undefined)
})
