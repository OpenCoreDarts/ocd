/**
 * Shared top-level view controller (Trainer | Play | Tournaments).
 * Repo runner: node --experimental-strip-types --test (and npm test).
 */
import { test, beforeEach, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { setHostedSession } from '../lib/online/hosted_player.ts'
import { st } from '../lib/state.ts'

type El = {
  id: string
  style: { display: string }
  className: string
  classList: {
    add: (...c: string[]) => void
    remove: (...c: string[]) => void
    contains: (c: string) => boolean
    toggle: (c: string, on?: boolean) => boolean
  }
  onclick: ((ev?: Event) => void) | null
  textContent: string
  _cls: Set<string>
}

function mkEl(id: string, init: { hidden?: boolean; display?: string } = {}): El {
  const cls = new Set<string>()
  if (init.hidden) cls.add('hidden')
  const el: El = {
    id,
    style: { display: init.display ?? '' },
    textContent: '',
    onclick: null,
    _cls: cls,
    get className() { return [...cls].join(' ') },
    set className(v: string) {
      cls.clear()
      for (const p of v.split(/\s+/).filter(Boolean)) cls.add(p)
    },
    classList: {
      add: (...c) => { for (const x of c) cls.add(x) },
      remove: (...c) => { for (const x of c) cls.delete(x) },
      contains: (c) => cls.has(c),
      toggle: (c, on) => {
        const v = on === undefined ? !cls.has(c) : on
        if (v) cls.add(c); else cls.delete(c)
        return v
      },
    },
  }
  return el
}

let els: Map<string, El>
let store: Record<string, string>
let prevDoc: unknown
let prevLS: unknown
let prevMO: unknown
let views: typeof import('./views.ts')
let navChanged = 0

function installDom(): void {
  els = new Map()
  for (const id of [
    'ocd-view-bar', 'view-trainer', 'view-play', 'view-tournaments',
    'start', 'play-root', 'tournaments-root', 'msg-start',
  ]) {
    const hidden = id === 'play-root' || id === 'tournaments-root'
    const el = mkEl(id, { hidden })
    if (id === 'ocd-view-bar') el.classList.add('flex')
    els.set(id, el)
  }
  store = {}
  const g = globalThis as any
  prevDoc = g.document
  prevLS = g.localStorage
  prevMO = g.MutationObserver
  g.document = {
    getElementById: (id: string) => els.get(id) ?? null,
  }
  g.localStorage = {
    getItem: (k: string) => (k in store ? store[k] : null),
    setItem: (k: string, v: string) => { store[k] = String(v) },
    removeItem: (k: string) => { delete store[k] },
  }
  g.MutationObserver = class {
    observe() {}
    disconnect() {}
  }
}

async function loadViews(): Promise<typeof import('./views.ts')> {
  const url = new URL('./views.ts', import.meta.url)
  url.searchParams.set('t', String(Math.random()))
  return import(url.href)
}

beforeEach(async () => {
  installDom()
  setHostedSession(false)
  st.MODE = null
  navChanged = 0
  views = await loadViews()
  views.resetViewsForTest()
})

afterEach(() => {
  const g = globalThis as any
  g.document = prevDoc
  g.localStorage = prevLS
  g.MutationObserver = prevMO
  setHostedSession(false)
  st.MODE = null
})

function bar(): El { return els.get('ocd-view-bar')! }
function visible(id: string): boolean {
  const el = els.get(id)!
  if (id === 'start') return el.style.display !== 'none'
  return !el.classList.contains('hidden')
}

function boot(): void {
  views.initViews({
    setViewNav: () => {},
    viewNavChanged: () => { navChanged++ },
  })
}

test('3-way switch shows one home at a time and persists ocd-view', () => {
  boot()
  assert.equal(views.getView(), 'trainer')
  assert.equal(visible('start'), true)
  assert.equal(visible('play-root'), false)
  assert.equal(visible('tournaments-root'), false)
  const afterBoot = navChanged

  views.setView('play')
  assert.equal(views.getView(), 'play')
  assert.equal(store['ocd-view'], 'play')
  assert.equal(visible('start'), false)
  assert.equal(visible('play-root'), true)
  assert.equal(visible('tournaments-root'), false)
  assert.match(els.get('view-play')!.className, /bg-accent/)
  assert.equal(navChanged, afterBoot + 1)

  views.setView('tournaments')
  assert.equal(store['ocd-view'], 'tournaments')
  assert.equal(visible('start'), false)
  assert.equal(visible('play-root'), false)
  assert.equal(visible('tournaments-root'), true)
  assert.match(els.get('view-tournaments')!.className, /bg-tournament/)
  assert.equal(navChanged, afterBoot + 2)

  views.setView('trainer')
  assert.equal(visible('start'), true)
  assert.equal(visible('play-root'), false)
  assert.equal(visible('tournaments-root'), false)
  assert.equal(navChanged, afterBoot + 3)
})

test('hosted session hides the view bar entirely', () => {
  setHostedSession(true)
  boot()
  assert.equal(bar().classList.contains('hidden'), true)
  assert.equal(bar().classList.contains('flex'), false)
  views.setView('play')
  assert.equal(bar().classList.contains('hidden'), true)
})

test('Escape / back from play root returns to trainer (depth 1)', () => {
  boot()
  views.setView('play')
  const nav = views.viewNavForTest()
  assert.equal(nav.depth(), 1)
  assert.equal(nav.back(), true)
  assert.equal(views.getView(), 'trainer')
  assert.equal(visible('start'), true)
  assert.equal(visible('play-root'), false)
})

test('tournaments stay navigable via registered ViewNav hook', () => {
  boot()
  let depth = 1
  const steps: string[] = []
  views.registerView('tournaments', {
    depth: () => (visible('tournaments-root') ? depth : 0),
    back: () => {
      if (!visible('tournaments-root')) return false
      if (depth > 1) { depth -= 1; steps.push('step-out'); return true }
      views.setView('trainer')
      steps.push('to-trainer')
      return true
    },
    onEnter: () => { depth = 2; steps.push('enter') },
  })
  views.setView('tournaments')
  assert.deepEqual(steps, ['enter'])
  const nav = views.viewNavForTest()
  assert.equal(nav.depth(), 2)
  assert.equal(nav.back(), true)
  assert.deepEqual(steps, ['enter', 'step-out'])
  assert.equal(views.getView(), 'tournaments')
  assert.equal(nav.back(), true)
  assert.equal(views.getView(), 'trainer')
})

test('showHome restores Play when launchedFromView is play', () => {
  boot()
  views.setLaunchedFromView('play')
  els.get('start')!.style.display = 'none'
  els.get('play-root')!.classList.add('hidden')
  els.get('tournaments-root')!.classList.add('hidden')

  views.showHome('welcome back')
  assert.equal(views.getView(), 'play')
  assert.equal(visible('play-root'), true)
  assert.equal(visible('start'), false)

  views.setLaunchedFromView('trainer')
  views.showHome('board note')
  assert.equal(visible('start'), true)
  assert.equal(els.get('msg-start')!.textContent, 'board note')
})

test('trainer start picker blocks game poll; play/tournaments do not', () => {
  boot()
  assert.equal(views.shouldSkipGamePoll(), true)
  views.setView('play')
  assert.equal(views.shouldSkipGamePoll(), false)
  views.setView('tournaments')
  assert.equal(views.shouldSkipGamePoll(), false)
  views.setView('trainer')
  assert.equal(views.shouldSkipGamePoll(), true)
})

test('hideHomes clears Play and Tournaments roots', () => {
  boot()
  views.setView('play')
  assert.equal(visible('play-root'), true)
  views.hideHomes()
  assert.equal(visible('play-root'), false)
  assert.equal(visible('tournaments-root'), false)
})

test('guest lock gates leaving Play until PIN unlock succeeds', async () => {
  const gl = await import('../lib/guest_lock.ts')
  gl.resetGuestLockForTest()
  assert.equal(gl.armLock('4242'), true)
  let pendingOk: (() => void) | null = null
  gl.setUnlockPresenterForTest((_reason, onOk) => { pendingOk = onOk })

  boot()
  views.setView('play')
  assert.equal(visible('play-root'), true)

  views.setView('trainer')
  assert.equal(views.getView(), 'play', 'still on Play while PIN pending')
  assert.equal(visible('play-root'), true)
  assert.equal(visible('start'), false)

  assert.ok(pendingOk)
  pendingOk!()
  assert.equal(views.getView(), 'trainer')
  assert.equal(visible('start'), true)
  assert.equal(visible('play-root'), false)

  gl.resetGuestLockForTest()
})

test('guest lock Escape / back from Play root also waits for PIN', async () => {
  const gl = await import('../lib/guest_lock.ts')
  gl.resetGuestLockForTest()
  assert.equal(gl.armLock('1357'), true)
  let pendingOk: (() => void) | null = null
  gl.setUnlockPresenterForTest((_reason, onOk) => { pendingOk = onOk })

  boot()
  views.setView('play')
  const nav = views.viewNavForTest()
  assert.equal(nav.back(), true)
  assert.equal(views.getView(), 'play')
  pendingOk!()
  assert.equal(views.getView(), 'trainer')

  gl.resetGuestLockForTest()
})

test('boot restore skips setView when a live game is already attached', async () => {
  store['ocd-view'] = 'play'
  boot()
  st.MODE = 'x01'
  els.get('start')!.style.display = 'none'
  views.hideHomes()
  await new Promise((r) => setTimeout(r, 5))
  assert.equal(visible('play-root'), false)
  assert.equal(visible('start'), false)
})

test('the bottom bar shows on the three home views only: not over a pane, a tournament step, a game or hosted', () => {
  for (const id of ['home-bar', 't-screen-list', 'settings-pane', 'setup-pane']) {
    els.set(id, mkEl(id, { hidden: id !== 't-screen-list' }))
  }
  boot()
  const homeBar = () => !els.get('home-bar')!.classList.contains('hidden')
  assert.equal(homeBar(), true, 'Trainer home')
  views.setView('play')
  assert.equal(homeBar(), true, 'Play home')
  views.setView('tournaments')
  assert.equal(homeBar(), true, 'Tournaments list')
  els.get('t-screen-list')!.classList.add('hidden')   // New / a cup
  views.updateHomeBar()
  assert.equal(homeBar(), false, "a tournament's own step")
  views.setView('trainer')
  els.get('settings-pane')!.classList.remove('hidden')
  views.updateHomeBar()
  assert.equal(homeBar(), false, 'Settings over the home')
  els.get('settings-pane')!.classList.add('hidden')
  els.get('setup-pane')!.classList.remove('hidden')
  views.updateHomeBar()
  assert.equal(homeBar(), false, 'setup')
  els.get('setup-pane')!.classList.add('hidden')
  els.get('start')!.style.display = 'none'           // a game took the screen
  views.updateHomeBar()
  assert.equal(homeBar(), false, 'in a game')
  els.get('start')!.style.display = ''
  views.updateHomeBar()
  assert.equal(homeBar(), true)
  setHostedSession(true)
  views.updateHomeBar()
  assert.equal(homeBar(), false, 'the hosted page has no home')
})
