/**
 * The moved-camera notice: what the status line says when the
 * board's per-round check flags a camera, and what the Cameras pane says about each camera.
 *
 * Leaf module (lib/ rule): data in, strings out. The status line shows it only between visits —
 * never while a visit's darts stand — and the player can dismiss it per camera and calibration.
 *
 * The severe line covers a moved camera that scoring really runs without (Step 3
 * served 3 darts in a row without it), or whose rings sit far off the metal. It is said in plain words
 * with where to go. Hidden for one game at most: the next game brings it back until it fits again.
 *
 * The Cameras pane is the calibration layout. ONE
 * status cell says the board's camera state once (which camera moved or is not used, and what to do);
 * each feed is named by where it sits and carries only its own measurements. camerasPane() is the
 * one place both are worked out, so neither the feeds' transport notes nor the no-calibration note
 * can become a second status line.
*/
import type { CameraFit, CameraFitCam } from './types'
import { camLabel, camLabelsFrom } from './calib_result.ts'

/** The cameras this board scores with. A board that does not say (an older one) has 0, 1 and 2.*/
export function boardCams(view: { camera_ids?: number[] } | null | undefined): number[] {
  const ids = view && view.camera_ids
  return ids && ids.length ? ids : [0, 1, 2]
}

export type CameraNotice = { cam: number; key: string; kind: 'moved' | 'keeps_moving'; text: string }

/** The notice to show, or null. `dismissed(key)` = the player closed that one.*/
export function cameraNotice(cf: CameraFit | null | undefined, betweenVisits: boolean,
  dismissed: (key: string) => boolean): CameraNotice | null {
  if (!cf || !betweenVisits || !cf.cams) return null
  const cal = cf.calibration_id || ''
  for (const cam of cf.keeps_moving || []) {
    const c = cf.cams[String(cam)]
    const key = 'keeps:' + cal + ':' + cam
    if (c && !dismissed(key)) {
      return { cam, key, kind: 'keeps_moving', text: '📷 ' + c.label + ' keeps moving — tighten its mount, then recalibrate' }
    }
  }
  for (const cam of cf.moved || []) {
    const c = cf.cams[String(cam)]
    const key = 'moved:' + cal + ':' + cam
    if (c && !dismissed(key)) {
      return { cam, key, kind: 'moved', text: '📷 ' + c.label + ' has moved — scores may be off. Recalibrate?' }
    }
  }
  return null
}

export type SevereNotice = { cam: number; cams: number[]; key: string; text: string }

function names(cf: CameraFit, cams: number[]): string {
  const n = cams.map(c => (cf.cams[String(c)] || { label: 'Camera ' + (c + 1) }).label)
  return n.length > 1 ? n.slice(0, -1).join(', ') + ' and ' + n[n.length - 1] : n[0]
}

/** The severe line, or null. `hidden(key)` = the player hid it for THIS game. It comes before
 * the milder lines and stands in for them while it shows.*/
export function severeNotice(cf: CameraFit | null | undefined, betweenVisits: boolean,
  hidden: (key: string) => boolean): SevereNotice | null {
  if (!cf || !betweenVisits || !cf.cams) return null
  const cams = (cf.severe || []).filter(c => cf.cams[String(c)])
  if (!cams.length) return null
  const key = 'severe:' + (cf.calibration_id || '') + ':' + cams.join(',')
  if (hidden(key)) return null
  const unused = cams.filter(c => cf.cams[String(c)].severe === 'unused')
  const all = Object.values(cf.cams)
  const left = all.length - all.filter(c => (c.unused_darts || 0) > 0).length
  const what = unused.length
    ? (left > 0 ? 'scoring uses ' + left + (left === 1 ? ' camera' : ' cameras') : 'scoring has no camera left')
    : 'scores may be wrong'
  return { cam: cams[0], cams, key,
    text: '📷 ' + names(cf, cams) + (cams.length > 1 ? ' are' : ' is') + ' too far off — ' + what + '. Check the calibration page.' }
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

/** "00:28" today, "11 Dec 00:28" on another day (the run survives restarts: it can be days old).*/
export function sinceWhen(ts: number, now: number): string {
  const d = new Date(ts * 1000), n = new Date(now * 1000)
  const t = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0')
  return d.toDateString() === n.toDateString() ? t : d.getDate() + ' ' + MONTHS[d.getMonth()] + ' ' + t
}

function pct(x: number): string {
  return Math.round(x * 100) + ' %'
}

/** The Cameras pane's banner for the severe cameras: what, since when, how far off, next steps.*/
export function severeBanner(cf: CameraFit | null | undefined, now: number): { title: string; steps: string[] } | null {
  if (!cf || !cf.cams) return null
  const cams = (cf.severe || []).filter(c => cf.cams[String(c)])
  if (!cams.length) return null
  // how far off its rings sit is its feed's own line: said once, there
  const parts = cams.map(c => {
    const i = cf.cams[String(c)]
    if (i.severe === 'unused' && i.unused_since) {
      return i.label + ' is not used for scoring since ' + sinceWhen(i.unused_since, now)
        + (i.unused_darts ? ' (' + i.unused_darts + (i.unused_darts === 1 ? ' dart' : ' darts') + ')' : '') + '.'
    }
    return i.label + ' is too far off its calibration.'
  })
  return { title: parts.join(' '), steps: [
    'Check ' + (cams.length > 1 ? 'their mounts' : 'its mount') + ': loose, knocked or turned? Set '
      + (cams.length > 1 ? 'them' : 'it') + ' back firmly.',
    'Tap 🎯 Recalibrate, then find the 20.'] }
}

function ago(ts: number | null, now: number): string {
  if (!ts) return ''
  const s = Math.max(0, Math.round(now - ts))
  if (s < 90) return 'just now'
  if (s < 5400) return Math.round(s / 60) + ' min ago'
  if (s < 129600) return Math.round(s / 3600) + ' h ago'
  return Math.round(s / 86400) + ' days ago'
}

const WHY: Record<string, string> = {
  dark: 'board too dark to check',
  out_of_frame: 'rings outside the picture',
  no_frame: 'no picture',
  no_scorer: 'check not installed',
}

function rings(c: CameraFitCam): string {
  return c.shift_mm != null ? 'rings about ' + Math.round(c.shift_mm) + ' mm off' : 'rings off the metal'
}

/** A camera's own line on its feed in the Cameras pane: its measurements only. Whether it moved, keeps
 * moving or is not used is the status cell's to say, so it is never said twice. `now` in seconds.*/
export function cameraFitLine(c: CameraFitCam | null | undefined, now: number): string {
  if (!c) return ''
  const when = ago(c.last_judged_ts, now)
  if (c.severe) {
    const fit = c.score != null ? 'ring fit ' + pct(c.score) + (c.base != null ? ' (' + pct(c.base) + ' when calibrated)' : '') : ''
    const said = [c.shift_mm != null ? rings(c) : '', fit].filter(Boolean).join(' · ')
    return '⛔ ' + (said || 'off its calibration')
  }
  if (c.moved || c.keeps_moving) return '⚠ ' + rings(c) + (when ? ' · checked ' + when : '')
  if (c.judged === false && c.why) return 'not checked: ' + (WHY[c.why] || c.why) + (when ? ' · last check ' + when : '')
  if (c.score == null) return 'not checked yet — the board checks at every new round'
  return '✓ rings on the board · checked ' + (when || 'just now')
}

/** What a feed's own request said: the calibration header (`saved` / `none`; null = no answer yet)
 * and, when it failed, why ("no picture — camera down?"). `raw`: the picture without the rings.*/
export type FeedState = {
  cal: 'saved' | 'none' | null; down?: string | null; raw?: boolean
  /** Without a picture: what the board says its cameras are doing.*/
  power?: 'on' | 'asleep' | 'waking' | 'failed' | null
}
/** No picture because the cameras are off or on their way, not because something is broken.*/
export function feedStarting(f: FeedState | undefined): boolean {
  return !!f && !!f.down && (f.power === 'asleep' || f.power === 'waking')
}

export type PaneTone = 'ok' | 'warn' | 'info'
export type CamTone = 'ok' | 'warn' | 'severe' | 'muted'
export type CamerasPaneView = {
  status: { tone: PaneTone; label: string; line: string; note?: string; steps?: string[] }
  cams: Record<number, { name: string; text: string; tone: CamTone }>
}

const RECAL = 'Tap 🎯 Recalibrate, then find the 20.'

function joinNames(n: string[]): string {
  return n.length > 1 ? n.slice(0, -1).join(', ') + ' and ' + n[n.length - 1] : n[0]
}

/** The Cameras pane: its one status cell and each feed's name and line, from the board's
 * per-round check (`cf`, null on a board before 0.11.45) and what each feed's own request said.
 * `watching`: false on a board that runs without cameras — then there is nothing to measure.
 * `ids`: the board's cameras (boardCams).*/
export function camerasPane(cf: CameraFit | null | undefined, feeds: Record<number, FeedState>, now: number,
  watching = true, ids: number[] = boardCams(null)): CamerasPaneView {
  const labels = camLabelsFrom({ calibration: { camera_fit: cf || null } })
  if (!watching) {
    const none: CamerasPaneView['cams'] = {}
    for (const c of ids) none[c] = { name: camLabel(labels, c), text: '', tone: 'muted' }
    return { cams: none, status: { tone: 'info', label: 'No cameras', line: 'This board runs without cameras',
      note: 'Enter each dart yourself: tap where it landed on the board.' } }
  }
  const known = !!(cf && cf.calibration_id && cf.cams)
  const info = (c: number): CameraFitCam | null => (known && cf ? cf.cams[String(c)] || null : null)
  // the board's own check names its calibration; only a board without one (or before 0.11.45) is
  // read from the feeds' headers
  const noCal = !known && ids.every(c => feeds[c] && feeds[c].cal === 'none')
  const cams: CamerasPaneView['cams'] = {}
  for (const c of ids) {
    const f = feeds[c] || { cal: null }
    const i = info(c)
    let text = '', tone: CamTone = 'muted'
    if (feedStarting(f)) text = 'starting…'
    else if (f.down) { text = f.power === 'failed' ? 'did not start' : f.down; tone = 'warn' }
    else if (i) {
      text = cameraFitLine(i, now)
      tone = i.severe ? 'severe' : (i.moved || i.keeps_moving) ? 'warn' : (i.score != null && i.judged !== false) ? 'ok' : 'muted'
    } else if (f.cal === 'none' && !f.raw && !noCal) { text = 'no calibration for this camera'; tone = 'warn' }
    cams[c] = { name: camLabel(labels, c), text, tone }
  }
  if (ids.length && ids.every(c => feedStarting(feeds[c]))) {
    return { cams, status: { tone: 'info', label: 'Cameras', line: 'Cameras starting…',
      note: 'The pictures appear in a few seconds.' } }
  }
  const dead = ids.filter(c => feeds[c] && feeds[c].down && feeds[c].power === 'failed')
  if (dead.length) {
    return { cams, status: { tone: 'warn', label: 'No picture',
      line: joinNames(dead.map(c => cams[c].name)) + ' did not start',
      note: 'Check ' + (dead.length > 1 ? 'their cables' : 'its cable') + ' at both ends, then open this page again.' } }
  }
  const sev = known ? severeBanner(cf, now) : null
  if (sev) return { cams, status: { tone: 'warn', label: 'Not used for scoring', line: sev.title, steps: sev.steps } }
  if (noCal) {
    return { cams, status: { tone: 'info', label: 'Not calibrated', line: 'This board is not calibrated yet',
      note: 'Tap 🎯 Recalibrate with the board empty: the cameras learn where the board is.' } }
  }
  if (known && cf) {
    const keeps = (cf.keeps_moving || []).filter(c => cf.cams[String(c)])
    const moved = (cf.moved || []).filter(c => cf.cams[String(c)] && !keeps.includes(c))
    if (keeps.length) {
      return { cams, status: { tone: 'warn', label: 'Camera moved',
        line: joinNames(keeps.map(c => cams[c].name)) + (keeps.length > 1 ? ' keep moving' : ' keeps moving'),
        note: 'Tighten ' + (keeps.length > 1 ? 'their mounts' : 'its mount') + ', then tap 🎯 Recalibrate.' } }
    }
    if (moved.length) {
      return { cams, status: { tone: 'warn', label: 'Camera moved',
        line: joinNames(moved.map(c => cams[c].name)) + (moved.length > 1 ? ' have moved' : ' has moved'),
        note: 'The drawn rings no longer sit on the metal. ' + RECAL } }
    }
    const allFit = ids.every(c => { const i = info(c); return i && !feeds[c]?.down && i.judged !== false && i.score != null })
    if (allFit) {
      return { cams, status: { tone: 'ok', label: 'All fine', line: '✓ Every camera fits the board',
        note: 'The board checks at every new round. If the rings on a feed leave the metal, that camera moved.' } }
    }
  }
  return { cams, status: { tone: 'info', label: 'What to look for', line: 'The saved calibration is drawn on each feed',
    note: 'If its rings no longer sit on the metal, that camera moved.' } }
}
