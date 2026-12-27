/** The players' own callouts: record, listen, delete, one row per player.
 *
 * The board's page is plain http, and a browser gives such a page no microphone. The recording is
 * made on a small page the board serves over https (trainer/recorder.py): in a window beside this one,
 * in the board's app, or in the tablet's browser when the app is an older one. The sound waits on the board; while this
 * screen is open it picks the sound up, cuts it, levels it and saves it. LAN only.
*/
import { $ } from '../lib/dom'
import { boardJson, boardPost, rosterPlayers, type BoardResult } from '../lib/api'
import { base64, calloutWav, RATE } from '../lib/callout_sound'
import { type Callout, type CalloutRow, calloutRows, recorderPlace, recorderUrl } from '../lib/callouts'
import { setIconLabel, type IconName } from '../lib/icons'
import { isHostedSession } from '../lib/online/hosted_player'
import { hideScreen, showScreen } from '../app/panes'

type Listed = { callouts?: Callout[]; waiting?: string[] }
type CallerView = { mode?: string; volume?: number; voice_installed?: boolean }

const KEEP_OPEN_MS = 4 * 60_000          // the board shuts the window's door after ten quiet minutes
const LOOK_MS = 800
const DONE_BEFORE = 'dt_callout_recorded'

let lineup: readonly string[] = []
let roster: string[] = []
let callouts: Callout[] = []
let door: { port: number; key: string } | null = null
let volume = 0.8
let timers: ReturnType<typeof setInterval>[] = []
let looking = false
/** The recording that was asked for last. `left`: this page was covered since.*/
let asked: { win: Window | null; left: boolean } | null = null
/** One player for the whole screen. The board's app starts a sound only on a tap; a tap on Record counts
 * for this player from then on, also for the new recording that comes back long after it.*/
const player = new Audio()
let afterClose: () => void = () => {}

export function calloutsOffered(): boolean { return !isHostedSession() }

function say(text: string): void { const m = $('callouts-msg'); if (m) m.textContent = text }

function steps(open: boolean): void { ($('callouts-steps') as HTMLDetailsElement).open = open }

function key(row: CalloutRow, icon: IconName | null, word: string, press: () => void): HTMLButtonElement {
  const b = document.createElement('button')
  b.type = 'button'
  if (icon) setIconLabel(b, icon, word)
  else b.textContent = word
  b.setAttribute('aria-label', word + ': ' + row.name)
  b.onclick = press
  return b
}

function paint(): void {
  const list = $('callouts-list')
  if (!list) return
  list.replaceChildren(...calloutRows(lineup, roster, callouts).map(row => {
    const li = document.createElement('li')
    li.className = 'co-row'
    const name = document.createElement('span')
    name.className = 'co-name'
    name.textContent = row.name
    const keys = document.createElement('span')
    keys.className = 'co-keys'
    if (row.clip) keys.append(key(row, 'play', 'Listen', () => listen(row.clip!)))
    if (!row.gone) {
      const rec = key(row, 'mic', row.clip ? 'Record again' : 'Record', () => record(row.name))
      rec.disabled = door === null
      keys.append(rec)
    }
    if (row.clip) {
      const del = key(row, null, 'Delete', () => { void remove(row.name) })
      del.className = 'co-del'
      keys.append(del)
    }
    li.append(name, keys)
    return li
  }))
}

/** Painted only when something changed: a finger may be on a key.*/
function show(now: Callout[]): boolean {
  if (JSON.stringify(now) === JSON.stringify(callouts)) return false
  callouts = now
  paint()
  return true
}

function took(out: BoardResult<Listed>, failed: string): boolean {
  if (out.ok && out.body?.callouts) { show(out.body.callouts); return true }
  say(typeof out.detail === 'string' ? out.detail : failed)
  return false
}

function hush(): void { player.pause() }

function play(clip: string): Promise<void> {
  player.src = '/caller/callouts/' + clip
  player.volume = volume
  return player.play()
}

function listen(clip: string): void {
  play(clip).catch((e: DOMException) => {
    if (e.name !== 'AbortError') say('This tablet did not play it. Is the sound on?')     // that one is a second tap
  })
}

async function remove(name: string): Promise<void> {
  if (!confirm('Delete the callout of ' + name + '?')) return
  hush()
  if (took(await boardPost<Listed>('/caller/callouts/remove', { player: name }), 'Not deleted. Try again.')) {
    say('Deleted.')
  }
}

function letGo(): void {
  asked?.win?.close()
  asked = null
}

function record(name: string): void {
  if (!door) return
  letGo()
  hush()
  player.removeAttribute('src')
  player.load()                          // inside the tap: this is what makes the tap count
  say('')
  const url = recorderUrl(location.hostname, door, name)
  if (recorderPlace(navigator.userAgent) !== 'page') {
    asked = { win: null, left: false }
    location.assign(url)                 // the app opens it over this page or hands it to a browser
    return
  }
  const win = window.open(url, '_blank', 'popup,width=440,height=560')
  if (!win) {
    say('The browser blocked the window. Allow pop-ups for this page, then tap Record again.')
    return
  }
  asked = { win, left: false }
}

/** Is there a sound to pick up? Asked while the screen is open, so it does not matter who opened
 * the window, or whether this page was loaded anew in between.*/
async function look(): Promise<void> {
  if (looking || document.hidden) return
  looking = true
  try {
    const back = asked !== null && (asked.win ? asked.win.closed : asked.left)
    const out = await boardJson<Listed>('/caller/callouts')
    if (!out.ok || !out.body) return
    const changed = show(out.body.callouts ?? [])
    const waiting = out.body.waiting ?? []
    for (const name of waiting) await pickUp(name)
    if (changed || waiting.length) asked = null
    else if (back) {
      asked = null
      say('No recording came back. Tap Record again and follow the steps below.')
      steps(true)
    }
  } finally { looking = false }
}

async function sound(raw: ArrayBuffer): Promise<Float32Array> {
  const heardIt = await new OfflineAudioContext(1, 1, RATE).decodeAudioData(raw)
  const mono = new Float32Array(heardIt.length)
  for (let c = 0; c < heardIt.numberOfChannels; c++) {
    heardIt.getChannelData(c).forEach((v, i) => { mono[i]! += v / heardIt.numberOfChannels })
  }
  return mono
}

async function pickUp(name: string): Promise<void> {
  const got = await boardPost<{ sound: string }>('/caller/callouts/take', { player: name })
  if (!got.ok || !got.body) return       // another page of this board was quicker
  let wav: Uint8Array | null
  try {
    wav = calloutWav(await sound(Uint8Array.from(atob(got.body.sound), c => c.charCodeAt(0)).buffer))
  } catch { say('This browser could not read the recording. Try again.'); return }
  if (!wav) { say('That was silent. Try again, a little closer to the tablet.'); return }
  if (!took(await boardPost<Listed>('/caller/callouts', { player: name, wav: base64(wav) }), 'Not saved. Try again.')) return
  say('Saved for ' + name + '.')
  localStorage.setItem(DONE_BEFORE, '1')
  steps(false)
  const mine = callouts.find(c => c.name.toLowerCase() === name.toLowerCase())
  if (mine) play(mine.clip).catch(() => {})     // nobody asked for it, so nothing is said: Listen is there
}

async function openDoor(): Promise<void> {
  const out = await boardPost<{ port: number; key: string }>('/caller/callouts/recorder', {})
  door = out.ok && out.body?.port ? out.body : null
  if (!door) say(typeof out.detail === 'string' ? out.detail : 'The board does not answer. Close this screen and open it again.')
}

async function loadCaller(): Promise<void> {
  const out = await boardJson<CallerView>('/caller/settings')
  if (!out.ok || !out.body) return
  volume = out.body.volume ?? volume
  const off = out.body.mode === 'off'
  const mute = out.body.voice_installed === false
  $('callouts-caller')!.classList.toggle('hidden', !off && !mute)
  $('callouts-caller-on')!.classList.toggle('hidden', mute)
  $('callouts-caller-why')!.textContent = mute
    ? 'The caller has no voice on this board, so nobody would hear these.'
    : 'The caller is off, so nobody would hear these.'
}

/** `closed` runs when the player leaves: the screen can turn the caller on, which Settings also shows.*/
export async function openCallouts(checked: readonly string[], closed: () => void = () => {}): Promise<void> {
  lineup = checked
  afterClose = closed
  say('')
  steps(localStorage.getItem(DONE_BEFORE) === null)
  paint()
  showScreen('callouts-pane')
  timers.forEach(clearInterval)
  timers = [setInterval(() => { void openDoor() }, KEEP_OPEN_MS), setInterval(() => { void look() }, LOOK_MS)]
  const [players, list] = await Promise.all([
    rosterPlayers(), boardJson<Listed>('/caller/callouts'), openDoor(), loadCaller()])
  roster = (players ?? []).map(p => p.name)
  took(list, 'The board does not answer. Close this screen and open it again.')
  paint()
}

function close(): void {
  letGo()
  hush()
  timers.forEach(clearInterval)
  timers = []
  hideScreen('callouts-pane')
  afterClose()
}

export function init(): void {
  $('callouts-close')!.onclick = close
  $('callouts-caller-on')!.onclick = async () => {
    await boardPost('/caller/settings', { mode: 'tablet' })
    await loadCaller()
  }
  const here = recorderPlace(navigator.userAgent)
  document.querySelectorAll<HTMLElement>('#callouts-steps [data-where]')
    .forEach(li => li.classList.toggle('hidden', !li.dataset.where!.split(' ').includes(here)))
  document.addEventListener('visibilitychange', () => {
    if (!asked) return
    if (document.hidden) asked.left = true
    else void look()
  })
}
