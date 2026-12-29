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
import { viewNavChanged } from '../app/pane_nav'
import { getView, registerView, setLaunchedFromView, setView } from '../app/views'
import { st } from '../lib/state'
import { zoomReset } from '../lib/board'
import { validPlayer } from './users'
import { startWithAnswers } from './sharing'
import { createRequest, openCreateForm } from './tournament_create'
import { openPlayoffs, playoffsRequest } from './tournament_playoffs'
import { forgetReady, poolListHtml, poolMatches, poolTableHtml, renderReady, showAllMatches, startKey } from './tournament_pool'
import { entrantName as nameOf, friendlyWhy, poolDoneText, poolMeta, type Slot } from '../lib/tournament_pool'
import { TOURNAMENT, formatLabel, legsLabel, rulesText, tournamentValues } from '../lib/tournament_setup'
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

type Screen = 'list' | 'create' | 'detail'

let screen: Screen = 'list'
let activeTid: string | null = null
/** Last full GET /tournament/{tid} payload — full re-render on every fetch.*/
let detail: any = null
/** Draw-order working copy (entrant_ids) before confirm.*/
let drawOrder: string[] = []
/** Create was opened from Play: Cancel goes back there.*/
let createFromPlay = false
/** The playoffs step of an open pool is on screen.*/
let choosingPlayoffs = false
/** An open pool's "+ Add player" is open.*/
let adding = false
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
let stripDismissedThisLeg = false

function setMsg(s: string): void {
  const el = $('t-msg')
  if (el) el.textContent = s
}

function entrantName(eid: string | null | undefined): string { return nameOf(detail, eid) }

const isPool = (): boolean => detail?.format === 'open_pool'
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
 *  the Trainer view), a new cup or a cup 2, its draw order or its playoffs 3; 0 whenever the
 *  view is not on screen.*/
function navDepth(): number {
  const root = $('tournaments-root')
  if (!root || root.classList.contains('hidden')) return 0
  if (screen === 'list') return 1
  if (screen === 'detail' && (choosingPlayoffs || !$('t-draw-block')?.classList.contains('hidden'))) return 3
  return 2
}

/** One step out (/): the draw order → Entrants, a new cup or a cup → the list, the list →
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
  if (d === 3) { drawOrder = []; choosingPlayoffs = false; renderDetail(); viewNavChanged(); return true }
  if (d === 1) { setView('trainer'); viewNavChanged(); return true }   // the list → Trainer
  drawOrder = []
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
  for (const id of ['t-screen-list', 't-screen-create', 't-screen-detail']) {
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
function openCreate(names: string[] = []): void {
  setMsg('')
  createFromPlay = names.length > 0
  showScreen('create')
  openCreateForm(names)
}

/** Play's Party Tournament: a new open pool with the checked players in it.*/
export function openPartyTournament(names: string[]): void {
  setView('tournaments')
  openCreate(names)
}

async function submitCreate(): Promise<void> {
  const made = createRequest()
  if ('error' in made) { setMsg(made.error); return }
  const go = $('t-create-go') as HTMLButtonElement
  go.disabled = true                                  // a second tap would make a second tournament
  const r = await send<{ tournament_id?: string }>('/tournament/new', made.body, 'creating…', 'create failed')
  go.disabled = false
  if (!r || !r.tournament_id) return
  createFromPlay = false
  await openTournament(r.tournament_id)
}

// --- detail --------------------------------------------------------------------
async function openTournament(tid: string): Promise<void> {
  if (activeTid !== tid) { choosingPlayoffs = false; adding = false; newRules = {}; forgetReady() }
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
  const cfg = detail.cfg || {}
  if (metaEl) {
    metaEl.textContent = [
      isPool() ? poolMeta(detail) : null,
      ...(isPool() ? [] : [formatLabel(detail.format || ''), rulesText(cfg.start, cfg.out), legsLabel(cfg.legs_to_win),
        cfg.final_legs_to_win ? 'final ' + legsLabel(cfg.final_legs_to_win) : null, cfg.handicap ? 'handicap' : null]),
      cfg.ranked ? 'ranked when both have an ID' : 'friendly',
      detail.cancelled ? 'deleted' : (detail.completed ? 'complete' : null),
    ].filter(Boolean).join(' · ')
  }

  const drawn = isPool() || detail.order != null       // an open pool has no draw
  const preDraw = !drawn
  const finished = !!(detail.completed || detail.cancelled)

  const entrantsBlock = $('t-entrants-block')
  const drawBlock = $('t-draw-block')
  const bracketBlock = $('t-bracket-block')
  const playoffsBlock = $('t-playoffs-block')
  const cancelBtn = $('t-menu-cancel')
  if (cancelBtn) cancelBtn.classList.toggle('hidden', finished)
  // the ⋯ menu offers Void / Retire only when they can apply
  $('t-menu-void')?.classList.toggle('hidden', !(detail.in_flight && detail.live_match))
  $('t-menu-retire')?.classList.toggle('hidden', !(detail.retirable && detail.retirable.length))
  const menuBtn = $('t-detail-menu')
  if (menuBtn) menuBtn.classList.toggle('hidden', finished)
  hideRetirePick()

  // Hide them all, then show the right stage
  for (const el of [entrantsBlock, drawBlock, bracketBlock, playoffsBlock]) {
    if (!el) continue
    el.classList.add('hidden')
    el.classList.remove('flex')
  }

  if (finished && preDraw) {
    // cancelled before draw — show read-only entrant list if any
    showEntrantsBlock()
    $('t-add')?.classList.add('hidden')
    $('t-goto-draw')?.classList.add('hidden')
  } else if (preDraw && screen === 'detail') {
    $('t-add')?.classList.remove('hidden')
    $('t-goto-draw')?.classList.remove('hidden')
    // default: entrants; draw block only after "Set draw order"
    if (drawOrder.length && Object.keys(detail.entrants || {}).length >= 2
        && drawOrder.every(id => detail.entrants[id])) {
      // stay on draw if we were editing order
      showDrawBlock()
    } else {
      showEntrantsBlock()
    }
  } else if (choosingPlayoffs && canPlayOff()) {
    playoffsBlock?.classList.remove('hidden')
    playoffsBlock?.classList.add('flex')
  } else if (drawn) {
    choosingPlayoffs = false
    showBracketBlock()
  }

}

function showEntrantsBlock(): void {
  drawOrder = []
  $('t-goto-draw')?.before($('t-add')!)
  paintAdd(false)
  const block = $('t-entrants-block')
  if (block) { block.classList.remove('hidden'); block.classList.add('flex') }
  const box = $('t-entrants')
  if (!box || !detail) return
  const entries = Object.entries(detail.entrants || {}) as [string, any][]
  if (!entries.length) {
    box.innerHTML = '<div class="text-ink-faint text-sm">no entrants yet</div>'
  } else {
    box.innerHTML = entries.map(([, e]) =>
      '<div class="rounded-theme bg-surface-2 px-3 py-2 text-sm flex justify-between">'
      + '<span>' + esc(e.name) + (e.retired ? ' <span class="text-danger-text">(retired)</span>' : '') + '</span>'
      + '</div>'
    ).join('')
  }
  const go = $('t-goto-draw') as HTMLButtonElement | null
  if (go) go.disabled = entries.length < 2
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

function beginDraw(): void {
  if (!detail) return
  const ids = Object.keys(detail.entrants || {})
  if (ids.length < 2) { setMsg('need at least 2 entrants'); return }
  drawOrder = ids.slice()
  showDrawBlock()
}

function showDrawBlock(): void {
  viewNavChanged()
  const entrantsBlock = $('t-entrants-block')
  if (entrantsBlock) { entrantsBlock.classList.add('hidden'); entrantsBlock.classList.remove('flex') }
  const block = $('t-draw-block')
  if (block) { block.classList.remove('hidden'); block.classList.add('flex') }
  renderDrawOrder()
}

function renderDrawOrder(): void {
  const box = $('t-draw-order')
  if (!box || !detail) return
  box.innerHTML = ''
  drawOrder.forEach((id, i) => {
    const row = document.createElement('div')
    row.className = 'flex items-center gap-2 rounded-theme bg-surface-2 px-2 py-1.5'
    row.innerHTML = '<span class="text-ink-faint w-6 text-center text-sm">' + (i + 1) + '</span>'
      + '<span class="flex-1 font-semibold truncate">' + esc(entrantName(id)) + '</span>'
      + '<button type="button" data-up class="w-9 h-9 rounded-theme bg-surface-3 text-sm" ' + (i === 0 ? 'disabled' : '') + '>↑</button>'
      + '<button type="button" data-dn class="w-9 h-9 rounded-theme bg-surface-3 text-sm" ' + (i === drawOrder.length - 1 ? 'disabled' : '') + '>↓</button>'
    const up = row.querySelector('[data-up]') as HTMLButtonElement
    const dn = row.querySelector('[data-dn]') as HTMLButtonElement
    up.onclick = () => {
      if (i <= 0) return
      ;[drawOrder[i - 1], drawOrder[i]] = [drawOrder[i], drawOrder[i - 1]]
      renderDrawOrder()
    }
    dn.onclick = () => {
      if (i >= drawOrder.length - 1) return
      ;[drawOrder[i], drawOrder[i + 1]] = [drawOrder[i + 1], drawOrder[i]]
      renderDrawOrder()
    }
    box.appendChild(row)
  })
}

function shuffleDraw(): void {
  for (let i = drawOrder.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[drawOrder[i], drawOrder[j]] = [drawOrder[j], drawOrder[i]]
  }
  renderDrawOrder()
}

async function confirmDraw(): Promise<void> {
  if (!activeTid || drawOrder.length < 2) return
  if (!await send(cupPath('/draw'), { order: drawOrder }, 'drawing…', 'draw failed')) return
  drawOrder = []
  await loadDetail(activeTid)
}

// --- an open pool's playoffs ------------------------------------------------------
/** Two players still in and nothing in flight: the pool can be closed.*/
function canPlayOff(): boolean {
  return inPool() && !!detail.engine && !detail.in_flight
    && (detail.standings || []).filter((r: any) => !r.left).length >= 2
}

function showPlayoffs(): void {
  if (!canPlayOff()) return
  choosingPlayoffs = true
  openPlayoffs(detail)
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

// --- bracket / table -----------------------------------------------------------
function showBracketBlock(): void {
  const block = $('t-bracket-block')
  if (block) { block.classList.remove('hidden'); block.classList.add('flex') }
  const slots: Slot[] = detail.playable_slots || []
  const pool = inPool()
  const matches = pool ? poolMatches(detail, slots) : slots
  renderReady(detail, pool && !detail.in_flight && slots.length > 0, showBracketBlock)
  renderNextUp(matches[0])
  renderBracket(matches)
  renderPoolBar(pool, slots.length)
  renderStandings()
}

/** The best match for whoever is ready, with the screen's one filled key.*/
function renderNextUp(next: Slot | undefined): void {
  const nextBox = $('t-next-up')
  const flightBox = $('t-in-flight')
  if (!detail || !nextBox || !flightBox) return

  const lm = detail.in_flight && detail.live_match
  flightBox.classList.toggle('hidden', !lm)
  nextBox.classList.toggle('hidden', !!lm || !next || !!(detail.completed || detail.cancelled))
  if (lm) {
    const names = (lm.players && lm.players.length)
      ? lm.players
      : (lm.entrants || []).map((id: string) => entrantName(id))
    const lab = $('t-in-flight-label')
    if (lab) lab.textContent = (names[0] || '?') + ' vs ' + (names[1] || '?') + ' · ' + legsLabel(lm.legs_to_win)
    return
  }
  if (!next) return
  $('t-next-label')!.textContent = entrantName(next.a) + ' vs ' + entrantName(next.b)
  $('t-next-sub')!.textContent = [ownRules(next.a), ownRules(next.b), legsLabel(next.legs_to_win), rankedLabel(next)]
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
  const waiting = Object.keys(detail.entrants || {}).length < 2
  const last = canPlayOff() && !open
  const go = $('t-pool-playoffs')!
  go.classList.toggle('hidden', !canPlayOff())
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

function renderBracket(matches: Slot[]): void {
  const box = $('t-bracket')
  if (!box || !detail) return
  const eng = detail.engine
  if (!eng) {
    box.innerHTML = '<div class="text-ink-faint text-sm">'
      + (isPool() ? 'Add two players to begin.' : 'no bracket yet') + '</div>'
    return
  }
  const fmt = eng.format || detail.format
  if (fmt === 'open_pool') {
    box.innerHTML = eng.playoffs ? renderPlayoffRounds(eng.playoffs)
      : (detail.in_flight || detail.cancelled ? '' : poolListHtml(detail, matches))
    return
  }
  if (fmt === 'single_elim') {
    box.innerHTML = renderSingleElim(eng)
  } else if (fmt === 'round_robin') {
    box.innerHTML = renderRoundRobin(eng)
  } else if (fmt === 'double_elim') {
    box.innerHTML = renderDoubleElim(eng)
  } else {
    box.innerHTML = '<pre class="text-xs text-ink-muted overflow-auto">'
      + esc(JSON.stringify(eng, null, 2)) + '</pre>'
  }
}

/** A pool's playoffs: a single elimination with a prefix on its keys, and the match for third.*/
function renderPlayoffRounds(po: any): string {
  if (!po.size) return ''
  const third = po.bronze
    ? '<div class="mb-2"><div class="text-xs text-ink-faint mb-1">3rd place</div>'
      + slotCard('po-bronze', po.bronze_pair[0], po.bronze_pair[1], po.results['po-bronze'], null) + '</div>'
    : ''
  return renderSingleElim(po, 'po-') + third
}

function renderSingleElim(eng: any, prefix = ''): string {
  const rounds: any[][] = eng.rounds || []
  const results = eng.results || {}
  const byes = new Set((eng.byes || []).map((b: any) => Array.isArray(b) ? b[0] : b))
  let html = ''
  // rounds[0] is the seed row; playable rounds are 1..n
  for (let r = 1; r < rounds.length; r++) {
    const nSlots = rounds[r].length
    html += '<div class="mb-2"><div class="text-xs text-ink-faint mb-1">Round ' + r
      + (r === rounds.length - 1 ? ' · Final' : '') + '</div>'
    for (let m = 0; m < nSlots; m++) {
      const sid = prefix + 'se-r' + r + '-m' + m
      const a = rounds[r - 1][2 * m]
      const b = rounds[r - 1][2 * m + 1]
      const res = results[sid]
      const isBye = byes.has(sid)
      html += slotCard(sid, a, b, res, isBye ? 'bye' : null)
    }
    html += '</div>'
  }
  return html || '<div class="text-ink-faint text-sm">empty bracket</div>'
}

function renderRoundRobin(eng: any): string {
  const schedule = eng.schedule || []
  const tb = eng.tb || []
  const results = eng.results || {}
  let html = '<div class="text-xs text-ink-faint mb-1">Schedule</div>'
  for (const row of schedule) {
    html += slotCard(row.slot_id, row.a, row.b, results[row.slot_id], null)
  }
  if (tb.length) {
    html += '<div class="text-xs text-accent-text mt-2 mb-1">Tie-break playoffs</div>'
    for (const row of tb) {
      html += slotCard(row.slot_id, row.a, row.b, results[row.slot_id], null)
    }
  }
  return html
}

function renderDoubleElim(eng: any): string {
  const seats = eng.seats || {}
  const results = eng.results || {}
  const byes = new Set((eng.byes || []).map((b: any) => Array.isArray(b) ? b[0] : b))
  const keys = Object.keys(seats).sort()
  let html = ''
  // group by prefix roughly
  const groups: Record<string, string[]> = {}
  for (const sid of keys) {
    const g = sid.startsWith('wb') ? 'Winners'
      : sid.startsWith('lb') ? 'Losers'
        : sid === 'gf' ? 'Grand final' : 'Other'
    ;(groups[g] = groups[g] || []).push(sid)
  }
  for (const g of ['Winners', 'Losers', 'Grand final', 'Other']) {
    const list = groups[g]
    if (!list || !list.length) continue
    html += '<div class="mb-2"><div class="text-xs text-ink-faint mb-1">' + g + '</div>'
    for (const sid of list) {
      const pair = seats[sid] || [null, null]
      html += slotCard(sid, pair[0], pair[1], results[sid], byes.has(sid) ? 'bye' : null)
    }
    html += '</div>'
  }
  return html || '<div class="text-ink-faint text-sm">empty bracket</div>'
}

function slotCard(sid: string, a: string | null, b: string | null, res: any, note: string | null): string {
  // No slot id on the card: it is the board's key, never a player's word
  if (note === 'bye') {
    // a bye has one player and no opponent — never "vs TBD" or "wins 0–0"
    const who = entrantName(a || b || (res && res.winner))
    return '<div class="rounded-theme bg-surface-1 px-3 py-2 mb-1.5">'
      + '<div class="flex justify-between text-sm font-semibold">'
      + '<span class="truncate">' + esc(who) + '</span>'
      + '<span class="text-ink-faint text-xs">bye</span></div></div>'
  }
  const an = entrantName(a)
  const bn = entrantName(b)
  let status = note || 'pending'
  let cls = 'bg-surface-2'
  if (res) {
    const legs = res.legs || []
    // 0–0 is a walkover: a played match always has a winner's leg
    status = (legs[0] || 0) === 0 && (legs[1] || 0) === 0
      ? entrantName(res.winner) + ' · walkover'
      : entrantName(res.winner) + ' wins ' + (legs[0] ?? '') + '–' + (legs[1] ?? '')
    cls = 'bg-surface-1 ring-1 ring-ok-active/50'
  } else if (a && b && !note) {
    status = 'ready'
    cls = 'bg-surface-2 ring-1 ring-info-active/40'
    // any match that is ready can be played now, not only the suggested one
    const open = !detail.in_flight && !detail.completed && !detail.cancelled
      && (detail.playable_slots || []).find((s: Slot) => s.slot_id === sid)
    if (open) {
      return '<div class="rounded-theme ' + cls + ' pl-3 pr-1.5 py-1.5 mb-1.5 flex items-center gap-2">'
        + '<span class="flex-1 min-w-0 break-words text-sm font-semibold">' + esc(an) + ' vs ' + esc(bn) + '</span>'
        + startKey(detail, open) + '</div>'
    }
  } else if (!a || !b) {
    status = note || 'waiting'
  }
  return '<div class="rounded-theme ' + cls + ' px-3 py-2 mb-1.5">'
    + '<div class="flex justify-between text-sm font-semibold">'
    + '<span class="truncate">' + esc(an) + '</span>'
    + '<span class="text-ink-faint px-1">vs</span>'
    + '<span class="truncate text-right">' + esc(bn) + '</span></div>'
    + '<div class="text-xs text-ink-muted mt-0.5 text-right">' + esc(status) + '</div></div>'
}

function renderStandings(): void {
  const box = $('t-standings')
  if (!box || !detail) return
  const rows = detail.standings || (detail.engine && detail.engine.standings) || []
  if (!rows.length) {
    box.innerHTML = ''
    return
  }
  const complete = !!(detail.completed || (detail.engine && detail.engine.complete))
  const playedOff = isPool() && !!detail.engine?.playoffs?.size      // the figures are the pool's own
  let html = ''
  if (complete && rows.length) {
    // The winner gets a MOMENT, not a table row (after taking the
    // first-ever tournament and finding the page underwhelming about it).
    const w = rows[0]
    html += '<div class="rounded-theme bg-gradient-to-r from-accent/25 via-accent/10 '
      + 'to-transparent ring-1 ring-accent-text/50 px-4 py-3 mb-2 text-center">'
      + '<div class="text-3xl leading-none">🏆</div>'
      + '<div class="text-[1.6rem] font-extrabold text-accent-text mt-1">'
      + esc(entrantName(w.entrant)) + '</div>'
      + '<div class="text-xs text-accent-text/70 mt-0.5">tournament winner'
      + (w.wins != null ? ' · ' + (playedOff ? 'pool ' : '') + esc(w.wins) + 'W ' + esc(w.losses || 0) + 'L' : '') + '</div></div>'
  }
  html += '<div class="text-xs text-ink-faint mb-1">Standings'
    + (playedOff ? ' · games of the pool' : '') + '</div>'
  if (isPool()) { box.innerHTML = html + poolTableHtml(detail, complete); return }
  for (const row of rows) {
    const isW = complete && row === rows[0]
    html += '<div class="flex gap-2 text-sm rounded-theme px-3 py-1.5 '
      + (isW ? 'bg-accent/10 ring-1 ring-accent-text/40' : 'bg-surface-1') + '">'
      + '<span class="text-ink-faint w-6">' + (isW ? '🏆' : '#' + esc(row.rank)) + '</span>'
      + '<span class="flex-1 font-semibold' + (isW ? ' text-accent-text' : '') + '">'
      + esc(entrantName(row.entrant)) + '</span>'
      + (row.wins != null
        ? '<span class="' + (isW ? 'text-accent-text/90' : 'text-ink-muted') + '">'
          + esc(row.wins) + 'W' + (row.losses != null ? ' ' + esc(row.losses) + 'L' : '') + '</span>'
        : '')
      + (row.note ? '<span class="text-accent-text text-xs">' + esc(row.note) + '</span>' : '')
      + '</div>'
  }
  box.innerHTML = html
}

// --- match start / resume ------------------------------------------------------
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
  }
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
      const legsTxt = Array.isArray(legs) ? (legs[0] + '–' + legs[1]) : '—'
      const first = live.legs_to_win != null ? ('first to ' + live.legs_to_win) : ''
      const names = (live.players || []).join(' vs ')
      if (stripText) {
        stripText.textContent = [names, 'legs ' + legsTxt, first]
          .filter(Boolean).join(' · ')
      }
    } else {
      strip.classList.add('hidden')
    }
    if (!live) {
      stripLegKey = null
      stripDismissedThisLeg = false
    }
  }

  // After tournament match ends, bounce back to the bracket (not the summary-only path).
  if (v && v.is_over && playingTid && !live) {
    const tid = playingTid
    playingTid = null
    stripLegKey = null
    stripDismissedThisLeg = false
    // Delay slightly so "See results" can still be used; user can also switch views.
    // Auto-return: re-open tournaments detail.
    setTimeout(() => {
      if (currentView() !== 'tournaments') {
        // keep trainer view for summary, but refresh is fine if they switch
      }
      setView('tournaments')
      void openTournament(tid)
    }, 600)
  }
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
  const who = ((lm.players && lm.players.length) ? lm.players
    : (lm.entrants || []).map((id: string) => entrantName(id))).join(' vs ')
  if (!confirm('Void the match ' + who + '?\n\nIt is played again from the start. The board game is abandoned.')) return
  const r = await req('/tournament/' + encodeURIComponent(activeTid) + '/match/void', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ match_id: mid }),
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
    ? 'Who is leaving? Their results stay. + Add player brings them back.'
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

async function retireOne(eid: string): Promise<void> {
  if (!activeTid || !detail) return
  const name = entrantName(eid)
  if (!confirm('Retire ' + name + '? ' + (inPool() ? 'Their results stay, and they get no more matches.'
    : 'Their remaining matches become walkovers.'))) return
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
  await loadDetail(activeTid)
  setMsg(name + ' retired')            // after the reload, which clears the line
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

  $('t-new-btn')!.onclick = () => openCreate()
  $('t-create-go')!.onclick = () => { void submitCreate() }

  $('t-create-cancel')!.onclick = () => { if (createFromPlay) leaveToPlay(); else void loadList() }
  $('t-detail-back')!.onclick = () => { navBack(false) }

  $('t-entrant-add')!.onclick = () => { void addEntrant() }
  $('t-entrant-name')!.addEventListener('keydown', (ev: KeyboardEvent) => {
    if (ev.key === 'Enter') { ev.preventDefault(); void addEntrant() }
  })
  $('t-goto-draw')!.onclick = () => beginDraw()
  $('t-draw-shuffle')!.onclick = () => shuffleDraw()
  $('t-draw-confirm')!.onclick = () => { void confirmDraw() }
  $('t-start-match')!.onclick = () => { void startMatch($('t-start-match')!.dataset.slot) }
  $('t-bracket')!.addEventListener('click', (ev: MouseEvent) => {
    const b = (ev.target as HTMLElement).closest('button')
    if (b?.dataset.start) void startMatch(b.dataset.start)
    else if (b?.id === 't-pool-all') { showAllMatches(); showBracketBlock() }
  })
  $('t-pool-add')!.onclick = () => { adding = !adding; showBracketBlock() }
  $('t-pool-playoffs')!.onclick = () => showPlayoffs()
  $('t-po-go')!.onclick = () => { void submitPlayoffs() }
  $('t-resume-match')!.onclick = () => { void resumeMatch() }

  $('t-detail-menu')!.onclick = (ev) => {
    ev.stopPropagation()
    const pop = $('t-detail-menu-pop')
    if (pop) pop.classList.toggle('hidden')
  }
  document.addEventListener('click', () => hideMenu())
  $('t-menu-void')!.onclick = (ev) => { ev.stopPropagation(); void voidLiveMatch() }
  $('t-menu-retire')!.onclick = (ev) => { ev.stopPropagation(); retireEntrant() }
  $('t-retire-cancel')!.onclick = () => hideRetirePick()
  $('t-menu-cancel')!.onclick = (ev) => { ev.stopPropagation(); void cancelTournament() }
}
