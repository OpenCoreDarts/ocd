/**
 * OCD Tournaments view — top-level pane.
 *
 * The Trainer | Play | Tournaments switch lives in app/views.ts (single ViewNav).
 * This module registers tournaments depth/back/onEnter and owns bracket UI only.
 * Match play reuses the existing game screen; this module only starts/resumes
 * matches and re-renders bracket state from GET payloads.
*/
import { $, esc } from '../lib/dom'
import { boardJson, boardPost, req, rosterPlayers, said } from '../lib/api'
import type { GameView, RosterEntry } from '../lib/types'
import { closedName } from '../lib/player_status'
import { hidePane } from '../app/panes'
import { SCREENS } from '../lib/screen'
import { viewNavChanged } from '../app/pane_nav'
import { getView, registerView, setLaunchedFromView, setView } from '../app/views'
import { st } from '../lib/state'
import { zoomReset } from '../lib/board'
import { isHostedSession } from '../lib/online/hosted_player'
import { openFollowCode } from './follow_code'
import { showHelp } from './help'
import { validPlayer } from './users'
import { startWithAnswers } from './sharing'
import { createRequest, createTime, openCreateForm, playersListed } from './tournament_create'
import { drawnPlaces, openOverview, shuffleDraw, startRequest, tapPlace, type Draft } from './tournament_overview'
import { closeFinals, finalsChangeable, finalsDue, finalsRequest, openFinals } from './tournament_finals'
import { closePlayoffs, openPlayoffs, playoffsRequest } from './tournament_playoffs'
import { forgetReady, poolListHtml, poolMatches, renderReady, showAllMatches, startKey } from './tournament_pool'
import { metaLine, metaText, paintPlayed, roundsHtml, standingsHtml, tableFirst } from './tournament_view'
import { isDoubles, isPoolFormat, playersNeeded, throwersLine } from '../lib/tournament_formats'
import { entrantName as nameOf, friendlyWhy, lastMatchLine, pairsLine, poolDoneText, type Slot } from '../lib/tournament_pool'
import { GROUPS_MAX, GROUPS_MIN, TOURNAMENT, formatLabel, legsLabel, rulesText, tournamentValues } from '../lib/tournament_setup'
import { whereText } from '../lib/fixtures'
import { seatRows } from '../lib/seat_rows'
import type { SeatValues } from '../lib/setup_schema'
import { boardFetch } from '../lib/transport'
import { renderView } from '../app/render'
import { clearDarts } from '../app/visit'

/** @deprecated use getView from app/views — kept for call sites in this module.*/
export function currentView(): 'trainer' | 'play' | 'tournaments' {
  return getView()
}

// Re-export so older imports of setView from tournaments keep working.
export { setView }

type Screen = 'list' | 'create' | 'plan' | 'detail'

let screen: Screen = 'list'
let activeTid: string | null = null
/** Last full GET /tournament/{tid} payload — full re-render on every fetch.*/
let detail: any = null
/** The overview shows a tournament that exists already (its players, not drawn), or a new one: ''.*/
let planTid = ''
/** Create was opened from Play: Cancel goes back there.*/
let createFromPlay = false
/** The playoffs step of an open pool is on screen.*/
let choosingPlayoffs = false
/** Finals that are set already are being changed.*/
let changingFinals = false
/** An open pool's "+ Add player" is open.*/
let adding = false
/** An open pool: whose name in the table was tapped, '' for nobody's.*/
let nameOpen = ''
/** The next player's own rules, with handicap on.*/
let newRules: SeatValues = {}
let startingMatch = false
/** Tid of the match we launched — return to bracket on game over.*/
let playingTid: string | null = null
/**
 * Purple match strip (#t-match-strip) visibility — per-leg session.
 * Key is "legsA-legsB" (completed legs). When the key changes (new match or new leg),
 * the strip is allowed again. Once any dart is held/committed this leg, it stays dismissed
 * until the next leg — even if a lean poll omits `held` or mid-visit state flickers.
*/
/** The board's players (GET /roster), kept so a failed refetch never blanks the chips.*/
let roster: RosterEntry[] = []
let rosterRetried = false
let stripLegKey: string | null = null
/** This page has had an answer about the game.*/
let seenGame = false
let stripDismissedThisLeg = false

function setMsg(s: string): void {
  const el = $('t-msg')
  if (el) el.textContent = s
}

function entrantName(eid: string | null | undefined): string { return nameOf(detail, eid) }

const isPool = (): boolean => isPoolFormat(detail?.format)
/** An open pool that still takes players and matches; its playoffs are a bracket like any other.*/
const inPool = (): boolean => isPool() && !detail.completed && !detail.cancelled
  && (!detail.engine || detail.engine.phase === 'pool')

/** One POST with a body; on a refusal the board's own words stand in the view's line.*/
async function send<T = any>(path: string, body: unknown, busy: string, failed: string): Promise<T | null> {
  setMsg(busy)
  const r = await req<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  // req() writes errors to #msg (game status); surface them here too
  setMsg(r ? '' : (($('msg') && $('msg')!.textContent) || failed))
  return r
}
const cupPath = (step = ''): string => '/tournament/' + encodeURIComponent(activeTid || '') + step

/** How many steps into the view (pane_nav's ViewNav via app/views): the list 1 (back from it is
 *  the Trainer view), a new cup or a cup 2, its overview, its playoffs or its finals being changed 3; 0 whenever the
 *  view is not on screen.*/
function navDepth(): number {
  const root = $('tournaments-root')
  if (!root || root.classList.contains('hidden')) return 0
  if (screen === 'list') return 1
  if (screen === 'plan' || (screen === 'detail' && (choosingPlayoffs || changingFinals))) return 3
  return 2
}

/** One step out: the overview → the form or the players it came from, a new cup or a cup → the list, the list →
 *  the Trainer view (as its button in the view bar).
 *  `popovers`: the back key and Escape close an open ⋯ menu or Retire list first (and keep the
 *  step's history entry); the ← Back button closes them with the step.*/
function navBack(popovers = true): boolean {
  if (navDepth() === 0) return false
  const pop = $('t-detail-menu-pop')
  const pick = $('t-retire-pick')
  if (popovers) {
    if (pop && !pop.classList.contains('hidden')) { hideMenu(); viewNavChanged(); return true }
    if (pick && !pick.classList.contains('hidden')) { hideRetirePick(); viewNavChanged(); return true }
  }
  hideMenu()
  hideRetirePick()
  const d = navDepth()
  if (screen === 'plan') { setMsg(''); showScreen(planTid ? 'detail' : 'create'); return true }
  if (d === 3) { choosingPlayoffs = false; leaveFinals(); renderDetail(); viewNavChanged(); return true }
  if (d === 1) { setView('trainer'); viewNavChanged(); return true }   // the list → Trainer
  if (screen === 'create' && createFromPlay) { leaveToPlay(); return true }
  void loadList()
  return true
}

function leaveToPlay(): void {
  createFromPlay = false
  setView('play')
  viewNavChanged()
}

/** Entered via app/views setView('tournaments').*/
function onEnterTournaments(): void {
  showScreen(screen === 'detail' && activeTid ? 'detail' : 'list')
  if (screen === 'list' || !activeTid) void loadList()
  else void loadDetail(activeTid)
}

function showScreen(s: Screen): void {
  viewNavChanged()
  screen = s
  $('t-new-btn')!.classList.toggle('hidden', s !== 'list')      // on a form it would wipe the form
  for (const id of ['t-screen-list', 't-screen-create', 't-screen-plan', 't-screen-detail']) {
    const el = $(id)
    if (!el) continue
    const on = id === 't-screen-' + s
    el.classList.toggle('hidden', !on)
    if (on) el.classList.add('flex')
    else el.classList.remove('flex')
  }
}

// --- list ----------------------------------------------------------------------
async function loadList(): Promise<void> {
  setMsg('')
  showScreen('list')
  activeTid = null
  detail = null
  const box = $('t-list')
  const empty = $('t-list-empty')
  if (!box) return
  box.innerHTML = '<div class="text-ink-faint text-center py-4">loading…</div>'
  let rows: any[] = []
  try {
    const r = await boardFetch('/tournaments')
    if (!r.ok) throw new Error('HTTP ' + r.status)
    rows = await r.json()
  } catch (e) {
    box.innerHTML = '<div class="text-danger-text text-center">could not load tournaments</div>'
    return
  }
  if (!Array.isArray(rows) || !rows.length) {
    box.innerHTML = ''
    if (empty) empty.classList.remove('hidden')
    return
  }
  if (empty) empty.classList.add('hidden')
  box.innerHTML = ''
  for (const row of rows) {
    const corrupt = !!row.corrupt
    const el = document.createElement('button')
    el.type = 'button'
    el.className = 'w-full text-left rounded-theme px-4 py-3 ring-1 '
      + (corrupt
        ? 'bg-surface-1 ring-danger-soft/50 opacity-60 cursor-not-allowed'
        : row.completed
          ? 'bg-surface-1 ring-white/10 active:bg-surface-2'
          : 'bg-surface-2 ring-tournament/30 active:bg-surface-3')
    const badge = corrupt
      ? '<span class="text-danger-text text-xs">corrupt</span>'
      : row.in_flight
        ? '<span class="text-accent-text text-xs font-bold">in flight</span>'
        : row.cancelled
          ? '<span class="text-ink-faint text-xs">deleted</span>'
          : row.completed
            ? '<span class="text-ink-faint text-xs">done</span>'
            : '<span class="text-ok-text text-xs">open</span>'
    el.innerHTML = '<div class="flex justify-between items-center gap-2">'
      + '<div class="font-bold truncate">' + esc(row.name || '(unnamed)') + '</div>'
      + badge + '</div>'
      + '<div class="text-xs text-ink-muted mt-0.5">'
      + esc(formatLabel(row.format || ''))
      + (row.n_entrants != null ? ' · ' + esc(row.n_entrants) + ' entrants' : '')
      + '</div>'
    if (!corrupt) {
      el.onclick = () => { void openTournament(row.tournament_id) }
    }
    box.appendChild(el)
  }
}

// --- create --------------------------------------------------------------------
function openCreate(names: string[] = [], doubles = false): void {
  setMsg('')
  createFromPlay = names.length > 0
  showScreen('create')
  openCreateForm(names, doubles)
}

/** Play's Party Tournament: a new open pool with the checked players in it, open doubles when Play is
 *  set to teams.*/
export function openPartyTournament(names: string[], doubles: boolean): void {
  setView('tournaments')
  openCreate(names, doubles)
}

async function submitCreate(): Promise<void> {
  const made = createRequest()
  if ('error' in made) { setMsg(made.error); $('t-create-name')!.focus(); return }
  if (playersListed()) {
    const { entrants, ...rules } = made.body
    planTid = ''
    showOverview({ title: String(rules.name), meta: metaText(rules), rules, time: createTime(),
      players: entrants as Draft['players'] })
    return
  }
  const go = $('t-create-go') as HTMLButtonElement
  go.disabled = true                                  // a second tap would make a second tournament
  const r = await send<{ tournament_id?: string }>('/tournament/new', made.body, 'creating…', 'create failed')
  go.disabled = false
  if (!r || !r.tournament_id) return
  createFromPlay = false
  await openTournament(r.tournament_id)
}

// --- overview before the start ----------------------------------------------------
function showOverview(d: Draft): void {
  setMsg('')
  showScreen('plan')
  $('t-screen-plan')!.closest('.overflow-y-auto')!.scrollTop = 0
  openOverview(d)
}

/** The overview of a tournament whose players were entered one by one.*/
function overviewOfEntrants(): void {
  if (!detail || !activeTid) return
  const cfg = detail.cfg || {}
  const players: Draft['players'] = Object.values(detail.entrants || {}).map((e: any) =>
    ({ name: e.name, ...(e.start ? { start: e.start } : {}), ...(e.out ? { out: e.out } : {}) }))
  const rules = { name: detail.name, format: detail.format, legs_to_win: cfg.legs_to_win,
    final_legs_to_win: cfg.final_legs_to_win ?? null, ranked: !!cfg.ranked, starter_mode: cfg.starter_mode ?? null,
    start: cfg.start || 501, out: cfg.out || 'double', handicap: !!cfg.handicap,
    target_games: cfg.target_games ?? null, ...(detail.format === 'groups_finals' ? { semis: cfg.semis !== false } : {}) }
  planTid = activeTid
  showOverview({ title: detail.name, meta: metaText(rules), rules, players, time: { ...rules, players: players.length,
    starter_mode: rules.starter_mode || 'off', seats: rules.handicap ? players.map((p) =>
      ({ start: p.start || rules.start, out: p.out || rules.out })) : undefined } })
}

async function startTournament(): Promise<void> {
  const go = $('t-plan-go') as HTMLButtonElement
  go.disabled = true                                  // a second tap would make a second tournament
  const done = await (planTid ? drawEntered(planTid) : createDrawn())
  go.disabled = false
  if (!done) return
  createFromPlay = false
  await openTournament(done)
}

async function drawEntered(tid: string): Promise<string> {
  const ids = Object.keys(detail.entrants || {})
  return await send(cupPath('/draw'), { order: drawnPlaces().map((i) => ids[i]) }, 'starting…', 'start failed') ? tid : ''
}

async function createDrawn(): Promise<string> {
  const r = await send<{ tournament_id?: string }>('/tournament/new', startRequest(), 'starting…', 'start failed')
  return r?.tournament_id || ''
}

// --- detail --------------------------------------------------------------------
async function openTournament(tid: string): Promise<void> {
  if (activeTid !== tid) { choosingPlayoffs = false; leaveFinals(); adding = false; nameOpen = ''; newRules = {}; forgetReady() }
  activeTid = tid
  showScreen('detail')
  await loadDetail(tid)
}

async function loadDetail(tid: string): Promise<void> {
  setMsg('')
  let s: any = null
  try {
    const r = await boardFetch('/tournament/' + encodeURIComponent(tid))
    if (!r.ok) {
      const d = await r.json().catch(() => ({}))
      setMsg(d.detail || ('error ' + r.status))
      return
    }
    s = await r.json()
  } catch (e) {
    setMsg('network error loading tournament')
    return
  }
  detail = s
  renderDetail()
}

function renderDetail(): void {
  if (!detail) return
  const nameEl = $('t-detail-name')
  const metaEl = $('t-detail-meta')
  if (nameEl) nameEl.textContent = detail.name || 'Tournament'
  if (metaEl) metaEl.textContent = metaLine(detail)

  const drawn = isPool() || detail.order != null       // an open pool has no draw
  const preDraw = !drawn
  const finished = !!(detail.completed || detail.cancelled)

  const entrantsBlock = $('t-entrants-block')
  const bracketBlock = $('t-bracket-block')
  const playoffsBlock = $('t-playoffs-block')
  const cancelBtn = $('t-menu-cancel')
  if (cancelBtn) cancelBtn.classList.toggle('hidden', finished)
  // the ⋯ menu offers Void, Change finals and Retire only when they can apply
  if (!finalsChangeable(detail)) leaveFinals()
  $('t-menu-finals')?.classList.toggle('hidden', !finalsChangeable(detail) || changingFinals)
  $('t-menu-void')?.classList.toggle('hidden', !(detail.in_flight && detail.live_match))
  $('t-menu-retire')?.classList.toggle('hidden', !(detail.retirable && detail.retirable.length))
  if ($('t-menu-retire')) $('t-menu-retire')!.textContent = inPool() ? 'Player leaves for good…' : 'Retire player…'
  // a code is for a tournament that is played, or its result; the hosted page has its own address
  $('t-follow')?.classList.toggle('hidden', !detail.engine || !!detail.cancelled || isHostedSession())
  const menuBtn = $('t-detail-menu')
  if (menuBtn) menuBtn.classList.toggle('hidden', finished)
  hideRetirePick()

  // Hide them all, then show the right stage
  for (const el of [entrantsBlock, bracketBlock, playoffsBlock]) {
    if (!el) continue
    el.classList.add('hidden')
    el.classList.remove('flex')
  }

  if (finished && preDraw) {
    // cancelled before draw — show read-only entrant list if any
    showEntrantsBlock()
    $('t-add')?.classList.add('hidden')
    $('t-goto-plan')?.classList.add('hidden')
    $('t-goto-why')!.textContent = ''
  } else if (preDraw && screen === 'detail') {
    $('t-add')?.classList.remove('hidden')
    $('t-goto-plan')?.classList.remove('hidden')
    showEntrantsBlock()
  } else if (choosingPlayoffs && canPlayOff()) {
    playoffsBlock?.classList.remove('hidden')
    playoffsBlock?.classList.add('flex')
    openPlayoffs(detail, cupPath())
  } else if (drawn) {
    choosingPlayoffs = false
    showBracketBlock()
  }

}

function showEntrantsBlock(): void {
  $('t-goto-why')?.before($('t-add')!)
  paintAdd(false)
  const block = $('t-entrants-block')
  if (block) { block.classList.remove('hidden'); block.classList.add('flex') }
  const box = $('t-entrants')
  if (!box || !detail) return
  const entries = Object.entries(detail.entrants || {}) as [string, any][]
  if (!entries.length) {
    box.innerHTML = '<div class="text-ink-faint text-sm">no entrants yet</div>'
  } else {
    const fixed = !!(detail.completed || detail.cancelled)
    box.innerHTML = entries.map(([id, e]) =>
      '<div class="rounded-theme bg-surface-2 pl-3 text-sm flex items-center justify-between min-h-11">'
      + '<span>' + esc(e.name) + (e.retired ? ' <span class="text-danger-text">(retired)</span>' : '') + '</span>'
      + (fixed ? '' : '<button type="button" class="w-11 h-11 text-ink-muted" data-out="' + esc(id) + '" title="Remove" aria-label="Remove '
        + esc(e.name) + '">✕</button>')
      + '</div>'
    ).join('')
  }
  const groups = detail.format === 'groups_finals'
  const n = entries.length
  const few = groups ? n < GROUPS_MIN || n > GROUPS_MAX : n < 2
  ;($('t-goto-plan') as HTMLButtonElement).disabled = few
  $('t-goto-why')!.textContent = groups ? `For ${GROUPS_MIN} to ${GROUPS_MAX} players. ${n === 1 ? '1 is' : n + ' are'} in.`
    : few ? 'Two players or more, then the overview.' : ''
  void loadRoster()
}

/** `quiet`: something else on the screen is the thing to do.*/
function paintAdd(quiet: boolean): void {
  const go = $('t-entrant-add')
  if (go) {
    go.className = 'px-4 py-2 rounded-theme font-bold '
      + (quiet ? 'bg-surface-3 active:bg-surface-2' : 'bg-accent active:bg-accent-active text-accent-contrast')
  }
  const box = $('t-add-rules')
  if (!box) return
  box.textContent = ''
  const cfg = detail?.cfg || {}
  if (!cfg.handicap) return
  const values = { ...tournamentValues('off'), start: cfg.start || 501, finish: cfg.out || 'double', handicap: true }
  const rows = seatRows(TOURNAMENT, { n: 2, values, seats: newRules }, ['The next player'], (id, row) => {
    newRules = { ...newRules, [id]: row }
    paintAdd(quiet)
  })
  if (rows) box.appendChild(rows)
}

/** The board's players as one tap each. The datalist this replaced showed nothing
 *  on the tablet's browser.*/
async function loadRoster(): Promise<void> {
  renderRoster()
  const r = await rosterPlayers()
  if (r && r.length) { roster = r; renderRoster(); return }
  // Same as setup: a fetch right after a trainer restart can be refused; retry once, never
  // clobber a good list with a failed one.
  if (!roster.length && !rosterRetried) {
    rosterRetried = true
    setTimeout(() => { void loadRoster() }, 1500)
  }
}

function renderRoster(): void {
  const box = $('t-roster')
  if (!box) return
  box.innerHTML = ''
  const open = !!detail && (inPool() || detail.order == null) && !(detail.completed || detail.cancelled)
    && !$('t-add')?.classList.contains('hidden')
  const entered = enteredNames()
  // an ended guest is never offered as a local player;: nor is any closed name
  const free = roster.filter(p => p.name && !entered.has(p.name.trim().toLowerCase())
    && !closedName(p))
  if (!open || !free.length) { box.classList.add('hidden'); return }
  box.classList.remove('hidden')
  const head = document.createElement('div')
  head.textContent = 'Tap a player to add them'
  box.appendChild(head)
  for (const p of free) {
    const b = document.createElement('button')
    b.type = 'button'
    const pc = st.PLAYER_COLORS[p.name.toLowerCase()]
    if (pc) { const dot = document.createElement('i'); dot.style.background = pc; b.appendChild(dot) }
    // textContent: a player name is user input
    b.appendChild(document.createTextNode(p.name))
    b.onclick = async () => {
      b.disabled = true
      if (!await postEntrant(p.name)) b.disabled = false
    }
    box.appendChild(b)
  }
}

/** The names that are in, as the board compares them: trimmed, case-folded (identity.normalize_player).
 *  Whoever left an open pool is not: adding them brings the same player back.*/
function enteredNames(): Set<string> {
  return new Set(Object.values(detail?.entrants || {}).filter((e: any) => !e?.retired)
    .map((e: any) => String(e?.name || '').trim().toLowerCase()))
}

/** POST one entrant, then reload the detail. False when the board refused it.*/
async function postEntrant(name: string): Promise<boolean> {
  if (!activeTid) return false
  const own = newRules.start?.[0], out = newRules.double_out?.[0]
  const body = { name, ...(own ? { start: own } : {}), ...(out ? { out: out === 'off' ? 'straight' : 'double' } : {}) }
  const r = await send<{ entrant_id: string }>(cupPath('/entrant'), body, 'adding…', 'add failed')
  if (!r) return false
  const back = !!detail?.entrants?.[r.entrant_id]?.retired
  newRules = {}
  if (inPool() && !detail.engine) adding = true         // the names go in one after the other
  await loadDetail(activeTid)
  const e = detail?.entrants?.[r.entrant_id]
  if (back && e) {                      // after the reload, which clears the line
    const cfg = detail.cfg || {}
    setMsg(e.name + ' is back' + (cfg.handicap ? ' · ' + rulesText(e.start || cfg.start, e.out || cfg.out) : ''))
  }
  return true
}

async function addEntrant(): Promise<void> {
  if (!activeTid) return
  const inp = $('t-entrant-name') as HTMLInputElement
  const name = (inp.value || '').trim()
  if (!validPlayer(name)) {
    setMsg('names need 3+ letters ("player" is reserved)')
    return
  }
  // one name, one entrant: a match cannot seat two identical names (the board refuses it too, 422)
  if (enteredNames().has(name.toLowerCase())) {
    setMsg(name + ' is already entered')
    return
  }
  if (await postEntrant(name)) inp.value = ''
}

// --- an open pool's playoffs ------------------------------------------------------
/** Nothing in flight, and enough players still here to play on or a leader to crown.*/
function canPlayOff(): boolean {
  return inPool() && !!detail.engine && !detail.in_flight
    && (canSeat() || (stillHere() > 0 && Object.keys(detail.engine.results || {}).length > 0))
}
const anybodyAway = (): boolean => (detail.engine?.away || []).length > 0
/** Enough players still here for a match.*/
const canSeat = (): boolean => stillHere() >= playersNeeded(detail.format)
const stillHere = (): number => (detail.standings || []).filter((r: any) => !r.left).length

function showPlayoffs(): void {
  if (!canPlayOff()) return
  choosingPlayoffs = true
  setMsg('')                                          // what was said on the page before is done
  closePlayoffs()                                     // it opens on its first answers
  renderDetail()
  viewNavChanged()
}

async function submitPlayoffs(): Promise<void> {
  if (!activeTid) return
  const go = $('t-po-go') as HTMLButtonElement
  go.disabled = true
  const r = await send(cupPath('/playoffs'), playoffsRequest(), 'starting the playoffs…', 'could not start the playoffs')
  go.disabled = false
  if (!r) return
  choosingPlayoffs = false
  adding = false
  await loadDetail(activeTid)
}

// --- the finals after the groups --------------------------------------------------
function leaveFinals(): void {
  if (changingFinals) closeFinals()
  changingFinals = false
}

function changeFinals(): void {
  hideMenu()
  if (!finalsChangeable(detail)) return
  changingFinals = true
  setMsg('')
  renderDetail()
  viewNavChanged()
}

async function submitFinals(): Promise<void> {
  if (!activeTid) return
  const go = $('t-fi-go') as HTMLButtonElement
  go.disabled = true
  const r = await send(cupPath('/finals'), finalsRequest(), 'setting up the finals…', 'could not set up the finals')
  const why = r ? '' : $('t-msg')!.textContent || ''
  go.disabled = false
  if (r) leaveFinals()
  await loadDetail(activeTid)                         // after a refusal too: another screen may have been first
  viewNavChanged()
  if (why) setMsg(why)
}

// --- bracket / table -----------------------------------------------------------
function showBracketBlock(): void {
  const block = $('t-bracket-block')
  if (block) { block.classList.remove('hidden'); block.classList.add('flex') }
  const slots: Slot[] = detail.playable_slots || []
  const pool = inPool()
  const matches = pool ? poolMatches(detail, slots, cupPath(), showBracketBlock) : slots
  renderReady(detail, pool && !detail.in_flight && (slots.length > 0 || anybodyAway()),
    showBracketBlock, (id) => { void setAway(id, false) })
  const finals = settingFinals()
  $('t-finals')!.classList.toggle('hidden', !finals)
  $('t-finals')!.classList.toggle('flex', finals)
  if (finals) openFinals(detail, cupPath())
  renderNextUp(finals ? undefined : matches[0])
  renderBracket(matches)
  renderPoolBar(pool, slots.length)
  renderStandings()
}

/** The finals card is on screen, with the matches it leads to.*/
const settingFinals = (): boolean => finalsDue(detail) || changingFinals

/** The best match for whoever is ready, with the screen's one filled key.*/
function renderNextUp(next: Slot | undefined): void {
  const nextBox = $('t-next-up')
  const flightBox = $('t-in-flight')
  if (!detail || !nextBox || !flightBox) return

  const lm = detail.in_flight && detail.live_match
  const last = lm ? '' : lastMatchLine(detail)
  $('t-last-match')!.textContent = last ? 'Last match: ' + last : ''
  $('t-last-match')!.classList.toggle('hidden', !last)
  flightBox.classList.toggle('hidden', !lm)
  nextBox.classList.toggle('hidden', !!lm || !next || !!(detail.completed || detail.cancelled))
  if (lm) {
    const names = (lm.players && lm.players.length)
      ? lm.players
      : (lm.entrants || []).map((id: string) => entrantName(id))
    const lab = $('t-in-flight-label')
    if (lab) lab.textContent = throwersLine(names)
    $('t-in-flight-sub')!.textContent = [whereText(detail.plan, lm.slot_id), legsLabel(lm.legs_to_win)].filter(Boolean).join(' · ')
    return
  }
  if (!next) return
  $('t-next-label')!.textContent = pairsLine(detail, next)
  $('t-next-sub')!.textContent = [whereText(detail.plan, next.slot_id), ownRules(next.a), ownRules(next.b), legsLabel(next.legs_to_win), rankedLabel(next)]
    .filter(Boolean).join(' · ')
  ;($('t-start-match') as HTMLElement).dataset.slot = next.slot_id
}

/** A handicapped player's rules, by name; '' for whoever plays the tournament's own.*/
function ownRules(eid: string | null): string {
  const e = eid && detail.entrants[eid]
  if (!e || !(e.start || e.out)) return ''
  return e.name + ' ' + rulesText(e.start || detail.cfg.start, e.out || detail.cfg.out)
}

/** Under an open pool's table: more players, and its end. The playoffs are the thing to do once no
 *  match is left.*/
function renderPoolBar(pool: boolean, open: number): void {
  const bar = $('t-pool-bar')
  const add = $('t-add')
  if (!bar || !add) return
  bar.classList.toggle('hidden', !pool)
  bar.classList.toggle('flex', pool)
  $('t-pool-done')!.textContent = pool && open ? poolDoneText(detail) : ''
  $('t-pool-done')!.classList.toggle('hidden', !$('t-pool-done')!.textContent)
  if (!pool) { if (isPool()) add.classList.add('hidden'); return }
  const waiting = !detail.engine
  const last = canPlayOff() && !open && !anybodyAway()      // whoever is away may come back
  const go = $('t-pool-playoffs')!
  go.classList.toggle('hidden', !canPlayOff())
  go.textContent = !canSeat() ? 'Crown the leader…' : isDoubles(detail.format) ? 'Start the final…' : 'Start playoffs…'
  go.className = go.className.replace(/ (bg-surface-1 ring-1 ring-tournament-text|bg-accent text-accent-contrast)/,
    last ? ' bg-accent text-accent-contrast' : ' bg-surface-1 ring-1 ring-tournament-text')
  bar.after(add)
  $('t-pool-add')!.classList.toggle('hidden', waiting)
  $('t-pool-add')!.setAttribute('aria-expanded', adding || waiting ? 'true' : 'false')
  add.classList.toggle('hidden', !(adding || waiting))
  paintAdd(!waiting)
  if (adding || waiting) void loadRoster()
}

/** Why is this match ranked or friendly? Advisory — the runner re-checks identities at match
 * start (a key claimed after entry still ranks), but "friendly and here is WHY" beats the bare
 * FRIENDLY badge the player puzzled over (Bo1 never ranks — one leg mostly
 * measures who threw first; first-to-2 makes both players break).*/
function rankedLabel(s: Slot): string {
  if (!detail || !detail.cfg || !detail.cfg.ranked) return 'friendly'
  if (s.friendly) return 'friendly (' + friendlyWhy(s.friendly) + ')'
  const noId = [s.a, s.b].filter(e => e && detail.entrants && detail.entrants[e]
                                  && !detail.entrants[e].npub)
  if (noId.length) {
    return 'friendly (' + noId.map(e => entrantName(e as string)).join(' & ') + ': no player ID)'
  }
  return 'ranked'
}

/** The groups, the bracket or the pairs, as the board plans them, with every result so far.*/
function renderBracket(matches: Slot[]): void {
  const box = $('t-bracket')
  if (!box || !detail) return
  const eng = detail.engine
  if (!eng) {
    box.innerHTML = '<div class="text-ink-faint text-sm">'
      + (isDoubles(detail.format) ? 'Add four players to begin.' : isPool() ? 'Add two players to begin.' : 'no bracket yet') + '</div>'
    return
  }
  if (inPool()) {
    box.innerHTML = detail.in_flight ? '' : poolListHtml(detail, matches)
    return
  }
  const open: Slot[] = detail.in_flight || detail.completed || detail.cancelled ? [] : detail.playable_slots || []
  const start = (id: string): string => {
    const s = open.find((x) => x.slot_id === id)
    return s ? startKey(detail, s) : ''
  }
  box.innerHTML = roundsHtml(detail, { open, start, groupsOnly: settingFinals() })
}

function renderStandings(): void {
  const box = $('t-standings')
  if (!box || !detail) return
  if (tableFirst(detail)) $('t-bracket')!.before(box)
  else $('t-pool-done')!.after(box)
  const keys = inPool() && detail.engine?.away ? {      // an older board can not do it
    open: nameOpen, retirable: detail.retirable || [] } : null
  box.innerHTML = standingsHtml(detail, keys)
  box.after($('t-played')!)
  paintPlayed($('t-played')!, detail)
}

// --- match start / resume ------------------------------------------------------
/** A match takes the board. A free game that is still on it is asked about first, as by every other
 *  start; a match of this tournament, an online match and a finished game are the board's to decide.*/
async function askForTheBoard(go: () => Promise<unknown>): Promise<void> {
  const out = await boardJson<GameView>('/status')
  const v = out.ok ? out.body : null
  if (v?.mode && v.state && !v.state.is_over && !v.tournament && !v.online?.bound) {
    const { confirmAbandonIfPlaying } = await import('./start')      // it resumes matches through this file
    confirmAbandonIfPlaying(async () => { await go() })
  } else await go()
}

async function startMatch(slotId: string | undefined): Promise<void> {
  if (!activeTid || !detail || !slotId || startingMatch) return
  startingMatch = true
  try { await askAndStart(slotId) } finally { startingMatch = false }
}

async function askAndStart(slotId: string): Promise<void> {
  setMsg('starting match…')
  const path = cupPath('/match/start')
  const out = await startWithAnswers<GameView>((can_ask) => boardPost(path, { slot_id: slotId, can_ask }))
  if (!out) { setMsg(''); return }                    // Cancel on a player's question: no match
  const r = said(out)
  if (!r) {
    const why = ($('msg') && $('msg')!.textContent) || 'start failed'
    // the board may have moved the bracket on (walkovers): show what it is now
    await loadDetail(activeTid!)
    setMsg(why)
    return
  }
  forgetReady()                                       // whoever was ready is playing now
  playingTid = activeTid
  enterGameFromTournament(r, '')
}

/** The board let go of the tournament match (New game → Abandon & continue paused it): the next
 *  game that ends is not this match, so it must not bounce to the bracket.*/
export function forgetTournamentMatch(): void {
  playingTid = null
}

/** The home's ▶ Resume for a tournament match: the same resume as
 *  Tournaments → Resume match, so the result is scored into the bracket. On a refusal the
 *  tournament opens, where the message and the ⋯ menu are.*/
export async function resumeTournamentMatch(tid: string): Promise<void> {
  activeTid = tid
  screen = 'detail'
  // Persist tournaments as the return home without revealing the pane mid-resume.
  localStorage.setItem('ocd-view', 'tournaments')
  setLaunchedFromView('tournaments')
  if (!await resumeMatch()) {
    const why = $('t-msg')?.textContent || ''
    setView('tournaments')
    await openTournament(tid)
    if (why) setMsg(why)
  }
}

async function resumeMatch(): Promise<boolean> {
  if (!activeTid) return false
  // Already scoring on this process — just reveal the game screen (no server call needed).
  const out = await boardJson<GameView>('/status')     // any failure falls through to POST resume
  const status = out.ok ? out.body : null
  if (status && status.tournament && status.tournament.tid === activeTid && status.state) {
    playingTid = activeTid
    enterGameFromTournament(status, '')
    return true
  }
  setMsg('resuming…')
  const r = await req('/tournament/' + encodeURIComponent(activeTid) + '/match/resume', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{}',
  })
  if (!r) {
    setMsg(($('msg') && $('msg')!.textContent) || 'resume failed')
    return false
  }
  playingTid = activeTid
  // Show the game's own line, which is on screen. The previous banner named a button that no
  // longer exists, and nobody could see that banner.
  enterGameFromTournament(r, RESUMED_MSG)
  return true
}

/** On the game's own line, which is on screen during play.*/
const RESUMED_MSG = 'Match resumed from the last confirmed dart — pull any darts in the board before you throw.'

function enterGameFromTournament(view: any, msg: string): void {
  // Stay on ocd-view=tournaments in localStorage so we return after; hide pane only.
  localStorage.setItem('ocd-view', 'tournaments')
  setLaunchedFromView('tournaments')
  hidePane('tournaments-root')
  hidePane('play-root')
  const start = $('start')
  if (start) start.style.display = 'none'
  st.MODE = view.mode || 'match501'
  clearDarts()
  // Held until the first dart or a pull: a poll re-render writes the status line ("0 darts")
  // over #msg, which used to erase the instruction before anyone could read it.
  st.HOLD_MSG = msg
  renderView(view)
  zoomReset()
  if (msg) {
    $('msg')!.textContent = msg
    $('msg')!.classList.add('text-accent-text')
  } else if (($('msg')!.textContent || '').startsWith('🏁')) $('msg')!.textContent = ''     // the last match's result
  setMsg('')
}

/**
 * Called from renderView when a tournament-sourced game ends — return to bracket.
 * Also paints the live match strip.
*/
export function onGameView(v: GameView | null): void {
  // Match header strip (purple). Overlaps the board and duplicates the scoreboard during
  // play, so it only earns pixels while WAITING for a leg's first dart: match start and
  // each new leg (who throws first, the standing). One dart detected → gone.
  
  // History: c7b8b83 hid on held/throw_in_visit/sum(darts). That still re-showed mid-leg when
  // a lean /poll omitted `held`, or after a multi-leg reset path left counters zero while
  // the tablet still had darts on the card. Per-leg dismiss latches until legs change.
  const strip = $('t-match-strip')
  const stripText = $('t-match-strip-text')
  const live = v && v.tournament
  if (strip) {
    const s = (v && v.state) || {}
    const legs = s.legs
    const legKey = live
      ? (Array.isArray(legs) ? (legs[0] + '-' + legs[1]) : 'live')
      : null
    if (legKey !== stripLegKey) {
      stripLegKey = legKey
      stripDismissedThisLeg = false
    }
    // Any dart activity this leg latches dismiss (held batch, direct commit, or sub-game totals).
    // Also trust client HELD_N — slots can paint from st before the envelope's held is trusted.
    const heldN = (v && v.held && v.held.length) || st.HELD_N || 0
    const tiv = (v && v.throw_in_visit) || 0
    const committedThisLeg = Array.isArray(s.darts)
      ? s.darts.reduce((a: number, b: number) => a + (b || 0), 0)
      : (typeof s.darts === 'number' ? s.darts : 0)
    if (heldN > 0 || tiv > 0 || committedThisLeg > 0) {
      stripDismissedThisLeg = true
    }
    const show = !!(live && !stripDismissedThisLeg && !(v && v.is_over))
    if (show) {
      strip.classList.remove('hidden')
      const more = Number(live.legs_to_win) > 1 && Array.isArray(legs)
      if (stripText) {
        stripText.textContent = [throwersLine(live.players), more ? 'legs ' + legs[0] + '–' + legs[1] : '',
          live.legs_to_win != null ? legsLabel(live.legs_to_win) : ''].filter(Boolean).join(' · ')
      }
    } else {
      strip.classList.add('hidden')
    }
    if (!live) {
      stripLegKey = null
      stripDismissedThisLeg = false
    }
  }

  // A page opened again in the middle of a match comes back to the tournament like the one it began on.
  if (live && live.tid && !(v && v.is_over) && getView() === 'tournaments') playingTid = live.tid
  // Opened again on a result that was played from here: the tournaments come back as well.
  const reopened = !!v && !seenGame && getView() === 'tournaments'
  if (v && v.state) seenGame = true
  if (v && v.is_over && !live && !playingTid && reopened) returnIn(RESULT_STAY_MS)
  if (v && v.is_over && playingTid && !live) {
    activeTid = playingTid                            // where the result's own key leads, too
    screen = 'detail'
    playingTid = null
    stripLegKey = null
    stripDismissedThisLeg = false
    returnIn(RESULT_STAY_MS)
  }
}

/** How long a finished match stays on the board, so that "See results" can be tapped.*/
const RESULT_STAY_MS = 5000
let returnTimer: ReturnType<typeof setTimeout> | undefined
/** The tournament comes back by itself, but never over a screen somebody opened: its result waits
 *  for its own way out. `wasOpen`: one was open just now, and what it started may still be on its way.*/
function returnIn(ms: number, wasOpen = false): void {
  clearTimeout(returnTimer)
  returnTimer = setTimeout(() => {
    const root = $('tournaments-root')
    if (!st.LAST_VIEW?.is_over || getView() !== 'tournaments' || (root && !root.classList.contains('hidden'))) return
    const open = SCREENS.some((s) => $(s.pane) && !$(s.pane)!.classList.contains('hidden'))
    if (open || wasOpen) returnIn(1000, open)
    else setView('tournaments')
  }, ms)
}

// --- void / retire -------------------------------------------------------------
function hideMenu(): void {
  const pop = $('t-detail-menu-pop')
  if (pop) pop.classList.add('hidden')
}

async function voidLiveMatch(): Promise<void> {
  hideMenu()
  if (!activeTid || !detail || !detail.live_match) {
    setMsg('no live match to void')
    return
  }
  const mid = detail.live_match.match_id
  const lm = detail.live_match
  const who = throwersLine((lm.players && lm.players.length) ? lm.players
    : (lm.entrants || []).map((id: string) => entrantName(id)))
  if (!confirm('Void the match ' + who + '?\n\nIt is played again from the start. The board game is abandoned.')) return
  const r = await req('/tournament/' + encodeURIComponent(activeTid) + '/match/void', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ match_id: mid, running: true }),
  })
  if (!r) {
    setMsg(($('msg') && $('msg')!.textContent) || 'void failed')
    return
  }
  playingTid = null
  await loadDetail(activeTid)
  setMsg('match voided')              // after the reload, which clears the line
}

/** Retire: the players a retire still applies to, one tap each (the
 *  prompt() this replaced does not show in the board app's WebView).*/
function retireEntrant(): void {
  hideMenu()
  if (!activeTid || !detail) return
  const ids: string[] = detail.retirable || []
  if (!ids.length) { setMsg('nobody left to retire'); return }
  const box = $('t-retire-list')
  const pick = $('t-retire-pick')
  if (!box || !pick) return
  $('t-retire-why')!.textContent = inPool()
    ? 'Who leaves for good? Their results stay. + Add player brings them back.'
    : 'Retire which player? Their remaining matches become walkovers.'
  box.innerHTML = ''
  for (const eid of ids) {
    const b = document.createElement('button')
    b.type = 'button'
    b.className = 'px-4 py-2 rounded-theme bg-surface-3 active:bg-surface-1 font-bold'
    b.textContent = entrantName(eid)                 // a player name is user input
    b.onclick = () => { void retireOne(eid) }
    box.appendChild(b)
  }
  pick.classList.remove('hidden')
  pick.classList.add('flex')
}

function hideRetirePick(): void {
  const pick = $('t-retire-pick')
  if (pick) { pick.classList.add('hidden'); pick.classList.remove('flex') }
}

/** Away for a bit, or back in: only the next matches pass them by.*/
async function setAway(eid: string, away: boolean): Promise<void> {
  if (!activeTid || !detail) return
  const name = entrantName(eid)
  const r = await send(cupPath('/away'), { entrant_id: eid, away }, 'saving…', 'that did not work')
  const why = r ? '' : $('t-msg')!.textContent || ''
  if (r) nameOpen = ''
  await loadDetail(activeTid)
  setMsg(why || (away ? name + ' is away. The next matches pass them by.' : name + ' is back in'))
}

async function retireOne(eid: string): Promise<void> {
  if (!activeTid || !detail) return
  const name = entrantName(eid)
  const leaves = inPool()
  if (!confirm(leaves ? name + ' leaves for good? Their results stay, and they get no more matches.'
    : 'Retire ' + name + '? Their remaining matches become walkovers.')) return
  hideRetirePick()
  const r = await req('/tournament/' + encodeURIComponent(activeTid) + '/retire', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ entrant_id: eid }),
  })
  if (!r) {
    setMsg(($('msg') && $('msg')!.textContent) || 'retire failed')
    return
  }
  nameOpen = ''
  await loadDetail(activeTid)
  setMsg(name + (leaves ? ' has left' : ' retired'))            // after the reload, which clears the line
}

/** Before the draw: a name entered by mistake goes, as if it had never been there.*/
async function removeEntrant(eid: string): Promise<void> {
  if (!activeTid || !detail) return
  const name = entrantName(eid)
  if (!await send(cupPath('/retire'), { entrant_id: eid }, 'removing…', 'that did not work')) return
  await loadDetail(activeTid)
  setMsg(name + ' is out')
}

async function cancelTournament(): Promise<void> {
  hideMenu()
  if (!activeTid || !detail) return
  if (detail.completed || detail.cancelled) {
    setMsg('tournament already finished')
    return
  }
  const name = detail.name || 'this tournament'
  const extra = detail.in_flight
    ? '\n\nA live match will be voided and the board game abandoned.'
    : ''
  if (!confirm('Delete ' + name + '?\n\nIt will no longer be open. History stays on the board (marked deleted).' + extra)) {
    return
  }
  const r = await req('/tournament/' + encodeURIComponent(activeTid) + '/cancel', {
    method: 'POST',
  })
  if (!r) {
    setMsg(($('msg') && $('msg')!.textContent) || 'delete failed')
    return
  }
  playingTid = null
  setMsg('tournament deleted')
  await loadList()
}


// --- init ----------------------------------------------------------------------
export function init(): void {
  // Single ViewNav lives in app/views — register tournaments depth/back here.
  registerView('tournaments', {
    depth: navDepth,
    back: () => navBack(true),
    onEnter: onEnterTournaments,
  })
  // The offline watchdog (app/contact) fires 3s after the last STAMPED response, and the game
  // poll loop doesn't run without a live game — the start screen keeps a 3s /status heartbeat
  // for exactly this reason (panes/start.ts). Without the same beat here, merely SWITCHING to
  // Tournaments raised the red "not talking to the board" banner. req()
  // stamps contact on any response; same interval as start.ts so one proven cadence rules both.
  setInterval(() => {
    const root = $('tournaments-root')
    if (!root || root.classList.contains('hidden')) return
    void req('/status')
  }, 3000)

  $('t-rules')!.onclick = () => showHelp('party_tournament')
  $('t-menu-rules')!.onclick = () => { hideMenu(); showHelp('party_tournament') }
  $('t-new-btn')!.onclick = () => openCreate()
  $('t-create-go')!.onclick = () => { void submitCreate() }

  $('t-create-cancel')!.onclick = () => { if (createFromPlay) leaveToPlay(); else void loadList() }
  $('t-detail-back')!.onclick = () => { navBack(false) }

  $('t-entrant-add')!.onclick = () => { void addEntrant() }
  $('t-entrant-name')!.addEventListener('keydown', (ev: KeyboardEvent) => {
    if (ev.key === 'Enter') { ev.preventDefault(); void addEntrant() }
  })
  $('t-goto-plan')!.onclick = () => overviewOfEntrants()
  $('t-entrants')!.addEventListener('click', (ev: MouseEvent) => {
    const eid = (ev.target as HTMLElement).closest<HTMLElement>('[data-out]')?.dataset.out
    if (eid) void removeEntrant(eid)
  })
  $('t-plan-back')!.onclick = () => { navBack(false) }
  $('t-plan-shuffle')!.onclick = () => shuffleDraw()
  $('t-plan-go')!.onclick = () => { void startTournament() }
  $('t-plan-body')!.addEventListener('click', (ev: MouseEvent) => {
    const place = (ev.target as HTMLElement).closest<HTMLElement>('[data-swap]')?.dataset.swap
    if (place) tapPlace(place)
  })
  const begin = (slot: string | undefined) => { void askForTheBoard(() => startMatch(slot)) }
  $('t-start-match')!.onclick = () => begin($('t-start-match')!.dataset.slot)
  $('t-bracket')!.addEventListener('click', (ev: MouseEvent) => {
    const b = (ev.target as HTMLElement).closest('button')
    if (b?.dataset.start) begin(b.dataset.start)
    else if (b?.id === 't-pool-all') { showAllMatches(); showBracketBlock() }
  })
  $('t-standings')!.addEventListener('click', (ev: MouseEvent) => {
    const b = (ev.target as HTMLElement).closest('button')
    const eid = b?.closest<HTMLElement>('[data-keys]')?.dataset.keys
    if (b?.dataset.name) { nameOpen = nameOpen === b.dataset.name ? '' : b.dataset.name; renderStandings() }
    else if (b && eid && b.dataset.away !== undefined) void setAway(eid, !!b.dataset.away)
    else if (eid) void retireOne(eid)
  })
  $('t-pool-add')!.onclick = () => { adding = !adding; showBracketBlock() }
  $('t-pool-playoffs')!.onclick = () => showPlayoffs()
  $('t-po-go')!.onclick = () => { void submitPlayoffs() }
  $('t-po-tie-play')!.onclick = () => begin($('t-po-tie-play')!.dataset.slot)
  $('t-fi-go')!.onclick = () => { void submitFinals() }
  $('t-fi-cancel')!.onclick = () => { navBack(false) }
  $('t-resume-match')!.onclick = () => { void askForTheBoard(resumeMatch) }

  $('t-follow')!.onclick = () => { if (activeTid) void openFollowCode(activeTid) }
  $('t-detail-menu')!.onclick = (ev) => {
    ev.stopPropagation()
    const pop = $('t-detail-menu-pop')
    if (pop) pop.classList.toggle('hidden')
  }
  document.addEventListener('click', () => hideMenu())
  $('t-menu-void')!.onclick = (ev) => { ev.stopPropagation(); void voidLiveMatch() }
  $('t-menu-finals')!.onclick = (ev) => { ev.stopPropagation(); changeFinals() }
  $('t-menu-retire')!.onclick = (ev) => { ev.stopPropagation(); retireEntrant() }
  $('t-retire-cancel')!.onclick = () => hideRetirePick()
  $('t-menu-cancel')!.onclick = (ev) => { ev.stopPropagation(); void cancelTournament() }
}
