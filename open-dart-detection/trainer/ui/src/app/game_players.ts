/**
 * "Players in this game" (#game-players-pane): everybody in the running Party 501 in one list, with the
 * key that lets them sit out or come back, a way in for somebody new, and the end of the game while the
 * others still play for the places. The same is on a player's card, for whoever knows to tap it.
 *
 * It stays open while the game goes on under it and is drawn again with every change; it closes with
 * the game. What the keys do is given to it, so nothing here starts or ends a game itself.
*/
import { $, esc } from '../lib/dom'
import { placeLabel, winText } from '../lib/labels'
import { canJoin, isSittingOut, sitOutKey } from '../lib/skip_player'
import { isHostedSession } from '../lib/online/hosted_player'
import { hideScreen, showScreen } from './panes'

const PANE = 'game-players-pane', SECOND_TAP_MS = 400
const act = {
  sitOut: (_seat: number, _sitting: boolean): void => {},
  addPlayer: (): void => {},
  seeResults: (): void => {},
}
export function handleGamePlayers(keys: Partial<typeof act>): void { Object.assign(act, keys) }

let lastV: any = null
let lastS: any = null                      // the state the cards were painted from
let tappedAt = 0

const bound = (): boolean => !!lastV?.online?.bound

function rowHtml(name: string, i: number): string {
  const s = lastS, p = s.per_player?.[i] || {}, key = sitOutKey(s, i, bound())
  const place = p.is_over ? placeLabel((s.standings || []).find((r: any) => r.player === name)?.rank) : ''
  const says = place || [p.score + ' left', isSittingOut(s, i) ? 'sitting out' : i === s.current ? 'to throw'
    : i === s.up_next ? 'next' : ''].filter(Boolean).join(' · ')
  return '<li><span class="gp-name">' + esc(name) + '</span><span class="gp-says">' + esc(says) + '</span>'
    + (key ? '<button type="button" data-seat="' + i + '" aria-label="' + esc(key.text + ': ' + name) + '">' + key.text + '</button>' : '')
    + '</li>'
}

function paint(): void {
  const list = $('game-players-list'), html = (lastS.players as string[]).map(rowHtml).join('')
  if (list.dataset.html !== html) { list.innerHTML = html; list.dataset.html = html }
  $('game-players-add').classList.toggle('hidden', !canJoin(lastS, bound(), !isHostedSession()))
  const won = lastS.playing_for ? winText(lastS) : ''
  $('game-players-end').classList.toggle('hidden', !won)
  $('game-players-won').textContent = won
}

const inGame = (): boolean => !!lastS && Array.isArray(lastS.can_sit_out) && !lastS.is_over && !bound()

/** Called on every render, after the cards are painted from `s`.*/
export function syncGamePlayers(v: any, s: any): void {
  lastV = v
  lastS = s
  if ($(PANE).classList.contains('hidden')) return
  if (inGame()) paint()
  else hideScreen(PANE)
}

export function init(): void {
  $('game-players').onclick = () => { if (inGame()) { paint(); showScreen(PANE) } }
  $('game-players-close').onclick = () => hideScreen(PANE)
  $('game-players-list').addEventListener('click', (e) => {
    const key = (e.target as HTMLElement).closest<HTMLElement>('[data-seat]')
    // the key turns into its opposite under the finger: the second tap of two is not an answer
    if (!key || e.timeStamp - tappedAt < SECOND_TAP_MS) return
    tappedAt = e.timeStamp
    const seat = Number(key.dataset.seat)
    act.sitOut(seat, !isSittingOut(lastS, seat))
  })
  $('game-players-add').onclick = () => { hideScreen(PANE); act.addPlayer() }
  $('game-players-see').onclick = () => { hideScreen(PANE); act.seeResults() }
}
