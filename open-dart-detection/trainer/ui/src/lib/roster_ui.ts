/**
 * Shared player-row helpers for `#user-pane` and (later) Play.
 *
 * Pure helpers (badge copy, Stats/Global coupling, Residents/Guests) are unit-
 * tested; DOM builders reuse setup's color popover pattern (PICKER_COLORS).
*/
import { PICKER_COLORS, accent, normName } from './colors.ts'
import { markGuestClock } from './guest_clock.ts'
import { st } from './state.ts'
import type { RosterEntry } from './types.ts'
import { closedName, guestLeft, type IdStatus } from './player_status.ts'
import { rescanAppLine, rescanKeyLine } from './rescan_key.ts'
import { explainerHtml } from './id_nudge.ts'
import { BACKUP_LABEL, PASS_GLOBAL, addedLine, needsBackup } from './board_id.ts'

export const GLOBAL_NEEDS_STATS = 'Turn Stats on to post to Global'

export type RosterIdKind = 'id_ok' | 'backup' | 'guest_live' | 'guest_ended' | 'closed' | 'save_id'

/** The closed row's words: the name is a Player ID's, and it plays again with it.*/
export const CLOSED_LABEL = '🔒 needs their ID'

export type RosterIdBadge = {
  kind: RosterIdKind
  label: string
  renew: boolean
}


/** ID badge copy for a roster / identity status row.*/
export function rosterIdBadge(s: {
  claimed?: boolean
  guest?: boolean
  household?: boolean
  locked?: boolean
  closed?: boolean
  exp?: number | null
  made_here?: boolean
  backed_up?: boolean
} | null | undefined): RosterIdBadge {
  // a board-made ID whose words are not written down yet: it lives only on this board
  if (needsBackup(s as IdStatus)) return { kind: 'backup', label: BACKUP_LABEL, renew: false }
  if (s?.claimed || (s?.household && !s.locked)) return { kind: 'id_ok', label: 'ID ✓', renew: false }
  if (s?.guest) {
    if (s.locked) return { kind: 'guest_ended', label: '🔒 guest ended', renew: true }
    return { kind: 'guest_live', label: '🔑 ' + guestLeft(s.exp), renew: false }
  }
  // one closed state: locked like an ended guest, and Renew opens a guest pass
  if (s?.closed) return { kind: 'closed', label: CLOSED_LABEL, renew: true }
  return { kind: 'save_id', label: 'Save ID', renew: false }
}

export type StatsGlobalState = {
  statsOn: boolean
  statsLabel: string
  globalOn: boolean
  globalLabel: string
  globalMuted: boolean
  globalTitle: string
  /** turning Global on is a question to the player (lib/sharing), not a switch*/
  globalAsks: boolean
}

/** Global needs a Player ID: a name-only player's runs stay on
 *  this board, its Board and its Groups, so the switch would do nothing for them.*/
export const GLOBAL_NEEDS_ID = 'Global needs a Player ID'

/** Nothing of a player who did not say yes leaves the board (lib/sharing), so nothing of theirs
 *  can reach Global.*/
export const GLOBAL_NEEDS_SENDING = 'These games stay on this board. Global needs a yes to sending them (Settings)'

/** Stats ↔ Global coupling: Global is muted while Stats is OFF, for a player without an ID, and
 *  for one whose games stay on this board. It is on only after the player's own yes.*/
export function statsGlobalState(flags: {
  no_stats?: boolean
  no_global?: boolean
  /** false: a name-only player (no key here, no live pass) — Global is not theirs to switch*/
  has_id?: boolean
  /** a guest or household pass; a board that sends no `global` keeps their games off Global */
  on_pass?: boolean
  /** the player's answer about sending (lib/sharing); absent = nobody is asked on this board */
  sharing?: string | null
  /** the player's answer about Global: 'yes', 'no', 'ask', or 'pass' (their phone pass can not reach
   *  it). Absent = a board that knows only the switch */
  global?: string | null
} = {}): StatsGlobalState {
  const statsOn = !flags.no_stats
  const staysHere = flags.sharing === 'no' || flags.sharing === 'ask'
  const noId = flags.has_id === false
  const onPass = !noId && (flags.global ? flags.global === 'pass' : !!flags.on_pass)
  const saidYes = flags.global ? flags.global === 'yes' : !flags.no_global
  const globalOn = saidYes && !noId && !onPass && !staysHere
  const globalMuted = !statsOn || noId || onPass || staysHere
  return {
    statsOn,
    statsLabel: statsOn ? 'Stats ON' : 'Stats OFF',
    globalOn,
    globalLabel: globalOn ? 'Global ON' : 'Global OFF',
    globalMuted,
    globalTitle: noId
      ? GLOBAL_NEEDS_ID
      : staysHere
      ? GLOBAL_NEEDS_SENDING
      : onPass
      ? PASS_GLOBAL
      : globalMuted
      ? GLOBAL_NEEDS_STATS
      : (globalOn
        ? 'Put this player\u2019s new scores on the Global board'
        : 'Keep this player\u2019s new scores off the Global board'),
    globalAsks: !globalOn && !globalMuted && !!flags.global,
  }
}

export type RosterGroupable = { guest?: boolean; name?: string }

export type RosterGroups<T extends RosterGroupable> = {
  residents: T[]
  guests: T[]
  hasGuests: boolean
}

/** Split board players (residents) from guest-pass rows; order preserved.*/
export function groupRosterPlayers<T extends RosterGroupable>(players: T[]): RosterGroups<T> {
  const residents: T[] = []
  const guests: T[] = []
  for (const p of players) {
    if (p.guest) guests.push(p)
    else residents.push(p)
  }
  return { residents, guests, hasGuests: guests.length > 0 }
}

/** The "?" beside Save ID: only where Save ID is offered — a player without an
 *  ID, never on the hosted page (which offers no Save ID).*/
export function idHelpOffered(badge: RosterIdBadge, hosted: boolean): boolean {
  return (badge.kind === 'save_id' || badge.kind === 'backup') && !hosted
}

export const ID_HELP_LABEL = 'What is a Player ID?'

/** Merge /roster row + optional /identity/status into one badge input.*/
export function resolveIdStatus(
  player: RosterEntry & { guest?: boolean; household?: boolean; locked?: boolean; exp?: number | null },
  status?: IdStatus | null,
): { claimed: boolean; guest: boolean; household: boolean; locked: boolean; closed: boolean;
     exp: number | null | undefined; made_here: boolean; backed_up: boolean; rescan_key: boolean;
     rescan_app: boolean } {
  return {
    claimed: !!(status?.claimed),
    made_here: !!(status?.made_here),
    backed_up: !!(status?.backed_up),
    guest: !!(status?.guest ?? player.guest),
    household: !!(status?.household ?? player.household),
    locked: !!(status?.locked ?? player.locked),
    closed: !!(status?.closed ?? player.closed),
    exp: status?.exp ?? (player.exp as number | null | undefined),
    rescan_key: !!(status?.rescan_key),
    rescan_app: !!(status?.rescan_app),
  }
}

export type PlayerRowHandlers = {
  onPick?: () => void
  onColor?: (color: string) => void | Promise<void>
  onStats?: (enabled: boolean) => void | Promise<void>
  onGlobal?: (show: boolean) => void | Promise<void>
  onId?: () => void
  onRenew?: () => void
  /** Not now on the legacy play-only line. The hosted page does not pass it.*/
  onDismissRescan?: () => void
  onRemove?: () => void
}

export type PlayerRowOpts = PlayerRowHandlers & {
  player: RosterEntry & { guest?: boolean; locked?: boolean; exp?: number | null }
  status?: IdStatus | null
  current?: boolean
  /** Trainer user-pane shows Global; Play lineup may omit it.*/
  showGlobal?: boolean
  showRemove?: boolean
  /** Hosted: no ID create/import.*/
  hosted?: boolean
  /** Players only: a Settings button that opens this player's Player ID screen.*/
  showSettings?: boolean
  /** Slot index for accent() when no picked color.*/
  slot?: number
}

function pillClass(on: boolean, muted = false): string {
  const base = 'roster-pill px-2.5 py-1 rounded-theme text-sm shrink-0 '
  if (muted) return base + 'roster-pill-muted bg-surface-1 text-ink-faint line-through'
  return base + (on ? 'bg-surface-3' : 'bg-surface-1 text-ink-faint line-through')
}

/** Fill a color popover with PICKER_COLORS + native custom input (setup pattern).*/
export function fillColorPopover(
  pop: HTMLElement,
  current: string,
  onPick: (color: string) => void,
): void {
  pop.innerHTML = ''
  pop.classList.add('su-cpop')
  const cur = (current || '').toLowerCase()
  for (const c of PICKER_COLORS) {
    const b = document.createElement('button')
    b.type = 'button'
    b.className = 'su-swatch' + (cur === c.toLowerCase() ? ' on' : '')
    b.setAttribute('aria-label', 'color ' + c + (cur === c.toLowerCase() ? ' (current)' : ''))
    b.style.background = c
    b.onclick = (ev) => { ev.stopPropagation(); onPick(c) }
    pop.appendChild(b)
  }
  const custom = document.createElement('input')
  custom.type = 'color'
  custom.value = cur || PICKER_COLORS[0]  // the palette's first color, never a raw hex here (test_theme)
  custom.className = 'su-swatch'
  custom.setAttribute('aria-label', 'any other color')
  custom.title = 'any other color'
  custom.onchange = () => onPick(custom.value)
  custom.onclick = (ev) => ev.stopPropagation()
  pop.appendChild(custom)
}

/**
 * One shared player row: color · name · ID badge · [Settings] · Stats · [Global] · ✕.
 * Name uses textContent (XSS-safe). Play reuses it without Settings, Global or remove.
*/
export function buildPlayerRow(opts: PlayerRowOpts): HTMLElement {
  const p = opts.player
  const id = resolveIdStatus(p, opts.status)
  const badge = rosterIdBadge(id)
  const hasId = id.claimed || ((id.guest || id.household) && !id.locked) || !!p.npub
  const onPass = !id.claimed && (id.guest || id.household) && !id.locked
  const sg = statsGlobalState({ no_stats: !!p.no_stats, no_global: !!p.no_global, has_id: hasId, on_pass: onPass,
                               sharing: p.sharing, global: p.global })
  const slot = opts.slot ?? 0
  const color = (p.color as string | undefined) || accent(p.name, slot)
  const dimmed = closedName(id)

  const row = document.createElement('div')
  // the current player is a selected ring on the same surface as the others, so the ID
  // chip stays its own control. A green fill swallowed ID ✓.
  // The row's parts are the list's columns: colour · name · ID state · its action ·
  // [Settings] · Stats · [Global] · [✕]. Inside a `.roster-grid` list each row is a subgrid of it,
  // so a column starts at one x on every row; anywhere else the row is a wrapping flex line.
  row.className = 'roster-row rounded-theme px-3 py-2 bg-surface-2'
    + (opts.current ? ' roster-row-current' : '')
    + (dimmed ? ' roster-row-dim' : '')
  row.dataset.name = p.name

  // color swatch + popover
  const swWrap = document.createElement('div')
  swWrap.className = 'roster-swatch-wrap relative shrink-0'
  const sw = document.createElement('button')
  sw.type = 'button'
  sw.className = 'roster-swatch hit-ext'
  sw.style.background = color
  sw.setAttribute('aria-label', 'color for ' + p.name)
  sw.title = 'Pick a color'
  const pop = document.createElement('div')
  pop.className = 'roster-cpop su-cpop absolute z-10 hidden'
  sw.onclick = (ev) => {
    ev.stopPropagation()
    const open = !pop.classList.contains('hidden')
    document.querySelectorAll('.roster-cpop').forEach(el => el.classList.add('hidden'))
    if (open) return
    fillColorPopover(pop, color, (c) => {
      pop.classList.add('hidden')
      sw.style.background = c
      void opts.onColor?.(c)
    })
    pop.classList.remove('hidden')
  }
  swWrap.appendChild(sw)
  swWrap.appendChild(pop)
  row.appendChild(swWrap)

  // name (pick as current in user-pane)
  const nameBtn = document.createElement('button')
  nameBtn.type = 'button'
  nameBtn.className = 'roster-name pick text-left text-base'
  nameBtn.textContent = p.name
  if (opts.onPick) nameBtn.onclick = () => opts.onPick!()
  row.appendChild(nameBtn)

  // Two columns for the ID, both present on every row so the columns after them never
  // move: the state (ID ✓ / Back up ID / Save ID / a pass / closed), then its one action — the "?"
  // beside Save ID or Back up ID, or Renew on a closed row. A row never has both, so they share a slot.
  const idCell = document.createElement('div')
  idCell.className = 'roster-idcell'
  row.appendChild(idCell)
  const actSlot = document.createElement('span')
  actSlot.className = 'roster-id-act'
  row.appendChild(actSlot)
  if (!(opts.hosted && (badge.kind === 'save_id' || badge.kind === 'id_ok' || badge.kind === 'backup'))) {
    if (badge.renew) {
      // a closed name's label opens its Player ID screen: the way back, and Free this name;
      // an ended guest's too (a lost phone is the same case)
      const toScreen = (badge.kind === 'closed' || badge.kind === 'guest_ended') && !!opts.onId && !opts.hosted
      const ended = document.createElement(toScreen ? 'button' : 'span')
      ended.className = 'text-sm text-ink-muted shrink-0' + (toScreen ? ' roster-closed-id' : '')
      if (toScreen) {
        (ended as HTMLButtonElement).type = 'button'
        ended.onclick = () => opts.onId!()
        markOpensIdScreen(ended, p.name)
      }
      ended.textContent = badge.label
      idCell.appendChild(ended)
      const renew = document.createElement('button')
      renew.type = 'button'
      renew.className = 'roster-renew px-2.5 py-1 rounded-theme bg-info-active text-sm shrink-0 text-info-contrast'
      renew.textContent = 'Renew'
      if (opts.onRenew) renew.onclick = () => opts.onRenew!()
      actSlot.appendChild(renew)
    } else {
      const idBtn = document.createElement('button')
      idBtn.type = 'button'
      idBtn.className = 'roster-id px-2.5 py-1 rounded-theme text-sm shrink-0 '
        + (badge.kind === 'id_ok' ? 'bg-ok-soft text-ok-text'
          : badge.kind === 'guest_live' ? 'bg-surface-3 text-ink-muted'
          : 'bg-info-active text-info-contrast')
      idBtn.textContent = badge.label
      if (badge.kind === 'guest_live' && id.exp) markGuestClock(idBtn, id.exp, '🔑 ')
      if (opts.onId) { idBtn.onclick = () => opts.onId!(); markOpensIdScreen(idBtn, p.name) }
      idCell.appendChild(idBtn)
    }
  }
  // "?" beside Save ID: the explainer, one tap, opened inside the row
  let idHelpBox: HTMLElement | null = null
  if (idHelpOffered(badge, !!opts.hosted)) {
    const help = document.createElement('button')
    help.type = 'button'
    help.className = 'roster-id-help w-8 h-8 rounded-theme bg-surface-3 text-sm font-bold shrink-0'
    help.textContent = '?'
    help.title = ID_HELP_LABEL
    help.setAttribute('aria-label', ID_HELP_LABEL)
    help.setAttribute('aria-expanded', 'false')
    idHelpBox = document.createElement('div')
    idHelpBox.className = 'roster-id-explainer hidden basis-full w-full text-sm text-ink-muted text-left px-1 pt-1'
    idHelpBox.innerHTML = explainerHtml()
    const box = idHelpBox
    help.onclick = (ev) => {
      ev.stopPropagation()
      const open = box.classList.toggle('hidden') === false
      help.setAttribute('aria-expanded', open ? 'true' : 'false')
    }
    actSlot.appendChild(help)
  }

  // Settings opens this player's Player ID screen, where My settings live.
  // Players only: Play's lineup and the hosted page do not offer it.
  if (opts.showSettings && opts.onId) {
    const settings = document.createElement('button')
    settings.type = 'button'
    settings.className = 'roster-settings shrink-0'
    settings.textContent = 'Settings'
    settings.setAttribute('aria-label', 'Settings for ' + p.name)
    settings.title = 'Settings for ' + p.name
    settings.onclick = () => opts.onId!()
    row.appendChild(settings)
  }

  // Stats toggle
  const statsBtn = document.createElement('button')
  statsBtn.type = 'button'
  statsBtn.className = pillClass(sg.statsOn) + ' roster-stats'
  statsBtn.setAttribute('aria-pressed', sg.statsOn ? 'true' : 'false')
  statsBtn.title = sg.statsOn
    ? 'Record this player\u2019s games in stats'
    : 'Play off the record — no stats for this player'
  statsBtn.textContent = sg.statsLabel
  statsBtn.onclick = () => { void opts.onStats?.(!sg.statsOn) }
  row.appendChild(statsBtn)

  // Global (users only; muted when Stats OFF)
  if (opts.showGlobal !== false) {
    const globBtn = document.createElement('button')
    globBtn.type = 'button'
    globBtn.className = pillClass(sg.globalOn, sg.globalMuted) + ' roster-global'
    globBtn.setAttribute('aria-pressed', sg.globalOn ? 'true' : 'false')
    globBtn.title = sg.globalTitle
    globBtn.textContent = sg.globalLabel
    if (sg.globalMuted) {
      globBtn.disabled = true
      globBtn.setAttribute('aria-disabled', 'true')
    } else {
      globBtn.onclick = () => { void opts.onGlobal?.(!sg.globalOn) }
    }
    row.appendChild(globBtn)
  }

  // remove
  if (opts.showRemove !== false) {
    const rm = document.createElement('button')
    rm.type = 'button'
    rm.className = 'roster-rm px-3 py-1 rounded-theme bg-danger-soft text-sm shrink-0'
    rm.textContent = '✕'
    if (opts.onRemove) rm.onclick = () => opts.onRemove!()
    row.appendChild(rm)
  }
  if (idHelpBox) row.appendChild(idHelpBox)

  if (id.rescan_key) {
    const note = document.createElement('p')
    note.className = 'roster-rescan-key basis-full w-full text-sm text-ink-muted text-left px-1 pt-1'
    note.textContent = rescanKeyLine(p.name)
    row.appendChild(note)
  }
  if (id.rescan_app && !opts.hosted) {
    const note = document.createElement('div')
    note.className = 'roster-rescan-app basis-full w-full text-sm text-ink-muted text-left px-1 pt-1'
    note.appendChild(document.createTextNode(rescanAppLine(p.name)))
    const renew = document.createElement('button')
    renew.type = 'button'
    renew.className = 'roster-renew px-2.5 py-1 rounded-theme bg-info-active text-sm shrink-0 text-info-contrast'
    renew.textContent = 'Renew'
    if (opts.onRenew) renew.onclick = () => opts.onRenew!()
    const later = document.createElement('button')
    later.type = 'button'
    later.className = 'roster-rescan-dismiss px-2.5 py-1 rounded-theme bg-surface-3 text-sm shrink-0'
    later.textContent = 'Not now'
    if (opts.onDismissRescan) later.onclick = () => opts.onDismissRescan!()
    note.appendChild(document.createTextNode(' '))
    note.appendChild(renew)
    note.appendChild(document.createTextNode(' '))
    note.appendChild(later)
    row.appendChild(note)
  }

  return row
}

/** Section heading for Residents / Guests lists.*/
export function rosterSectionHeading(label: string): HTMLElement {
  const h = document.createElement('div')
  h.className = 'roster-section text-xs font-semibold uppercase tracking-wide text-ink-muted px-1 pt-2'
  h.textContent = label
  return h
}

type RosterRowPlayer = RosterEntry & { guest?: boolean; locked?: boolean; exp?: number | null }

/**
 * Append grouped rows into `box`. Callers supply per-row opts via `makeOpts`.
*/
export function appendGroupedRows(
  box: HTMLElement,
  players: RosterRowPlayer[],
  statuses: Array<IdStatus | null | undefined>,
  makeOpts: (
    player: RosterRowPlayer,
    status: IdStatus | null | undefined,
    index: number,
  ) => Omit<PlayerRowOpts, 'player' | 'status'>,
): void {
  type Indexed = RosterRowPlayer & { __i: number }
  const indexed: Indexed[] = players.map((p, i) => Object.assign({}, p, { __i: i }))
  const { residents, guests, hasGuests } = groupRosterPlayers(indexed)

  const paint = (list: Indexed[], heading: string | null) => {
    if (heading && list.length) box.appendChild(rosterSectionHeading(heading))
    for (const row of list) {
      const i = row.__i
      const status = statuses[i]
      const player: RosterRowPlayer = { ...row }
      delete (player as { __i?: number }).__i
      const opts = makeOpts(player, status, i)
      box.appendChild(buildPlayerRow({ ...opts, player, status }))
    }
  }

  if (hasGuests) {
    paint(residents, 'Board players')
    paint(guests, 'Guests')
  } else {
    paint(residents, null)
  }
}

/** Amber "Stats off" chip mark — show when the active Trainer player has no_stats.*/
export function paintStatsOffBadge(el: HTMLElement | null, noStats: boolean): void {
  if (!el) return
  if (noStats) {
    el.textContent = 'Stats off'
    el.classList.remove('hidden')
  } else {
    el.textContent = ''
    el.classList.add('hidden')
  }
}

/** After a successful /roster/color POST, keep the in-memory map in sync.*/
export function rememberColor(name: string, color: string): void {
  st.PLAYER_COLORS[normName(name)] = color.toLowerCase()
}

/** Escaped nudge after Add — callers that put HTML in #user-msg. The old line asked the
 * player to tap Save ID to keep their stats portable; every player added now gets a Player ID, and the nudge is the backup.*/
export function addPlayerNudgeHtml(name: string, hasPin?: boolean | null): string {
  return addedLine(name, hasPin)
}

/** The way from Players to a player's own screen is the ID button beside the name, in every state:
 *  it carries a drawn chevron (`.roster-open-id`) and says where it
 *  goes. The name itself stays the quick pick: it makes that player the current one.*/
export function idScreenLabel(name: string, label: string): string {
  return String(label || '').trim() + ' — ' + String(name || '').trim() + '’s Player ID'
}
function markOpensIdScreen(el: HTMLElement, name: string): void {
  el.classList.add('roster-open-id')
  const label = idScreenLabel(name, el.textContent || '')
  el.setAttribute('aria-label', label)
  el.title = label
}
