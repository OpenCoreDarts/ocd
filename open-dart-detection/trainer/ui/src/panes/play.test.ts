/**
 * Play home — lineup, launch opts, return path helpers.
 * Repo runner: node --experimental-strip-types --test (and npm test).
 */
import { test, beforeEach, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { MODE_DESC } from '../lib/labels.ts'
import {
  PLAY_CAP,
  PLAY_START_OPTS,
  parseLineup,
  serializeLineup,
  toggleLineup,
  rotateLineup,
  shuffleLineup,
  clearLineup,
  shouldWriteDtLastGame,
  withPlayOrigin,
  withOrigin,
  saveIdNudgeNames,
  seatNotSaved,
  playOptsRemembered,
  playOptsStored,
  playOptsKey,
  playSeatsKey,
  PRIMARY_SHELF,
  SECONDARY_SHELF,
  PARTY_SHELF,
  shelfTileUnavailable,
  shelfWhyText,
} from '../lib/play_lineup.ts'
import { setHostedSession } from '../lib/online/hosted_player.ts'
import {
  setupFor, allOpts, initialValues, shown, seatAnswers, seatChoices, seatOpts, settle,
} from '../lib/setup_schema.ts'
import type { Ctx, SeatValues, Values } from '../lib/setup_schema.ts'
import { st } from '../lib/state.ts'
import {
  teamsFromLineup, withTeamsConfig, modesSupportTeams,
} from '../lib/play_teams.ts'

test('lineup parse/serialize persists ordered names with no line-up cap', () => {
  assert.deepEqual(parseLineup(null), [])
  assert.deepEqual(parseLineup('not-json'), [])
  const names = ['Ann', 'Bob', 'Cara', 'Dave', 'Eve', 'Fay']
  const raw = serializeLineup(names)
  assert.deepEqual(parseLineup(raw), names)
  assert.equal(PLAY_CAP, 4)
  // de-dupe by case
  assert.deepEqual(parseLineup(JSON.stringify(['Ann', 'ann', 'Bob'])), ['Ann', 'Bob'])
})

test('toggle checks and unchecks any number of players; the shelf enforces each mode cap', () => {
  let r = toggleLineup([], 'Ann')
  assert.deepEqual(r.lineup, ['Ann'])
  assert.equal(r.toast, null)
  for (const n of ['Bob', 'Cara', 'Dave', 'Eve']) r = toggleLineup(r.lineup, n)
  assert.deepEqual(r.lineup, ['Ann', 'Bob', 'Cara', 'Dave', 'Eve'])
  assert.equal(r.toast, null)
  r = toggleLineup(r.lineup, 'Bob')
  assert.deepEqual(r.lineup, ['Ann', 'Cara', 'Dave', 'Eve'])
  assert.equal(r.toast, null)
})

test('rotate and shuffle preserve membership; clear empties', () => {
  const a = ['Ann', 'Bob', 'Cara']
  assert.deepEqual(rotateLineup(a), ['Bob', 'Cara', 'Ann'])
  assert.deepEqual(rotateLineup(['solo']), ['solo'])
  // deterministic rng: always pick j=0 → reverses via swaps
  const shuffled = shuffleLineup(a, () => 0)
  assert.deepEqual([...shuffled].sort(), [...a].sort())
  assert.equal(shuffled.length, 3)
  assert.deepEqual(clearLineup(), [])
})

test('Play launch opts leave Trainer dt_name / dt_last_game alone', () => {
  assert.equal(PLAY_START_OPTS.keepDefault, true)
  assert.equal(PLAY_START_OPTS.keepLastGame, true)
  assert.equal(shouldWriteDtLastGame(PLAY_START_OPTS), false)
  assert.equal(shouldWriteDtLastGame({}), true)
  assert.equal(shouldWriteDtLastGame({ keepLastGame: false }), true)
})

test('every Play launch marks its game origin: play, and keeps the rest of the config', () => {
  const cfg = { start: 501, players: ['Ann', 'Bob'] }
  assert.deepEqual(withPlayOrigin(cfg), { start: 501, players: ['Ann', 'Bob'], origin: 'play' })
  assert.deepEqual(cfg, { start: 501, players: ['Ann', 'Bob'] })
  // launchPlay is the one door to startGame here (shelf, options sheet, rematch), and it marks the
  // config before the start.
  const src = readFileSync(new URL('./play.ts', import.meta.url), 'utf8')
  assert.equal(src.match(/startGame\(/g)?.length, 1)
  const body = src.slice(src.indexOf('async function launchPlay('))
  const mark = body.indexOf('launchCfg = withPlayOrigin(launchCfg)')
  assert.ok(mark > 0 && mark < body.indexOf('startGame('))
})

test('every other start is marked origin: trainer; a Play mark is kept', () => {
  assert.deepEqual(withOrigin({ players: ['A', 'B', 'C'] }), { players: ['A', 'B', 'C'], origin: 'trainer' })
  assert.deepEqual(withOrigin(null), { origin: 'trainer' })
  assert.deepEqual(withOrigin({ origin: 'play', start: 501 }), { origin: 'play', start: 501 })
  const src = readFileSync(new URL('./setup.ts', import.meta.url), 'utf8')
  const body = src.slice(src.indexOf('export async function startGame('))
  const mark = body.indexOf('cfg=withOrigin(cfg)')
  assert.ok(mark > 0 && mark < body.indexOf("'/game/new'"))
})

// Play's options sheet draws setup_schema (panes/play.ts): these pin what it is handed. A Play
// context names the first player with Stats off / without an ID, as optsCtx() does.
const x01 = setupFor('x01')
const playCtx = (n: number, over: Values = {}, extra: Partial<Ctx> = {}): Ctx => ({
  n, values: initialValues(x01, () => null, over), signedIn: true, ...extra,
})
const rankedOpt = allOpts(x01).find((o) => o.id === 'ranked')!

test('ranked gate: 2 claimed Stats-ON no handicap only', () => {
  const on = { ranked: true }
  const ranked = (c: Ctx) => (x01.build('x01', ['a', 'b', 'c', 'd'].slice(0, c.n), c) as any).cfg.ranked === true
  assert.equal(ranked(playCtx(2, on)), true)
  assert.equal(ranked(playCtx(1, on)), false)
  assert.equal(ranked(playCtx(3, on)), false)
  assert.equal(ranked(playCtx(2, on, { signedIn: false, missingId: 'Bob' })), false)
  assert.equal(ranked(playCtx(2, on, { statsOff: 'Bob' })), false)
  assert.equal(ranked(playCtx(2, on, { offGlobal: 'Bob' })), false)
  assert.equal(ranked(playCtx(2, { ...on, handicap: true })), false)
  assert.equal(ranked(playCtx(4, on, { teams: true })), false)
  assert.equal(ranked(playCtx(2)), false, 'Play opens with Ranked off: it asks, it does not assume')
})

test('Ranked with Stats off is shown locked with a one-line why', () => {
  const lock = (c: Ctx) => ({ shown: shown(allOpts(x01), c).includes(rankedOpt), enabled: rankedOpt.enabled!(c), why: rankedOpt.note!(c) })
  assert.deepEqual(lock(playCtx(2)), { shown: true, enabled: true, why: '' })
  assert.deepEqual(lock(playCtx(2, {}, { statsOff: 'Bob' })),
    { shown: true, enabled: false, why: 'Ranked needs Stats on for both players: Bob has Stats off.' })
  assert.deepEqual(lock(playCtx(2, {}, { signedIn: false, missingId: 'Ann' })),
    { shown: true, enabled: false, why: 'Ranked needs a Player ID for both players: Ann has none.' })
  assert.deepEqual(lock(playCtx(2, {}, { offGlobal: 'Ann' })),
    { shown: true, enabled: false, why: 'Ranked results are on a list everyone can see: Ann stays off Global.' })
  assert.deepEqual(lock(playCtx(2, { handicap: true })),
    { shown: true, enabled: false, why: 'Ranked is played without handicap.' })
  // ranked is two players only: any other count does not offer it at all
  assert.equal(lock(playCtx(3)).shown, false)
  // the sheet paints a locked control with its note as the why line, not nothing
  const src = readFileSync(new URL('./play.ts', import.meta.url), 'utf8')
  assert.match(src, /n\.dataset\.lockWhy = o\.id/)
})

test('Killer pick by hand: one number per player, never twice, a taken number is not offered', () => {
  const k = setupFor('killer')
  const ctx = (n: number, number: unknown[]): Ctx =>
    ({ n, values: initialValues(k, () => null, { assign: 'pick' }), seats: { number } as SeatValues })
  const nums = (n: number, number: unknown[]) => seatAnswers(k, ctx(n, number)).number
  assert.deepEqual(nums(3, []), [20, 19, 18])
  assert.deepEqual(nums(3, [7, 7, 99]), [7, 20, 19])        // a clash and a bad value refill
  assert.deepEqual(nums(3, [5, 6, 7, 8]), [5, 6, 7])        // fewer seats: keep the first
  assert.deepEqual(nums(3, [5]), [5, 20, 19])               // more seats: fill
  const free = seatChoices(k.seat[0], [20, 19, 18], 0).map((c) => c.v)
  assert.ok(free.includes(20) && !free.includes(19) && !free.includes(18))
  assert.equal(free.length, 18)
  // Start sends the picked numbers
  assert.deepEqual(k.build('killer', ['a', 'b', 'c'], ctx(3, [5, 6, 7])),
    { mode: 'killer', cfg: { players: ['a', 'b', 'c'], lives: 3, assign: 'pick', numbers: [5, 6, 7] } })
})

test('Save ID nudge skips Stats-OFF and claimed; not-saved pill from tracked/stats_off', () => {
  assert.deepEqual(
    saveIdNudgeNames(['Ann', 'Bob', 'Cara'], [false, true, false], { ann: false, bob: false, cara: true }),
    ['Ann'],
  )
  assert.equal(seatNotSaved(0, false, null), true)
  assert.equal(seatNotSaved(1, true, [false, true]), true)
  assert.equal(seatNotSaved(0, true, [false, true]), false)
})

test('shelf lists match v1 spec (7 primary + secondary expander)', () => {
  assert.equal(PRIMARY_SHELF.length, 7)
  assert.deepEqual(PRIMARY_SHELF.map(t => t.mode), [
    'x01', 'cricket', 'around_the_clock', 'shanghai', 'count_up', 'bermuda', 'hs3',
  ])
  assert.ok(PRIMARY_SHELF.filter(t => t.instant).every(t =>
    ['shanghai', 'count_up', 'bermuda', 'hs3'].includes(t.mode)))
  assert.ok(SECONDARY_SHELF.some(t => t.mode === 'bobs_27'))
  assert.ok(SECONDARY_SHELF.some(t => t.mode === 'group_builder'))
})

test('Party shelf lists Party 501, Party Tournament, Gotcha, Killer, Tic-Tac-Toe, Golf, Closest to the Pin, Beat the Score, Scram', () => {
  assert.deepEqual(PARTY_SHELF.map(t => t.mode),
    ['party501', 'party_tournament', 'gotcha', 'killer', 'tictactoe', 'golf', 'pin_sniper', 'beat_score', 'scram'])
  assert.equal(PARTY_SHELF.find(t => t.mode === 'party501')?.minPlayers, 2)
  assert.equal(PARTY_SHELF.find(t => t.mode === 'party501')?.maxPlayers, Infinity)
  assert.equal(PARTY_SHELF.find(t => t.mode === 'beat_score')?.minPlayers, 2)
  assert.equal(PARTY_SHELF.find(t => t.mode === 'scram')?.minPlayers, 2)
  assert.equal(PARTY_SHELF.find(t => t.mode === 'killer')?.minPlayers, 3)
  assert.equal(PARTY_SHELF.find(t => t.mode === 'golf')?.minPlayers, 1)
  assert.equal(PARTY_SHELF.find(t => t.mode === 'pin_sniper')?.minPlayers, 2)
})

test('Party Tournament takes 4 to 16 players and opens Tournaments, not a game', () => {
  const t = PARTY_SHELF.find((x) => x.mode === 'party_tournament')!
  assert.equal(t.opens, 'tournament')
  assert.deepEqual(PARTY_SHELF.filter((x) => x.opens).map((x) => x.mode), ['party_tournament'])
  assert.equal(shelfTileUnavailable(t, 3, false), 'Party Tournament needs 4–16 players')
  assert.equal(shelfTileUnavailable(t, 4, false), null)
  assert.equal(shelfTileUnavailable(t, 16, false), null)
  assert.match(shelfTileUnavailable(t, 17, false)!, /needs 4–16 players — uncheck some/)
  for (const n of [4, 6, 8, 10]) assert.equal(shelfTileUnavailable(t, n, true), null, 'pairs have a tournament of their own')
})

test('Handicap On hides the legs opts that single-leg build ignores; who throws first stays', () => {
  const ids = (c: Ctx) => shown(allOpts(x01), c).map((o) => o.id)
  const off = ids(playCtx(3, { match_legs: 3 }))
  assert.ok(off.includes('match_legs') && off.includes('match_starter'))
  const on = ids(playCtx(3, { match_legs: 3, handicap: true }))
  assert.ok(!on.includes('match_legs') && !on.includes('legs') && !on.includes('starter'))
  // a handicap game is one game, and one game honours who throws first 
  assert.ok(on.includes('match_starter'))
  // catch_up is still honoured by the handicap build — it stays; the shared start and finish go
  assert.ok(on.includes('catch_up') && !on.includes('start') && !on.includes('finish'))
  assert.deepEqual(seatOpts(x01, playCtx(3, { handicap: true })).map((o) => o.id), ['start', 'finish'])
})

test('global Finish applies uniform double_out to every seat', () => {
  const b = (n: number, over = {}) => x01.build('x01', ['a', 'b', 'c'].slice(0, n), playCtx(n, over))
  assert.deepEqual(b(3), { mode: 'x01', cfg: { players: ['a', 'b', 'c'], start: 501, catch_up: false } })
  assert.deepEqual(b(2, { finish: 'straight' }),
    { mode: 'x01', cfg: { players: ['a', 'b'], start: 501, double_out: [false, false], catch_up: false } })
})

test('leaving Handicap coerces mixed per-seat finishes to one global value', () => {
  // the per-player outs only count while Handicap is on; off, the one Finish is what Start sends
  const seats: SeatValues = { finish: ['double', 'straight'], start: [501, 301] }
  const on = x01.build('x01', ['a', 'b'], playCtx(2, { handicap: true }, { seats }))
  assert.deepEqual(on, { mode: 'x01', cfg: { players: ['a', 'b'], start: [501, 301], double_out: [true, false], catch_up: false } })
  const off = x01.build('x01', ['a', 'b'], playCtx(2, { handicap: false }, { seats }))
  assert.deepEqual(off, { mode: 'x01', cfg: { players: ['a', 'b'], start: 501, catch_up: false } })
})

test('Play keeps its own option memory, apart from the Trainer\'s', () => {
  assert.equal(playOptsKey('x01'), 'dt_play_opts_x01')
  assert.equal(playSeatsKey('killer'), 'dt_play_seats_killer')
  // the Trainer remembers under the schema's `persist` keys: none of them is a Play key
  for (const mode of ['x01', 'killer', 'checkout_routes', 'cricket']) {
    for (const o of allOpts(setupFor(mode))) if (o.persist) assert.ok(!o.persist.startsWith('dt_play_'), o.persist)
  }
  const src = readFileSync(new URL('./play.ts', import.meta.url), 'utf8')
  assert.doesNotMatch(src, /optsMode === '/, 'the options sheet names no mode')
  assert.doesNotMatch(src, /\bpersist\b/, 'Play never writes the Trainer\'s remembered answers')
})

test('Play\'s X01 opens on 501 with Ranked off, also over what was stored before it did', () => {
  const opens = (stored: Values | null) => initialValues(x01, () => null, playOptsRemembered('x01', stored))
  assert.deepEqual([opens(null).start, opens(null).ranked], [501, false])
  const before = opens({ start: 301, ranked: false, match_legs: 3 })
  assert.deepEqual([before.start, before.match_legs], [501, 1], 'answers nobody chose are ignored once')
  // what is chosen from now on is remembered
  const kept = JSON.parse(JSON.stringify(playOptsStored('x01', { ...opens(null), start: 301, ranked: true })))
  assert.deepEqual([opens(kept).start, opens(kept).ranked], [301, true])
  // the other games' answers were always the player's: they stay
  assert.deepEqual(playOptsRemembered('killer', { lives: 5 }), { lives: 5 })
  assert.deepEqual(playOptsStored('killer', { lives: 5 }), { lives: 5 })
  assert.deepEqual(playOptsRemembered('killer', null), {})
})

test('2v2 settles Cut-throat to Score and offers no handicap', () => {
  const cr = setupFor('cricket')
  const c: Ctx = { n: 4, values: initialValues(cr, () => null, { variant: 'cutthroat' }), teams: true }
  assert.equal(settle(cr, c).variant, 'score')
  assert.equal(settle(cr, { ...c, teams: false }).variant, 'cutthroat')
  assert.ok(!shown(allOpts(x01), playCtx(4, { handicap: true }, { teams: true })).some((o) => o.id === 'handicap'))
  assert.deepEqual(seatOpts(x01, playCtx(4, { handicap: true }, { teams: true })), [])
})

// --- showHome / hosted (views integration) --------------------------------------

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

function mkEl(id: string, init: { hidden?: boolean } = {}): El {
  const cls = new Set<string>()
  if (init.hidden) cls.add('hidden')
  const el: El = {
    id,
    style: { display: '' },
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
let views: typeof import('../app/views.ts')

function visible(id: string): boolean {
  return !els.get(id)!.classList.contains('hidden')
}

beforeEach(async () => {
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
  g.document = { getElementById: (id: string) => els.get(id) ?? null }
  g.localStorage = {
    getItem: (k: string) => (k in store ? store[k] : null),
    setItem: (k: string, v: string) => { store[k] = String(v) },
    removeItem: (k: string) => { delete store[k] },
  }
  g.MutationObserver = class { observe() {} disconnect() {} }
  setHostedSession(false)
  st.MODE = null
  const url = new URL('../app/views.ts', import.meta.url)
  url.searchParams.set('t', String(Math.random()))
  views = await import(url.href)
  views.resetViewsForTest()
  views.initViews()
})

afterEach(() => {
  const g = globalThis as any
  g.document = prevDoc
  g.localStorage = prevLS
  g.MutationObserver = prevMO
  setHostedSession(false)
})

test('finish/abandon via showHome returns to Play when launchedFromView is play', () => {
  views.setLaunchedFromView('play')
  els.get('play-root')!.classList.add('hidden')
  els.get('start')!.style.display = 'none'
  views.showHome()
  assert.equal(visible('play-root'), true)
  assert.equal(els.get('start')!.style.display, 'none')
})

test('hosted never shows Play bar or play-root', () => {
  setHostedSession(true)
  views.resetViewsForTest()
  views.initViews()
  views.setView('play')
  assert.equal(visible('ocd-view-bar'), false)
  // CSS also forces display:none on hosted; JS path hides the bar.
  assert.ok(els.get('ocd-view-bar')!.classList.contains('hidden'))
})

test('Play launch with 2v2 attaches config.teams for X01/Cricket only', () => {
  const lineup = ['Ann', 'Bob', 'Cat', 'Dan']
  const teams = teamsFromLineup(lineup)!
  const x01 = withTeamsConfig({ players: lineup, start: 501 }, teams)
  assert.deepEqual(x01.teams, [['Ann', 'Cat'], ['Bob', 'Dan']])
  assert.deepEqual(x01.players, ['Ann', 'Bob', 'Cat', 'Dan'])
  assert.equal(modesSupportTeams('x01'), true)
  assert.equal(modesSupportTeams('cricket'), true)
  assert.equal(modesSupportTeams('tictactoe'), true)
  assert.equal(modesSupportTeams('shanghai'), false)
  assert.equal(modesSupportTeams('gotcha'), false)
  assert.equal(modesSupportTeams('golf'), false)
  assert.equal(modesSupportTeams('pin_sniper'), false)
  assert.equal(modesSupportTeams('scram'), true)
  assert.equal(modesSupportTeams('beat_score'), false)
})

test('every Play shelf mode has a 1-line description, help.ts rules, and a modes.html card', () => {
  const helpSrc = readFileSync(new URL('./help.ts', import.meta.url), 'utf8')
  const modesHtml = readFileSync(new URL('../../../static/modes.html', import.meta.url), 'utf8')
  const all = [...PRIMARY_SHELF, ...SECONDARY_SHELF, ...PARTY_SHELF]
  for (const t of all) {
    assert.ok(MODE_DESC[t.mode] && MODE_DESC[t.mode].trim().length > 0, `missing MODE_DESC for ${t.mode}`)
    assert.match(helpSrc, new RegExp(`\\b${t.mode}\\s*:\\s*\\{title:`), `missing help.ts RULES for ${t.mode}`)
    assert.match(modesHtml, new RegExp(`id="${t.mode}"`), `missing modes.html card for ${t.mode}`)
  }
})

test('shelfTileUnavailable and shelfWhyText cover 0–4 players and 2v2 Teams', () => {
  const byMode = (m: string) => [...PRIMARY_SHELF, ...PARTY_SHELF].find(t => t.mode === m)!
  // 0 players: everything blocked
  assert.ok(shelfTileUnavailable(byMode('x01'), 0, false))
  assert.match(shelfWhyText(PRIMARY_SHELF, 0, false), /Check at least 1 player/)
  // 1 player: primary + Golf ok; other party games blocked
  assert.equal(shelfWhyText(PRIMARY_SHELF, 1, false), '')
  assert.equal(shelfTileUnavailable(byMode('golf'), 1, false), null)
  assert.ok(shelfTileUnavailable(byMode('gotcha'), 1, false))
  assert.ok(shelfTileUnavailable(byMode('killer'), 1, false))
  assert.ok(shelfTileUnavailable(byMode('tictactoe'), 1, false))
  assert.ok(shelfTileUnavailable(byMode('pin_sniper'), 1, false))
  assert.ok(shelfTileUnavailable(byMode('beat_score'), 1, false))
  assert.ok(shelfTileUnavailable(byMode('scram'), 1, false))
  assert.match(shelfWhyText(PARTY_SHELF, 1, false),
    /Party 501.*Party Tournament.*Gotcha.*Killer.*Tic-Tac-Toe.*Closest to the Pin.*Beat the Score.*Scram/)
  assert.ok(!/Golf/.test(shelfWhyText(PARTY_SHELF, 1, false)))
  // 2 players: Gotcha + Tic-Tac-Toe + Golf + Closest to the Pin ok, Killer blocked
  assert.equal(shelfTileUnavailable(byMode('gotcha'), 2, false), null)
  assert.equal(shelfTileUnavailable(byMode('tictactoe'), 2, false), null)
  assert.equal(shelfTileUnavailable(byMode('golf'), 2, false), null)
  assert.equal(shelfTileUnavailable(byMode('pin_sniper'), 2, false), null)
  assert.ok(shelfTileUnavailable(byMode('killer'), 2, false))
  assert.equal(shelfTileUnavailable(byMode('beat_score'), 2, false), null)
  assert.equal(shelfTileUnavailable(byMode('scram'), 2, false), null)
  assert.equal(shelfWhyText(PARTY_SHELF, 2, false), 'Unavailable for 2 players: Party Tournament (4–16p) · Killer (3–4p).')
  // 3 players: Gotcha + Killer + Golf + Closest to the Pin ok, Tic-Tac-Toe blocked
  assert.equal(shelfTileUnavailable(byMode('killer'), 3, false), null)
  assert.equal(shelfTileUnavailable(byMode('golf'), 3, false), null)
  assert.equal(shelfTileUnavailable(byMode('pin_sniper'), 3, false), null)
  assert.ok(shelfTileUnavailable(byMode('tictactoe'), 3, false))
  assert.equal(shelfTileUnavailable(byMode('beat_score'), 3, false), null)
  assert.equal(shelfTileUnavailable(byMode('scram'), 3, false), 'Scram needs 2 players or 2v2 Teams')
  assert.equal(shelfWhyText(PARTY_SHELF, 3, false),
    'Unavailable for 3 players: Party Tournament (4–16p) · Tic-Tac-Toe (2p or 2v2 Teams) · Scram (2p or 2v2 Teams).')
  // 4 players FFA: Tic-Tac-Toe blocked; Killer + Gotcha + Golf + Closest to the Pin ok
  assert.equal(shelfTileUnavailable(byMode('killer'), 4, false), null)
  assert.equal(shelfTileUnavailable(byMode('golf'), 4, false), null)
  assert.equal(shelfTileUnavailable(byMode('pin_sniper'), 4, false), null)
  assert.ok(shelfTileUnavailable(byMode('tictactoe'), 4, false))
  assert.equal(shelfTileUnavailable(byMode('beat_score'), 4, false), null)
  assert.ok(shelfTileUnavailable(byMode('scram'), 4, false))
  assert.equal(shelfWhyText(PRIMARY_SHELF, 4, false), '')
  // 4 players 2v2 Teams: only X01, Cricket, Tic-Tac-Toe playable (Golf / Closest FFA-only)
  assert.equal(shelfTileUnavailable(byMode('x01'), 4, true), null)
  assert.equal(shelfTileUnavailable(byMode('cricket'), 4, true), null)
  assert.equal(shelfTileUnavailable(byMode('tictactoe'), 4, true), null)
  assert.equal(shelfTileUnavailable(byMode('scram'), 4, true), null)
  assert.match(shelfTileUnavailable(byMode('beat_score'), 4, true)!, /free-for-all/)
  assert.ok(shelfTileUnavailable(byMode('shanghai'), 4, true))
  assert.ok(shelfTileUnavailable(byMode('killer'), 4, true))
  assert.ok(shelfTileUnavailable(byMode('gotcha'), 4, true))
  assert.ok(shelfTileUnavailable(byMode('golf'), 4, true))
  assert.ok(shelfTileUnavailable(byMode('pin_sniper'), 4, true))
  assert.match(shelfTileUnavailable(byMode('golf'), 4, true)!, /free-for-all/)
  assert.match(shelfTileUnavailable(byMode('pin_sniper'), 4, true)!, /free-for-all/)
  assert.match(shelfWhyText(PRIMARY_SHELF, 4, true), /^2v2 Teams play X01, Cricket, Tic-Tac-Toe, Scram, Party 501 and Party Tournament — switch to 4 Players/)
  assert.match(shelfWhyText(PARTY_SHELF, 4, true), /^2v2 Teams play X01, Cricket, Tic-Tac-Toe, Scram, Party 501 and Party Tournament/)
  // six, eight and ten can pair up too: Party 501 is the game for that
  assert.equal(shelfTileUnavailable(byMode('party501'), 4, true), null)
  assert.equal(shelfTileUnavailable(byMode('party501'), 6, true), null)
  assert.equal(shelfTileUnavailable(byMode('x01'), 6, true), 'X01 is free-for-all — switch to 6 Players')
  assert.match(shelfWhyText(PRIMARY_SHELF, 6, true), /^3 Pairs play Party 501 and Party Tournament — switch to 6 Players/)
  // Party 501 has no player limit; ordinary modes still cap at 4, so 5+ checked leaves only it.
  assert.equal(shelfTileUnavailable(byMode('party501'), 5, false), null)
  assert.equal(shelfTileUnavailable(byMode('party501'), 9, false), null)
  assert.ok(shelfTileUnavailable(byMode('x01'), 5, false))
  assert.ok(shelfTileUnavailable(byMode('gotcha'), 5, false))
  assert.equal(shelfWhyText(PRIMARY_SHELF, 5, false)?.includes('X01 (1–4p)'), true)
  assert.ok(!/Party 501/.test(shelfWhyText(PARTY_SHELF, 5, false) || ''))
  assert.ok((shelfWhyText(PARTY_SHELF, 5, false) || '').includes('Gotcha (2–4p)'))
})
