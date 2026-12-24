/**
 * The photo of each 180 (180s photos). Opened from a row of the 180s
 * board: that player's 180s in the list's scope, newest first, and the picture after the third dart of
 * the one chosen, one camera at a time. The board fetches both from central; this page asks the board.
*/
import { $, esc } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { boardJson } from '../lib/api'
import { bigPhotoUrl, bigVisitsUrl, cameraLabel, photoTransform } from '../lib/lb_big.ts'

type Visit = { ts: string, run_id?: string, game_mode?: string, capture_id: string, cameras: string[],
               turn?: Record<string, number> }

let shown: { visit: Visit, camera: string } | null = null

function day(ts: string): string {
  const t = Date.parse(ts)
  return Number.isFinite(t) ? new Date(t).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : ''
}

function showPhoto(visit: Visit, camera: string): void {
  shown = { visit, camera }
  const img = $('big-photo') as HTMLImageElement, note = $('big-photo-note')
  img.classList.add('hidden')
  note.textContent = 'Loading the photo…'
  img.style.transform = ''
  img.onload = () => {
    if (!(shown && shown.visit === visit && shown.camera === camera)) return
    // Turned so the 20 points up (central's angle for this camera), scaled to stay whole in the box.
    const aspect = img.naturalWidth && img.naturalHeight ? img.naturalWidth / img.naturalHeight : 16 / 9
    img.style.transform = photoTransform((visit.turn || {})[camera] || 0, aspect)
    img.classList.remove('hidden'); note.textContent = ''
  }
  img.onerror = () => { if (shown && shown.visit === visit && shown.camera === camera) { img.classList.add('hidden'); note.textContent = 'No photo for this 180' } }
  img.src = bigPhotoUrl(visit.capture_id, camera)
  const cams = $('big-cams')
  cams.innerHTML = ''
  for (const c of visit.cameras) {
    const b = document.createElement('button')
    b.type = 'button'
    b.classList.toggle('on', c === camera)
    b.setAttribute('role', 'tab')
    b.setAttribute('aria-selected', String(c === camera))
    b.textContent = cameraLabel(c)
    b.onclick = () => showPhoto(visit, c)
    cams.appendChild(b)
  }
  for (const li of Array.from($('big-list').querySelectorAll('button')))
    li.setAttribute('aria-current', String((li as HTMLElement).dataset.capture === visit.capture_id))
}

/** Open the screen for one row of the 180s board. `o` is what the list was showing.*/
export async function openBigPhotos(o: { name: string, player: string, playerKey?: string, scope: string,
                                         group?: string, since?: number }): Promise<void> {
  $('big-title').textContent = o.name + ' · 180s'
  const list = $('big-list'), note = $('big-photo-note'), img = $('big-photo')
  list.innerHTML = ''
  $('big-cams').innerHTML = ''
  img.classList.add('hidden')
  note.textContent = 'Loading…'
  shown = null
  showScreen('big-pane')
  const out = await boardJson<{ visits?: Visit[], offline?: boolean }>(bigVisitsUrl(o))
  const d = out.body || {}
  const visits = (d.visits || []).filter(v => v && v.capture_id && v.cameras && v.cameras.length)
  if (!visits.length) {
    note.textContent = d.offline ? 'The photos need the internet' : 'No photo for these 180s'
    return
  }
  for (const v of visits) {
    const li = document.createElement('li'), b = document.createElement('button')
    b.type = 'button'
    b.dataset.capture = v.capture_id
    b.innerHTML = '180 · ' + esc(day(v.ts))
    b.onclick = () => showPhoto(v, v.cameras[0])
    li.appendChild(b)
    list.appendChild(li)
  }
  showPhoto(visits[0], visits[0].cameras[0])
}

$('big-close').onclick = () => { shown = null; hideScreen('big-pane') }
