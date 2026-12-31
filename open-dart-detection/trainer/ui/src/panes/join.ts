/**
 * "Add a player" (#join-pane): somebody new comes into the running Party 501. A tap on a name of this
 * board, or a new one typed, and they are in: the board says on which score (trainer/games/party501).
 * Opened from a player's card and from the question New game asks. LAN only, like every start.
*/
import { $ } from '../lib/dom'
import { st } from '../lib/state'
import { boardJson, boardPost, rosterPlayers } from '../lib/api'
import { closedName } from '../lib/player_status'
import { canJoin, joinedMsg, joinNote, joinOut, outWord } from '../lib/skip_player'
import { OUTS } from '../lib/setup_schema'
import { radio } from '../lib/opt_controls'
import type { GameView, RosterEntry } from '../lib/types'
import { isHostedSession } from '../lib/online/hosted_player'
import { handleAddPlayer } from '../app/visits_sheet'
import { handleGamePlayers } from '../app/game_players'
import { hideScreen, showScreen } from '../app/panes'
import { renderView } from '../app/render'
import { startWithAnswers } from './sharing'
import { ownPartyRules, partyHandicapOn, rememberJoined } from './play'
import { validPlayer } from './users'

type Joined = GameView & { joined?: string; start?: number }

const same = (a: string, b: string): boolean => a.trim().toLowerCase() === b.trim().toLowerCase()
const playing = (): string[] => (st.VIEW?.state?.players as string[] | undefined) || []

/** The finish tapped on this screen; null: everybody comes in with their own.*/
let finish: boolean | null = null
let roster: RosterEntry[] = []
/** Every player has their own finish: the screen says which one a name gets.*/
let handicap = false
const outOf = (name: string): boolean => joinOut(st.VIEW?.state, name ? ownPartyRules(name).double_out : undefined, finish)

/** The running game takes somebody new, on this page.*/
export function joinOffered(): boolean {
  return canJoin(st.VIEW?.state, !!st.VIEW?.online?.bound, !isHostedSession())
}

function say(text: string): void { $('join-msg').textContent = text }
function paintFinish(): void {
  $('join-out').classList.toggle('hidden', !handicap)
  if (!handicap) return
  const box = $('join-out-keys')
  box.innerHTML = radio('Their usual', 'data-out=""', finish === null)
    + OUTS.map((o) => radio(o.label, 'data-out="' + o.v + '"', finish !== null && finish === (o.v === 'double'))).join('')
  for (const b of box.querySelectorAll<HTMLElement>('[data-out]')) {
    b.onclick = () => { finish = b.dataset.out ? b.dataset.out === 'double' : null; paintFinish(); paintNames() }
  }
}
function busy(on: boolean): void {
  for (const b of document.querySelectorAll<HTMLButtonElement>('#join-names button, #join-go')) b.disabled = on
}

function paintNames(): void {
  const free = roster.filter((p) => !closedName(p) && !playing().some((n) => same(n, p.name)))
  $('join-names').replaceChildren(...free.map((p) => {
    const b = document.createElement('button')
    b.type = 'button'
    b.className = 'font-bold'
    b.textContent = p.name + (handicap ? ' · ' + outWord(outOf(p.name)) : '')      // a player name is user input
    b.onclick = () => { void join(p.name) }
    return b
  }))
  $('join-names').classList.toggle('hidden', !free.length)
}

export async function openJoin(): Promise<void> {
  if (!joinOffered()) return
  $('join-note').textContent = joinNote(Number(st.VIEW!.state!.join_on))
  ;($('join-name') as HTMLInputElement).value = ''
  $('join-names').replaceChildren()
  say('')
  finish = null
  handicap = partyHandicapOn()
  roster = []
  paintFinish()
  showScreen('join-pane')
  const got = await rosterPlayers()
  if (got) { roster = got; paintNames() }
  else say('The board did not answer. Type the name.')
}

async function join(name: string): Promise<void> {
  const before = playing().slice()
  const { double_in } = ownPartyRules(name)
  const double_out = handicap ? outOf(name) : undefined
  busy(true)
  say('')
  const out = await startWithAnswers<Joined>((canAsk) => boardPost('/game/join', {
    player: name, can_ask: canAsk, ...(double_out === undefined ? {} : { double_out }),
    ...(double_in === undefined ? {} : { double_in }) }))
  busy(false)
  if (!out) return                                      // Cancel on the question about sending
  if (!out.ok || !out.body) { say(out.detail ? String(out.detail) : 'The board did not answer. Try again.'); return }
  rememberJoined(name, before, double_out)
  hideScreen('join-pane')
  renderView(out.body)
  $('msg').textContent = joinedMsg(name, Number(out.body.start), double_out)
}

async function addTyped(): Promise<void> {
  const name = ($('join-name') as HTMLInputElement).value.trim()
  if (!validPlayer(name)) { say('Names need 3 letters or more.'); return }
  busy(true)
  const added = await boardJson('/roster', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ player: name }) })
  busy(false)
  if (!added.ok) { say(added.detail ? String(added.detail) : 'The board did not answer. Try again.'); return }
  await join(name)
}

export function init(): void {
  $('join-close').onclick = () => hideScreen('join-pane')
  $('join-go').onclick = () => { void addTyped() }
  $('join-name').addEventListener('keydown', (e: KeyboardEvent) => { if (e.key === 'Enter') void addTyped() })
  handleAddPlayer(() => { void openJoin() })
  handleGamePlayers({ addPlayer: () => { void openJoin() } })
}
