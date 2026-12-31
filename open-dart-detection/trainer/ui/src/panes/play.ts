/**
 * OCD Play home — persistent lineup, curated game shelf, compact options sheet.
 *
 * Never writes Trainer `dt_name` / `dt_last_game`. Returns via
 * `launchedFromView='play'` + views.showHome().
*/
import { $ } from '../lib/dom.ts'
import { boardJson, req, rosterPlayers } from '../lib/api.ts'
import { boardFetch } from '../lib/transport.ts'
import type { RosterEntry } from '../lib/types.ts'
import { closedName, signedIn, staysOffGlobal, type IdStatus } from '../lib/player_status.ts'
import { hideScreen, showScreen, hidePane } from '../app/panes.ts'
import { viewNavChanged } from '../app/pane_nav.ts'
import {
  getView, registerView, setLaunchedFromView, setView,
} from '../app/views.ts'
import { isHostedSession } from '../lib/online/hosted_player.ts'
import { boardPinForNudge } from './admins.ts'
import {
  buildPlayerRow, rememberColor, addPlayerNudgeHtml,
} from '../lib/roster_ui.ts'
import {
  PLAY_LINEUP_KEY, PLAY_LAST_KEY, PLAY_START_OPTS, withPlayOrigin,
  PRIMARY_SHELF, SECONDARY_SHELF, PARTY_SHELF, playOptsKey, playSeatsKey,
  playOptsRemembered, playOptsStored,
  parseLineup, serializeLineup, toggleLineup, rotateLineup, shuffleLineup,
  shelfTileUnavailable, shelfWhyText, type ShelfTile,
} from '../lib/play_lineup.ts'
import {
  teamsFromLineup, throwOrderFromTeams, swapPartners, randomTeams,
  canPairUp, formatNames, modesSupportTeams, withTeamsConfig, teamSideLabel, type Teams,
} from '../lib/play_teams.ts'
import { accentIn } from '../lib/colors.ts'
import { pairName } from '../lib/pair_cards.ts'
import {
  setupFor, allOpts, initialValues, shown, coerce, settle, shownChoices,
  recallSeats, rememberSeats, withSeatAnswer,
} from '../lib/setup_schema.ts'
import { loadStarterMode } from './settings.ts'
import type { ModeSetup, Opt, SeatMemory, SeatValues, Values, Ctx } from '../lib/setup_schema.ts'
import { validPlayer, openPlayerIdFor } from './users.ts'
import { calloutsOffered, openCallouts } from './callouts.ts'
import { openPartyTournament } from './tournaments.ts'
import { openGuestPane } from './guest.ts'
import { setIconLabel } from '../lib/icons.ts'
import { renewedLine } from '../lib/renew.ts'
import { startGame } from './setup.ts'
import { askAfterAdding } from './sharing.ts'
import { showHelp } from './help.ts'
import { MODE_DESC } from '../lib/labels.ts'
import { seatRows, segBtn } from '../lib/seat_rows.ts'
import { modeTip, RULES_FOOT } from '../lib/mode_tips.ts'
import { guardSecondTap } from '../lib/opt_controls.ts'
import { isThatGame, winnersStep, withJoined, withStep, type LastGame } from '../lib/rematch.ts'

let lineup: string[] = []
let roster: RosterEntry[] = []
let statuses: Record<string, IdStatus | null> = {}
let toastTimer: ReturnType<typeof setTimeout> | null = null

/** Teams of two — only meaningful with a number of checked players that pairs up.*/
let teamsMode = false
let teams: Teams | null = null

// options sheet state
let optsMode = ''
let optsSetup: ModeSetup = setupFor('')
let optsValues: Values = {}
/** Per-player answers of the options sheet (setup_schema seat options), remembered per mode.*/
let optsSeats: SeatValues = {}
/** Where Killer numbers were kept before they became a seat option: still read, never written.*/
const KILLER_NUMBERS_KEY = "ocd-play-killer-numbers"
let optsOpen = false

function ensureTeamsFromLineup(): void {
  if (!canPairUp(lineup.length)) {
    teamsMode = false
    teams = null
    return
  }
  if (teamsMode && teams) {
    // A pair stays while both are checked; new pairs are made when somebody is left without one.
    const set = new Set(lineup.map(n => n.toLowerCase()))
    const kept = teams.filter(pair => pair.every(n => set.has(n.toLowerCase())))
    if (2 * kept.length === lineup.length) {
      teams = kept
      return
    }
  }
  teams = teamsFromLineup(lineup)
  if (!teams) teamsMode = false
}

function paintTeamsUi(): void {
  const box = $('play-teams')
  if (!box) return
  ensureTeamsFromLineup()
  if (!canPairUp(lineup.length)) {
    box.classList.add('hidden')
    box.innerHTML = ''
    return
  }
  box.classList.remove('hidden')
  box.innerHTML = ''

  const seg = document.createElement('div')
  seg.className = 'play-teams-seg'
  seg.setAttribute('role', 'group')
  seg.setAttribute('aria-label', 'Play format')
  const names = formatNames(lineup.length)
  for (const [label, inTeams] of [[names.alone, false], [names.teams, true]] as const) {
    const on = teamsMode === inTeams
    const b = document.createElement('button')
    b.type = 'button'
    b.className = 'px-3 py-2 rounded-theme text-sm font-bold '
      + (on ? 'bg-accent text-accent-contrast' : 'bg-surface-2')
    b.textContent = label
    b.setAttribute('aria-pressed', on ? 'true' : 'false')
    b.onclick = () => {
      teamsMode = inTeams
      if (inTeams) teams = teamsFromLineup(lineup)
      paintTeamsUi()
      paintShelf()
      paintOptsIfOpen()
    }
    seg.appendChild(b)
  }
  box.appendChild(seg)

  if (!teamsMode || !teams) return

  const chips = document.createElement('div')
  chips.className = 'play-team-chips'
  teams.forEach((pair, side) => {
    const chip = document.createElement('div')
    chip.className = 'play-team-chip'
    // the colour its card has in the game: the first player's
    chip.style.borderColor = accentIn(teams!.map(t => t[0]), side)
    const lab = document.createElement('div')
    lab.className = 'play-team-chip-lab'
    lab.textContent = teamSideLabel(side)
    const names = document.createElement('div')
    names.className = 'play-team-chip-names'
    names.textContent = pairName(pair)
    chip.appendChild(lab)
    chip.appendChild(names)
    chips.appendChild(chip)
  })
  box.appendChild(chips)

  const actions = document.createElement('div')
  actions.className = 'play-teams-actions'
  const swap = document.createElement('button')
  swap.type = 'button'
  swap.className = 'px-2.5 py-1.5 rounded-theme bg-surface-2 text-sm font-bold'
  swap.textContent = '⇄ Swap partners'
  swap.onclick = () => {
    if (!teams) return
    teams = swapPartners(teams)
    paintTeamsUi()
  }
  const rand = document.createElement('button')
  rand.type = 'button'
  rand.className = 'px-2.5 py-1.5 rounded-theme bg-surface-2 text-sm font-bold'
  rand.textContent = '🎲 Random teams'
  rand.onclick = () => {
    teams = randomTeams(lineup)
    paintTeamsUi()
  }
  actions.appendChild(swap)
  actions.appendChild(rand)
  box.appendChild(actions)
}

function paintOptsIfOpen(): void {
  if (optsOpen) paintOpts()
}

function setMsg(text: string, err = false): void {
  const m = $('play-msg')
  if (!m) return
  m.textContent = text
  m.classList.toggle('text-danger-text', err)
  m.classList.toggle('text-accent-text', !err && !!text)
}

function flashToast(text: string): void {
  setMsg(text, true)
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    const m = $('play-msg')
    if (m && m.textContent === text) setMsg('')
  }, 2800)
}

function loadLineup(): void {
  lineup = parseLineup(localStorage.getItem(PLAY_LINEUP_KEY))
}

function saveLineup(): void {
  localStorage.setItem(PLAY_LINEUP_KEY, serializeLineup(lineup))
}

export function loadPlayLast(): LastGame | null {
  try {
    const raw = localStorage.getItem(PLAY_LAST_KEY)
    const g = raw ? JSON.parse(raw) : null
    return g && g.mode && Array.isArray(g.players) && g.players.length ? g : null
  } catch {
    return null
  }
}

function savePlayLast(mode: string, players: string[], cfg: Record<string, unknown>): void {
  localStorage.setItem(PLAY_LAST_KEY, JSON.stringify({ mode, players, cfg }))
}

/** Party 501 is set to let everybody have their own rules, as it is until somebody switches it off.*/
export const partyHandicapOn = (): boolean => readStored<Values>(playOptsKey('party501'))?.handicap !== false

/** The rules this player had last time, when Party 501 is set to let everybody have their own.*/
export function ownPartyRules(name: string): { start?: number; double_in?: boolean; double_out?: boolean } {
  const s = setupFor('party501')
  if (!partyHandicapOn()) return {}
  const [start, dIn, dOut] = ['start', 'double_in', 'double_out']
    .map((id) => recallSeats(readStored<SeatMemory>(playSeatsKey('party501')), s, [name])[id]?.[0])
  return { ...(start === undefined ? {} : { start: Number(start) }),
           ...(dIn === undefined ? {} : { double_in: dIn === 'on' }),
           ...(dOut === undefined ? {} : { double_out: dOut === 'on' }) }
}

/** Was this stored game set to let everybody start on their own score? Never in teams, in legs or ranked.*/
export function hadHandicap(g: LastGame): boolean {
  if (!['party501', 'x01'].includes(g.mode) || g.cfg?.teams) return false
  const kept = playOptsRemembered(g.mode, readStored<Values>(playOptsKey(g.mode)))
  return (kept.handicap ?? allOpts(setupFor(g.mode)).find((o) => o.id === 'handicap')?.def) === true
}

/** The winner of the stored game starts the next one a step higher, or as before again. Play again,
 *  the repeat key and the game's options all read it from here.*/
export function rememberStep(winner: string, on: boolean): void {
  const last = loadPlayLast()
  if (!last) return
  const next = withStep(last, winner, on)
  localStorage.setItem(PLAY_LAST_KEY, JSON.stringify(next))
  const key = playSeatsKey(last.mode)
  const step = winnersStep(last, winner)
  const start = step && (on ? step.to : last.up?.from)
  if (start) localStorage.setItem(key, JSON.stringify(withSeatAnswer(readStored<SeatMemory>(key), winner, 'start', start)))
}

/** Somebody joined the running game (`before`: the players it had): Play again, and the next game's
 *  list, have them too. `out`: the finish they got here, when every player has their own.*/
export function rememberJoined(name: string, before: string[], out?: boolean): void {
  const last = loadPlayLast()
  if (isThatGame(last, { mode: 'party501', players: before })) {
    localStorage.setItem(PLAY_LAST_KEY, JSON.stringify(withJoined(last, name,
      { ...ownPartyRules(name), ...(out === undefined ? {} : { double_out: out }) })))
  }
  loadLineup()
  if (lineup.some(n => n.toLowerCase() === name.toLowerCase())) return
  lineup = [...lineup, name]
  saveLineup()
}

function statsOnMap(): Record<string, boolean> {
  const m: Record<string, boolean> = {}
  for (const p of roster) m[(p.name || '').toLowerCase()] = !p.no_stats
  return m
}

async function fetchStatuses(players: RosterEntry[]): Promise<void> {
  const next: Record<string, IdStatus | null> = {}
  await Promise.all(players.map(async (p) => {
    const key = (p.name || '').toLowerCase()
    try {
      const out = await boardJson<IdStatus>('/identity/status?player=' + encodeURIComponent(p.name))
      next[key] = out.ok ? (out.body || null) : null
    } catch {
      next[key] = null
    }
  }))
  statuses = next
}

async function rosterPost(
  path: string,
  player: string,
  more: Record<string, unknown> = {},
): Promise<string | null> {
  try {
    const r = await boardFetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ player, ...more }),
    })
    return r.ok ? null : ('HTTP ' + r.status)
  } catch {
    return 'board not answering'
  }
}

function paintOrderControls(): void {
  const box = $('play-order-btns')
  if (!box) return
  box.classList.toggle('hidden', lineup.length < 2)
}

function paintLineup(): void {
  const box = $('play-lineup')
  if (!box) return
  box.innerHTML = ''
  paintOrderControls()
  paintTeamsUi()

  // Checked first (in throw order), then unchecked roster / guests.
  const checkedKeys = new Set(lineup.map(n => n.toLowerCase()))
  const byKey = new Map(roster.map(p => [(p.name || '').toLowerCase(), p]))

  const paintRow = (p: RosterEntry, order: number | null) => {
    const key = (p.name || '').toLowerCase()
    const status = statuses[key]
    const expiredGuest = closedName(status) || closedName(p)   // the one closed state
    const rowWrap = document.createElement('div')
    rowWrap.className = 'play-line-row flex items-stretch gap-2'

    const check = document.createElement('button')
    check.type = 'button'
    check.className = 'play-check shrink-0 rounded-theme font-bold text-sm '
      + (order != null ? 'bg-accent text-accent-contrast' : 'bg-surface-2 text-ink-muted')
    check.textContent = order != null ? String(order) : '○'
    check.setAttribute('aria-pressed', order != null ? 'true' : 'false')
    check.title = order != null ? 'Uncheck ' + p.name : 'Check ' + p.name
    check.disabled = expiredGuest && order == null
    check.onclick = () => {
      if (expiredGuest && order == null) {
        flashToast(p.guest ? 'Renew the guest pass before checking' : 'Scan a guest pass with their Player ID first')
        return
      }
      const r = toggleLineup(lineup, p.name)
      if (r.toast) { flashToast(r.toast); return }
      lineup = r.lineup
      saveLineup()
      paintLineup()
      setMsg('')
    }
    rowWrap.appendChild(check)

    const row = buildPlayerRow({
      player: p,
      status,
      showGlobal: false,
      showRemove: false,
      hosted: isHostedSession(),
      slot: order != null ? order - 1 : 0,
      onColor: async (color) => {
        const err = await rosterPost('/roster/color', p.name, { color })
        if (err) { setMsg('could not save color (' + err + ')', true); return }
        rememberColor(p.name, color)
        void refreshPlay()
      },
      onStats: async (enabled) => {
        const err = await rosterPost('/roster/stats', p.name, { enabled })
        if (err) setMsg('could not change Stats (' + err + ')', true)
        else setMsg(enabled
          ? (p.name + '\u2019s games are recorded in stats again')
          : (p.name + '\u2019s games stay off stats'))
        void refreshPlay()
      },
      onId: () => {
        void openPlayerIdFor(p.name, () => { void refreshPlay() })
      },
      onRenew: () => {
        // Renew is its own action: this row's Player ID, the same row renewed
        openGuestPane((display) => {
          const r = toggleLineup(lineup, display)
          if (!r.toast) { lineup = r.lineup; saveLineup() }
          void refreshPlay()
          setMsg(renewedLine(display))
        }, { renew: p.name })
      },
    })
    // Name tap also toggles check (Play uses checkbox as order pill).
    const nameBtn = row.querySelector('.roster-name') as HTMLButtonElement | null
    if (nameBtn) {
      nameBtn.onclick = () => check.click()
    }
    rowWrap.appendChild(row)
    box.appendChild(rowWrap)
  }

  for (let i = 0; i < lineup.length; i++) {
    const name = lineup[i]
    const key = name.toLowerCase()
    const p = byKey.get(key) || { name } as RosterEntry
    paintRow(p, i + 1)
  }
  for (const p of roster) {
    const key = (p.name || '').toLowerCase()
    if (checkedKeys.has(key)) continue
    paintRow(p, null)
  }
  paintShelf()
}

/** `said`: the sentences an earlier shelf already shows — said once, at the top of the games
 *  ("Check at least 1 player" stood under Games and again under Party).*/
function paintWhy(id: string, tiles: ShelfTile[], said: Set<string>): void {
  const el = $(id)
  if (!el) return
  const txt = shelfWhyText(tiles, lineup.length, teamsMode)
  const show = !!txt && !said.has(txt)
  el.textContent = show ? txt : ''
  el.classList.toggle('hidden', !show)
  if (txt) said.add(txt)
}

function paintShelf(): void {
  const primary = $('play-shelf-primary')
  const secondary = $('play-shelf-more')
  const party = $('play-shelf-party')
  const said = new Set<string>()
  if (primary) {
    primary.innerHTML = ''
    for (const t of PRIMARY_SHELF) primary.appendChild(shelfBtn(t))
  }
  paintWhy('play-shelf-primary-why', PRIMARY_SHELF, said)
  if (secondary) {
    secondary.innerHTML = ''
    for (const t of SECONDARY_SHELF) secondary.appendChild(shelfBtn(t))
  }
  paintWhy('play-shelf-more-why', SECONDARY_SHELF, said)
  if (party) {
    party.innerHTML = ''
    for (const t of PARTY_SHELF) party.appendChild(shelfBtn(t))
  }
  paintWhy('play-shelf-party-why', PARTY_SHELF, said)
}

function shelfBtn(t: ShelfTile): HTMLElement {
  const reason = shelfTileUnavailable(t, lineup.length, teamsMode)
  const wrap = document.createElement('div')
  wrap.className = 'play-tile' + (reason ? ' is-disabled' : '')
  const b = document.createElement('button')
  b.type = 'button'
  b.className = 'play-shelf-tile text-left'
  b.dataset.mode = t.mode
  if (reason) {
    b.setAttribute('aria-disabled', 'true')
    b.title = reason
  }
  const title = document.createElement('span')
  title.className = 'play-tn'
  title.textContent = t.label
  const desc = document.createElement('span')
  desc.className = 'play-td'
  desc.textContent = MODE_DESC[t.mode] || (t.instant ? 'tap to start' : 'options…')
  b.appendChild(title)
  b.appendChild(desc)
  b.onclick = () => { void onShelfTap(t) }
  const tip = modeTip(t.mode)
  if (tip) {   // hold for quick info; `?` still opens the full rules
    b.dataset.tip = tip
    b.dataset.tipTitle = t.label
    b.dataset.tipFoot = RULES_FOOT
  }
  const help = document.createElement('button')
  help.type = 'button'
  help.className = 'play-help'
  help.textContent = '?'
  help.setAttribute('aria-label', 'Rules: ' + t.label)
  help.onclick = (e: Event) => { e.stopPropagation(); showHelp(t.mode) }
  wrap.appendChild(b)
  wrap.appendChild(help)
  return wrap
}

async function onShelfTap(t: ShelfTile): Promise<void> {
  const reason = shelfTileUnavailable(t, lineup.length, teamsMode)
  if (reason) {
    flashToast(reason)
    return
  }
  if (t.opens === 'tournament') {
    openPartyTournament([...lineup], teamsMode && canPairUp(lineup.length))
    return
  }
  if (t.instant) {
    // Instant tiles are never 2v2 (X01 & Cricket only).
    const cfg: Record<string, unknown> = { players: [...lineup] }
    await launchPlay(t.mode, [...lineup], cfg)
    return
  }
  openOpts(t.mode)
}

function readStored<T extends object>(key: string): T | null {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return null
    const v = JSON.parse(raw)
    return v && typeof v === 'object' ? v as T : null
  } catch {
    return null
  }
}

/** Play's per-player answers for a mode. Killer numbers chosen earlier were kept under
 * their own key; they still open the picker. Play's memory only — never the Trainer's.*/
function readStoredSeats(mode: string): SeatValues {
  const seats = recallSeats(readStored<SeatMemory>(playSeatsKey(mode)), optsSetup, lineup)
  if (mode === 'killer' && !Array.isArray(seats.number)) {
    const old = readStored<unknown[]>(KILLER_NUMBERS_KEY)
    if (Array.isArray(old)) seats.number = old.map(Number)
  }
  return seats
}

function openOpts(mode: string): void {
  optsMode = mode
  optsSetup = setupFor(mode)
  // What Play last chose for this mode. Who throws first in a ranked match opens on the Settings
  // answer, as everywhere else.
  optsValues = initialValues(optsSetup, () => null, {
    ...playOptsRemembered(mode, readStored<Values>(playOptsKey(mode))), starter: loadStarterMode(),
  })
  optsSeats = readStoredSeats(mode)
  optsOpen = true
  paintOpts()
  showScreen('play-opts-pane')
  viewNavChanged()
}

function usingTeamsForOpts(): boolean {
  return teamsMode && !!teams && modesSupportTeams(optsMode, lineup.length)
}

function closeOpts(): void {
  if (!optsOpen) return
  hideScreen('play-opts-pane')
  optsOpen = false
  viewNavChanged()
}

function optsCtx(): Ctx {
  // the one rule for who is signed in: a live guest or household pass counts like the board's own ID
  const hasId = (p: string) => signedIn(statuses[p.toLowerCase()])
  const statsOn = statsOnMap()
  const signed = lineup.length > 0 && lineup.every(hasId)
  return {
    n: lineup.length,
    values: optsValues,
    signedIn: signed,
    teams: usingTeamsForOpts(),
    statsOff: lineup.find(p => statsOn[p.toLowerCase()] === false),
    missingId: lineup.find(p => !hasId(p)),
    offGlobal: lineup.find(p => staysOffGlobal(statuses[p.toLowerCase()])),
    seats: optsSeats,
  }
}

function paintOpts(): void {
  const title = $('play-opts-title')
  if (title) {
    const tile = [...PRIMARY_SHELF, ...SECONDARY_SHELF, ...PARTY_SHELF].find(t => t.mode === optsMode)
    title.textContent = tile?.label || optsMode
  }
  const body = $('play-opts-body')
  if (!body) return
  guardSecondTap(body)
  body.innerHTML = ''
  // A choice the screen no longer offers (2v2 Cut-throat) falls back to its default.
  optsValues = settle(optsSetup, optsCtx())
  const c = optsCtx()

  const paintOpt = (o: Opt) => {
    const wrap = document.createElement('div')
    wrap.className = 'flex flex-col gap-1'
    wrap.dataset.opt = o.id
    const lab = document.createElement('div')
    lab.className = 'text-sm text-ink-muted'
    lab.textContent = o.label + (o.unit ? ' (' + o.unit + ')' : '')
    wrap.appendChild(lab)

    // Locked: shown off, with its note as the one-line why.
    const enabled = !o.enabled || o.enabled(c)
    if (o.kind === 'seg') {
      const row = document.createElement('div')
      row.className = 'flex flex-wrap gap-2'
      for (const ch of shownChoices(o, c)) {
        const b = segBtn(ch.label, String(optsValues[o.id]) === String(ch.v))
        b.disabled = !enabled
        b.onclick = () => {
          optsValues[o.id] = coerce(o, ch.v)
          paintOpts()
        }
        row.appendChild(b)
      }
      wrap.appendChild(row)
    } else if (o.kind === 'toggle') {
      const b = document.createElement('button')
      b.type = 'button'
      const on = enabled && optsValues[o.id] === true
      // Recommended: the sheet's one accent OUTLINE. A filled key means On here.
      const why = enabled && !on && o.promote ? o.promote(c) : ''
      b.className = 'min-h-[44px] px-3 rounded-theme text-sm font-bold self-start '
        + (on ? 'bg-accent text-accent-contrast' : 'bg-surface-2' + (why ? ' border-2 border-accent' : ''))
      b.textContent = on ? 'On' : 'Off'
      b.setAttribute('aria-pressed', on ? 'true' : 'false')
      b.disabled = !enabled
      b.onclick = () => {
        if (!on && o.turnOn) Object.assign(optsValues, o.turnOn(optsValues))
        optsValues[o.id] = !on
        paintOpts()
      }
      if (why) {
        const n = document.createElement('div')
        n.className = 'text-xs text-ink-muted'
        n.dataset.promote = o.id
        n.textContent = why
        wrap.appendChild(n)
      }
      wrap.appendChild(b)
    } else if (o.kind === 'step') {
      const row = document.createElement('div')
      row.className = 'flex items-center gap-2'
      const minus = document.createElement('button')
      minus.type = 'button'
      minus.className = 'min-h-[44px] min-w-[44px] px-3 rounded-theme bg-surface-2 font-bold'
      minus.textContent = '−'
      minus.disabled = !enabled
      const val = document.createElement('span')
      val.className = 'font-bold min-w-[2rem] text-center'
      val.textContent = String(optsValues[o.id])
      const plus = document.createElement('button')
      plus.type = 'button'
      plus.className = 'min-h-[44px] min-w-[44px] px-3 rounded-theme bg-surface-2 font-bold'
      plus.textContent = '+'
      plus.disabled = !enabled
      minus.onclick = () => {
        optsValues[o.id] = coerce(o, Number(optsValues[o.id]) - 1)
        paintOpts()
      }
      plus.onclick = () => {
        optsValues[o.id] = coerce(o, Number(optsValues[o.id]) + 1)
        paintOpts()
      }
      row.appendChild(minus)
      row.appendChild(val)
      row.appendChild(plus)
      wrap.appendChild(row)
    } else if (o.kind === 'text') {
      const inp = document.createElement('input')
      inp.className = 'w-full min-h-[44px] px-3 rounded-theme bg-surface-2'
      inp.value = String(optsValues[o.id] ?? '')
      inp.placeholder = o.placeholder
      inp.disabled = !enabled
      inp.oninput = () => { optsValues[o.id] = inp.value }
      wrap.appendChild(inp)
    }
    const note = o.note ? o.note(c) : ''
    if (note) {
      const n = document.createElement('div')
      if (enabled) {
        n.className = 'text-xs text-ink-faint'
      } else {
        n.className = 'text-xs text-ink-muted'
        n.dataset.lockWhy = o.id
      }
      n.textContent = note
      wrap.appendChild(n)
    }
    body.appendChild(wrap)
  }

  if (usingTeamsForOpts() && teams) {
    const note = document.createElement('div')
    note.className = 'rounded-theme bg-surface-1 px-3 py-2 text-sm text-ink-muted'
    note.textContent = formatNames(lineup.length).teams + ' · ' + teams.map(pairName).join('  vs  ')
      + ' — shared score, partners take turns'
    body.appendChild(note)
  }

  for (const o of shown(allOpts(optsSetup), c)) paintOpt(o)

  const seats = seatRows(optsSetup, c, lineup, (id, row) => {
    optsSeats = { ...optsSeats, [id]: row }
    paintOpts()
  })
  if (seats) {
    seats.classList.add('mt-2', 'pt-3', 'border-t', 'border-surface-2')
    body.appendChild(seats)
  }

  if (calloutsOffered() && PARTY_SHELF.some(t => t.mode === optsMode)) body.appendChild(calloutsRow())
}

/** Under a party game's options: the way to the players' own sounds, which only these games play.*/
function calloutsRow(): HTMLElement {
  const row = document.createElement('div')
  row.className = 'flex flex-col gap-1 pt-3 border-t border-surface-2'
  const b = document.createElement('button')
  b.type = 'button'
  b.id = 'play-opts-callouts'
  b.className = 'inline-flex items-center gap-1.5 min-h-[44px] px-3 rounded-theme text-sm font-bold bg-surface-2 self-start'
  setIconLabel(b, 'mic', 'Record callouts')
  b.onclick = () => { void openCallouts(lineup) }
  const note = document.createElement('div')
  note.className = 'text-xs text-ink-faint'
  note.textContent = 'Each player’s own sound, played when it is their turn'
  row.append(b, note)
  return row
}

function buildOptsConfig(): { mode: string; cfg: Record<string, unknown> } | { error: string } {
  const c = optsCtx()
  localStorage.setItem(playOptsKey(optsMode), JSON.stringify(playOptsStored(optsMode, c.values)))
  const players = (usingTeamsForOpts() && teams)
    ? throwOrderFromTeams(teams)
    : [...lineup]
  const built = optsSetup.build(optsMode, players, c)
  if ('error' in built) return built
  if (optsSetup.seat.length) {
    const key = playSeatsKey(optsMode)
    localStorage.setItem(key, JSON.stringify(rememberSeats(readStored<SeatMemory>(key), optsSetup, c, lineup)))
  }
  if (usingTeamsForOpts() && teams) return { mode: built.mode, cfg: withTeamsConfig(built.cfg, teams) }
  return built
}

async function launchFromOpts(): Promise<void> {
  if (!lineup.length) { flashToast('Check at least 1 player above'); return }
  const built = buildOptsConfig()
  if ('error' in built) { setMsg(built.error, true); return }
  closeOpts()
  await launchPlay(built.mode, [...lineup], built.cfg)
}

async function launchPlay(
  mode: string,
  players: string[],
  cfg: Record<string, unknown>,
): Promise<void> {
  let launchPlayers = [...players]
  let launchCfg = { ...cfg }
  // Attach teams when the format is on and the mode supports it (opts path may
  // already have done this; shelf/instant and rematch still go through here).
  if (teamsMode && teams && modesSupportTeams(mode, launchPlayers.length) && !launchCfg.teams) {
    launchCfg = withTeamsConfig(launchCfg, teams)
  }
  // a pairs game is kept in its throwing order, as the board plays it
  if (launchCfg.teams && Array.isArray(launchCfg.players)) launchPlayers = launchCfg.players as string[]
  // Marks the game as Play's, so Trainer's home leaves it out of its quick cards.
  launchCfg = withPlayOrigin(launchCfg)
  setLaunchedFromView('play')
  localStorage.setItem('ocd-view', 'play')
  savePlayLast(mode, launchPlayers, launchCfg)
  // Hide Play before startGame paints the board (mirrors tournaments enter).
  hidePane('play-root')
  hidePane('tournaments-root')
  const start = $('start')
  if (start) start.style.display = 'none'
  const ok = await startGame(mode, launchPlayers, launchCfg, { ...PLAY_START_OPTS })
  if (!ok) {
    // Reveal Play again so the player can retry / pick another game.
    setView('play')
  }
}

/** Start this stored game through Play, in its own throwing order.*/
export async function rematchFromPlay(next: LastGame): Promise<void> {
  // It starts as it was stored, in teams or not, and the home it goes back to shows the same.
  teams = (next.cfg?.teams as Teams | undefined) || null
  teamsMode = !!teams
  if (Array.isArray(next.players) && next.players.length) {
    lineup = next.players.slice()
    saveLineup()
  }
  await launchPlay(next.mode, next.players, (next.cfg || {}) as Record<string, unknown>)
}

/** Land on Play home (caller abandons a live/finished game first when needed). `gone`: players who
 *  left the last game for good; they are not checked for the next one.*/
export function returnToPlayHome(gone: string[] = []): void {
  if (gone.length) {
    const away = new Set(gone.map(n => n.toLowerCase()))
    loadLineup()
    lineup = lineup.filter(n => !away.has(n.toLowerCase()))
    saveLineup()
  }
  setLaunchedFromView('play')
  hideScreen('summary-pane')
  setView('play')
  void refreshPlay()
}

export async function refreshPlay(): Promise<void> {
  if (isHostedSession()) return
  loadLineup()
  const players = await rosterPlayers()
  if (players) roster = players
  // Drop lineup names no longer on the board (except still show them if we have no roster).
  if (players) {
    const keys = new Set(players.map(p => (p.name || '').toLowerCase()))
    const kept = lineup.filter(n => keys.has(n.toLowerCase()))
    if (kept.length !== lineup.length) {
      lineup = kept
      saveLineup()
    }
  }
  await fetchStatuses(roster)
  paintLineup()
  paintShelf()
  // A game tapped before the board answered: who has a Player ID decides its Ranked row.
  paintOptsIfOpen()
}

function playDepth(): number {
  const root = $('play-root')
  if (!root || root.classList.contains('hidden')) return 0
  if (optsOpen) return 2
  return 1
}

function playBack(): boolean {
  const d = playDepth()
  if (d === 0) return false
  if (d === 2) { closeOpts(); return true }
  setView('trainer')
  return true
}

function onEnterPlay(): void {
  void refreshPlay()
}

export function init(): void {
  registerView('play', {
    depth: playDepth,
    back: playBack,
    onEnter: onEnterPlay,
  })

  // Heartbeat while Play is visible (same reason as tournaments / start).
  setInterval(() => {
    const root = $('play-root')
    if (!root || root.classList.contains('hidden')) return
    void req('/status')
  }, 3000)

  loadLineup()
  paintShelf()

  const rot = $('play-rotate')
  if (rot) rot.onclick = () => {
    lineup = rotateLineup(lineup)
    saveLineup()
    paintLineup()
  }
  const shuf = $('play-shuffle')
  if (shuf) shuf.onclick = () => {
    lineup = shuffleLineup(lineup)
    saveLineup()
    paintLineup()
  }
  const clr = $('play-clear')
  if (clr) clr.onclick = () => {
    lineup = []
    saveLineup()
    paintLineup()
  }

  const addGo = $('play-add-go')
  if (addGo) addGo.onclick = async () => {
    const inp = $('play-add') as HTMLInputElement | null
    const v = (inp?.value || '').trim()
    if (!validPlayer(v)) {
      setMsg('names need 3+ letters ("player" is reserved)', true)
      return
    }
    if (inp) inp.value = ''
    const added = await boardJson('/roster', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ player: v }) })
    // a name the board keeps for a Player ID (an old name) says so plainly
    if (!added.ok && added.status === 409 && added.detail) { setMsg(String(added.detail), true); return }
    if (!added.ok) { setMsg('could not add ' + v + ' (' + (added.status ? 'HTTP ' + added.status : 'board not answering') + ')', true); return }
    const r = toggleLineup(lineup, v)
    if (r.toast) flashToast(r.toast)
    else { lineup = r.lineup; saveLineup() }
    await askAfterAdding(added.body, v)
    const msg = $('play-msg')
    if (msg) msg.innerHTML = addPlayerNudgeHtml(v, await boardPinForNudge())
    void refreshPlay()
  }
  const addInp = $('play-add')
  if (addInp) addInp.addEventListener('keydown', (e: KeyboardEvent) => {
    if (e.key === 'Enter') ($('play-add-go') as HTMLButtonElement | null)?.click()
  })

  const guest = $('play-guest-go')
  if (guest) {
    guest.classList.toggle('hidden', isHostedSession())
    guest.onclick = () => {
      if (isHostedSession()) return
      openGuestPane((display) => {
        const r = toggleLineup(lineup, display)
        if (r.toast) flashToast(r.toast)
        else { lineup = r.lineup; saveLineup() }
        void refreshPlay()
        setMsg('✓ guest ' + display + ' added')
      })
    }
  }

  const own = $('play-callouts')
  if (own) {
    own.classList.toggle('hidden', !calloutsOffered())
    own.onclick = () => { void openCallouts(lineup) }
  }

  const moreBtn = $('play-more-toggle')
  const moreBox = $('play-more-wrap')
  if (moreBtn && moreBox) {
    moreBtn.onclick = () => {
      const open = moreBox.classList.toggle('hidden') === false
      moreBtn.setAttribute('aria-expanded', open ? 'true' : 'false')
      moreBtn.textContent = open ? 'Fewer games' : 'More games…'
    }
  }

  const optsCancel = $('play-opts-cancel')
  if (optsCancel) optsCancel.onclick = () => closeOpts()
  const optsCancelBar = $('play-opts-cancel-bar')
  if (optsCancelBar) optsCancelBar.onclick = () => closeOpts()
  const optsStart = $('play-opts-start')
  if (optsStart) optsStart.onclick = () => { void launchFromOpts() }

  // If restored view is Play, onEnter fires from setView; otherwise paint stub shelf.
  if (getView() === 'play') void refreshPlay()
}
