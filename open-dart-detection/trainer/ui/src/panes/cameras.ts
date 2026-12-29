/**
 * 📷 Camera viewer — one feed per camera of the board, with the SAVED calibration drawn on it.
 *
 * A pull can nudge a camera under the drift gate, and answering "did a camera move?"
 * from the logs alone is slow. This answers it by looking. It is deliberately NOT the
 * wizard's live view: that one re-solves the board every frame and says "could we
 * calibrate from here?" — this one draws what the rig is scoring with right now.
 *
 * Polling: ONE chain per camera. Each feed waits for its own image to load (or fail) and only
 * then schedules the next request, so a slow camera throttles itself instead of the other two,
 * and no request piles up behind a stalled one.
 *
 * Generation counter: close-then-reopen within the 1s throttle must not leave the previous
 * setTimeouts alive. They would see a boolean "alive" flipped true by the new open and re-arm
 * a second set of chains. Each chain captures the gen at open;
 * close/open bumps gen so stale callbacks exit.
 *
 * Last drift + verify payloads are retained, and captureCamerasEvidence() builds a
 * labelled stack of all feeds so a report from this pane does not only ship
 * whatever was scrolled into view.
*/
import { $, esc } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { themeColor } from '../lib/theme'
import { boardFetch } from '../lib/transport'
import { boardJson } from '../lib/api'
import { AT_BOARD, isAtBoard } from '../lib/admin_session'
// calibrate.ts imports openCameras back; the cycle is safe — both are only called on a click.
import { calibrate } from './calibrate'
import { st } from '../lib/state'
import { boardCams, camerasPane, type FeedState } from '../lib/camera_notice'
import { camLabel, camLabelsFrom } from '../lib/calib_result'
import { dismissCameraNotice, dismissDatasetHint, hideSevereForGame } from '../lib/camera_notice_store'
import { requestUnlock } from '../lib/guest_lock'
import { openCamerasGated, recalibrateGated } from '../lib/guest_lock_gates'

/** Opening this page starts cameras that are off, and gives one that failed a new try: asked once for each
 * time it is opened. From then on its pictures keep them awake.*/
let askedFor = -1

/** The cameras the feeds are drawn for (drawFeeds).*/
let CAMS: number[] = []
let gen = 0
const RAW: Record<number, boolean> = {}
const calSaved: Record<number, boolean> = {}
/** What each feed's own request said: read by camerasPane() with the board's check.*/
const FEED: Record<number, FeedState> = {}

/** Last successful/failed API payloads — snapped into feedback context.*/
let lastDrift: any = null
let lastVerify: any = null

function feedRow(c: number): string {
  return '<figure class="cam-row" id="cam-row-' + c + '"><img id="cam-feed-' + c + '" class="cam-pic" alt="">'
    + '<figcaption class="cam-cap"><b id="cam-label-' + c + '" class="cam-name"></b>'
    + '<span id="cam-fit-' + c + '" class="cam-state"></span>'
    + '<button id="cam-toggle-' + c + '" type="button" class="cam-raw"></button></figcaption></figure>'
}

/** One feed for each camera the board has.*/
function drawFeeds(): void {
  const ids = boardCams(st.VIEW)
  if (ids.join() === CAMS.join()) return
  CAMS = ids
  const feeds = $('cam-feeds')
  feeds.style.setProperty('--cams', String(ids.length))
  feeds.innerHTML = ids.map(feedRow).join('')
  for (const c of ids) {
    FEED[c] = { cal: null, raw: !!RAW[c] }
    const key = $('cam-toggle-' + c)
    const say = () => { key.textContent = RAW[c] ? 'Show rings' : 'Hide rings' }
    say()
    key.onclick = () => {
      RAW[c] = !RAW[c]
      FEED[c] = { ...FEED[c], raw: RAW[c] }
      say()
    }
  }
}

function url(cam: number): string {
  const base = RAW[cam] ? '/camera/' + cam + '.jpg' : '/camera/' + cam + '/overlay.jpg'
  return base + '?t=' + Date.now()            // no-store is set server-side; this defeats proxies too
}

function refreshDriftButtonVisibility(): void {
  // Spec: with NO camera calibrated (fresh install) the two tools have nothing to check; the status
  // cell says "not calibrated" instead.
  const anySaved = CAMS.some(c => calSaved[c])
  $('cam-drift').classList.toggle('hidden', !anySaved)
  const verify = $('cam-verify')
  if (verify) verify.classList.toggle('hidden', !anySaved)
}

/** The board's name for camera `c`: where it sits, else counted from one — never the USB number.*/
function camName(c: number | string): string {
  return camLabel(camLabelsFrom(st.VIEW), c)
}

/** Every feed answer repaints the status cell and the lines (so a /status that arrived since is
 * shown too); paintFit() touches the DOM only when what they say changed.*/
let lastPaint = ''
function setFeed(cam: number, f: FeedState): void {
  FEED[cam] = { ...f, raw: !!RAW[cam] }
  paintFit()
}

function wake(): void {
  void boardFetch('/cameras/wake', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
    .catch(() => undefined)
}

/** What the cameras are doing, from a refused picture (a relayed page may lose the header).*/
function powerOf(r: Response): FeedState['power'] {
  const said = r.headers.get('x-camera-state') || (st.VIEW && st.VIEW.camera_state)
  return said === 'asleep' || said === 'waking' || said === 'failed' || said === 'on' ? said : null
}

function tick(cam: number, g: number): void {
  if (g !== gen) return
  const img = $('cam-feed-' + cam) as HTMLImageElement
  boardFetch(url(cam), { cache: 'no-store' }).then(async r => {
    if (g !== gen) return
    if (!r.ok) {                               // 503: no frame yet — keep trying, a USB cam recovers
      let power = r.status === 503 ? powerOf(r) : null
      if ((power === 'asleep' || power === 'failed') && askedFor !== g) { askedFor = g; power = 'waking'; wake() }
      setFeed(cam, { cal: FEED[cam].cal, power, down: r.status === 503 ? 'no picture — camera down?' : 'no picture (error ' + r.status + ')' })
      setTimeout(() => tick(cam, g), 1500)
      return
    }
    const xcal = r.headers.get('x-cal')
    calSaved[cam] = xcal === 'saved'
    refreshDriftButtonVisibility()
    // the raw picture carries no header about the calibration: keep what the overlay said
    setFeed(cam, { cal: RAW[cam] ? FEED[cam].cal : (xcal === 'saved' ? 'saved' : xcal === 'none' ? 'none' : null), down: null })
    const u = URL.createObjectURL(await r.blob())
    img.onload = img.onerror = () => {
      URL.revokeObjectURL(u)
      if (g === gen) setTimeout(() => tick(cam, g), 1000)
    }
    img.src = u
  }).catch(() => { if (g === gen) setTimeout(() => tick(cam, g), 1500) })
}

/** Colour by the response's own warn threshold, not a hard-coded 2.5.*/
function chipClass(deg: number, warn: number): string {
  const a = Math.abs(deg)
  const bg = a >= warn ? 'bg-danger-soft text-danger-text'
    : a >= 1 ? 'bg-warn-soft text-warn-text' : 'bg-ok-soft text-ok-text'
  return 'px-2 py-0.5 rounded-theme ' + bg
}

/** Scroll the cameras body so `el` sits above the sticky action bar.*/
function revealInCamScroll(el: HTMLElement): void {
  const sc = document.getElementById('cam-scroll')
  // After layout: bring the results card into the scroll viewport. Prefer scrolling
  // #cam-scroll only — window scrollIntoView can also yank the outer page.
  requestAnimationFrame(() => {
    if (!sc) {
      el.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
      return
    }
    const scRect = sc.getBoundingClientRect()
    const elRect = el.getBoundingClientRect()
    const top = elRect.top - scRect.top + sc.scrollTop - 12
    sc.scrollTo({ top: Math.max(0, top), behavior: 'smooth' })
  })
}

/** Bring the camera a notice named into view, scrolling only as far as needed: when it already
 * shows, the status cell above it (which says why) stays on screen too.*/
function revealNearest(el: HTMLElement): void {
  const sc = document.getElementById('cam-scroll')
  requestAnimationFrame(() => {
    if (!sc) return
    const s = sc.getBoundingClientRect(), r = el.getBoundingClientRect()
    if (r.top >= s.top && r.bottom <= s.bottom) return
    const by = r.height > s.height || r.top < s.top ? r.top - s.top - 12 : r.bottom - s.bottom + 12
    sc.scrollTo({ top: Math.max(0, sc.scrollTop + by), behavior: 'smooth' })
  })
}

function mm(n: unknown): string {
  if (n == null || n === '') return '—'
  const v = Number(n)
  return Number.isFinite(v) ? v.toFixed(2) + ' mm' : String(n)
}

function verdictTone(v: string): string {
  if (v === 'ok') return 'text-ok-text'
  if (v === 'warn') return 'text-warn-text'
  return 'text-danger-text'
}

function verdictSoft(v: string): string {
  if (v === 'ok') return 'bg-ok-soft text-ok-text'
  if (v === 'warn') return 'bg-warn-soft text-warn-text'
  return 'bg-danger-soft text-danger-text'
}

async function checkDrift(): Promise<void> {
  const out = $('cam-drift-out')
  out.className = 'flex gap-1 flex-wrap text-sm rounded-theme bg-surface-2 p-3'
  out.textContent = 'checking… (board must be empty)'
  revealInCamScroll(out)
  const drift = await boardJson<any>('/calibrate/drift', { method: 'POST' })
  if (!drift.status) {
    lastDrift = { ok: false, reason: 'network' }
    out.textContent = 'could not reach the board — try again'
    return
  }
  if (isAtBoard(drift)) {
    lastDrift = { ok: false, reason: 'at_board' }
    out.textContent = AT_BOARD
    return
  }
  const d = drift.body
  lastDrift = d
  if (!drift.ok || !d || !d.ok) {
    out.textContent = (d && (d.detail || d.reason)) || 'drift check failed'
    return
  }
  const warn = typeof d.warn_deg === 'number' ? d.warn_deg : 2.5
  out.innerHTML = ''
  for (const cam of CAMS) {
    const deg = (d.per_cam_deg || {})[String(cam)]
    if (deg === undefined) continue
    const s = document.createElement('span')
    s.className = chipClass(deg, warn)
    // Degrees ONLY. d.reproj_mm is the throwaway solve's fit quality — showing it bare next
    // to a rotation reads as "the board moved 2mm", which is not what it measures.
    s.textContent = camName(cam) + ' ' + (deg > 0 ? '+' : '') + Number(deg).toFixed(2) + '°'
    out.appendChild(s)
  }
  if (d.needs_recalibration) {
    const s = document.createElement('span')
    s.className = 'w-full text-warn-text text-sm'
    s.textContent = '⚠ past the ' + warn + '° warn line — tap 🎯 Recalibrate'
    out.appendChild(s)
  }
  revealInCamScroll(out)
}

/** Named bull + wire∩ring check through the shipped H (see calibration/landmarks.py).*/
async function checkVerify(): Promise<void> {
  const out = $('cam-verify-out')
  if (!out) return
  out.classList.remove('hidden')
  out.className = 'w-full rounded-theme bg-surface-2 p-4 text-left text-ink'
  out.innerHTML = '<div class="text-sm text-ink-muted">verifying landmarks… (board must be empty)</div>'
  revealInCamScroll(out)
  const verify = await boardJson<any>('/calibrate/verify', { method: 'POST' })
  const d = verify.body
  if (!verify.status) {
    lastVerify = { ok: false, reason: 'network' }
    out.innerHTML = '<div class="text-sm text-warn-text">could not reach the board — try again</div>'
    revealInCamScroll(out)
    return
  }
  if (isAtBoard(verify)) {
    lastVerify = { ok: false, reason: 'at_board' }
    out.innerHTML = '<div class="text-sm text-warn-text">' + escapeHtml(AT_BOARD) + '</div>'
    revealInCamScroll(out)
    return
  }
  if (!verify.ok) {
    lastVerify = d || { ok: false, status: verify.status }
    const msg = (d && (d.detail || d.reason)) || ('verify failed (' + verify.status + ')')
    out.innerHTML = '<div class="text-sm text-warn-text">' + escapeHtml(String(msg)) + '</div>'
    revealInCamScroll(out)
    return
  }
  lastVerify = d
  const v = String((d && d.verdict) || 'fail')
  const parts: string[] = []
  parts.push(
    '<div class="flex items-center justify-between gap-2 mb-3">'
    + '<div class="text-base font-bold ' + verdictTone(v) + '">📍 Landmarks: ' + escapeHtml(v.toUpperCase()) + '</div>'
    + '<span class="px-2 py-0.5 rounded-theme text-xs font-bold ' + verdictSoft(v) + '">' + escapeHtml(v) + '</span>'
    + '</div>',
  )
  const per = (d && d.per_cam) || {}
  parts.push('<div class="flex flex-col gap-2">')
  for (const cam of CAMS) {
    const sc = per[String(cam)]
    if (!sc) continue
    if (sc.why) {
      parts.push(
        '<div class="rounded-theme bg-surface-1 px-3 py-2">'
        + '<div class="font-semibold text-sm">' + escapeHtml(camName(cam)) + '</div>'
        + '<div class="text-sm text-warn-text mt-0.5">' + escapeHtml(String(sc.why)) + '</div>'
        + '</div>',
      )
      continue
    }
    const cv = String(sc.verdict || '')
    const bull = sc.bull && sc.bull.err_mm != null ? mm(sc.bull.err_mm) : '—'
    const med = sc.double && sc.double.median_abs_r_err_mm != null
      ? mm(sc.double.median_abs_r_err_mm) : '—'
    const nok = sc.double ? (sc.double.n_ok + ' / ' + sc.double.n) : '—'
    parts.push(
      '<div class="rounded-theme bg-surface-1 px-3 py-2">'
      + '<div class="flex items-center justify-between gap-2">'
      + '<div class="font-semibold text-sm">' + escapeHtml(camName(cam)) + '</div>'
      + (cv ? '<span class="px-2 py-0.5 rounded-theme text-xs font-bold ' + verdictSoft(cv) + '">'
        + escapeHtml(cv) + '</span>' : '')
      + '</div>'
      + '<div class="mt-1.5 grid grid-cols-3 gap-2 text-center text-xs">'
      + '<div><div class="text-ink-muted">bull</div><div class="font-semibold tabular-nums text-sm">'
      + escapeHtml(bull) + '</div></div>'
      + '<div><div class="text-ink-muted">D-wires</div><div class="font-semibold tabular-nums text-sm">'
      + escapeHtml(String(nok)) + '</div></div>'
      + '<div><div class="text-ink-muted">|r| med</div><div class="font-semibold tabular-nums text-sm">'
      + escapeHtml(med) + '</div></div>'
      + '</div></div>',
    )
  }
  parts.push('</div>')
  const x = d && d.cross_cam
  if (x && x.n_landmarks) {
    const xok = !!x.ok
    parts.push(
      '<div class="mt-3 pt-3 border-t border-surface-3 text-sm">'
      + '<div class="font-semibold ' + (xok ? 'text-ok-text' : 'text-warn-text') + '">'
      + 'Cross-cam: ' + escapeHtml(x.n_ok) + ' / ' + escapeHtml(x.n_landmarks) + ' named landmarks agree</div>'
      + '<div class="text-xs text-ink-muted mt-0.5">pairwise ≤ 8 mm on the same board point</div>'
      + '</div>',
    )
  }
  out.innerHTML = parts.join('')
  revealInCamScroll(out)
}

// cameras' old private escaper left quotes raw; lib/dom.esc covers all five characters.
const escapeHtml = esc

/** JSON bag for a feedback report while the cameras pane is open.*/
export function camerasFeedbackSnap(): Record<string, unknown> {
  return {
    pane: 'cameras',
    feeds: CAMS.map(c => ({
      cam: c,
      raw: !!RAW[c],
      cal_saved: !!calSaved[c],
    })),
    drift: lastDrift,
    verify: lastVerify,
  }
}

/**
 * Labelled stack of all feeds + a text summary of the last drift/verify.
 * Used as the feedback screenshot so the report always has every camera, not just
 * whatever was scrolled into the tablet viewport.
 * Returns base64 PNG (no data: prefix), or null if nothing was drawable.
*/
function tokenFace(token: string, fallback: string): string {
  try {
    const value = getComputedStyle(document.documentElement).getPropertyValue(token).trim()
    return value || fallback
  } catch {
    return fallback
  }
}

async function readyBoardFonts(): Promise<void> {
  if (!document.fonts) return
  const body = tokenFace('--font-body', 'ui-sans-serif, system-ui, sans-serif')
  const load = Promise.all([
    document.fonts.load('400 16px ' + body),
    document.fonts.load('700 16px ' + body),
  ])
  await Promise.race([load, new Promise<void>(resolve => setTimeout(resolve, 800))])
}

export async function captureCamerasEvidence(): Promise<string | null> {
  try {
    await readyBoardFonts()
    const W = 900
    const labelH = 34
    const gap = 12
    const pad = 14
    const lineH = 20
    const rows: { label: string; img: HTMLImageElement; h: number }[] = []
    for (const c of CAMS) {
      const img = document.getElementById('cam-feed-' + c) as HTMLImageElement | null
      if (!img || !img.naturalWidth || !img.naturalHeight) continue
      const h = Math.max(1, Math.round(W * img.naturalHeight / img.naturalWidth))
      const mode = RAW[c] ? 'raw' : 'overlay'
      const cal = calSaved[c] ? 'cal:saved' : 'cal:?'
      rows.push({ label: camName(c) + '  ·  cam' + c + '  ·  ' + mode + '  ·  ' + cal, img, h })
    }
    if (!rows.length) return null

    const lines: string[] = ['📷 Cameras — evidence pack']
    if (lastDrift && lastDrift.ok && lastDrift.per_cam_deg) {
      const bits = CAMS.map(c => {
        const deg = lastDrift.per_cam_deg[String(c)]
        if (deg === undefined) return null
        return 'cam' + c + ' ' + (deg > 0 ? '+' : '') + Number(deg).toFixed(2) + '°'
      }).filter(Boolean)
      lines.push('Drift: ' + bits.join('  '))
      if (lastDrift.needs_recalibration) lines.push('⚠ past warn line — recalibrate')
    } else if (lastDrift && !lastDrift.ok) {
      lines.push('Drift: ' + (lastDrift.reason || 'failed'))
    } else {
      lines.push('Drift: (not run this visit)')
    }
    if (lastVerify && lastVerify.verdict) {
      lines.push('Landmarks: ' + String(lastVerify.verdict).toUpperCase()
        + (lastVerify.summary ? ' — ' + String(lastVerify.summary).slice(0, 160) : ''))
      const per = lastVerify.per_cam || {}
      for (const c of CAMS) {
        const sc = per[String(c)]
        if (!sc) continue
        if (sc.why) { lines.push('  cam' + c + ': ' + sc.why); continue }
        const bull = sc.bull && sc.bull.err_mm != null ? sc.bull.err_mm + 'mm' : '?'
        const med = sc.double && sc.double.median_abs_r_err_mm != null
          ? sc.double.median_abs_r_err_mm + 'mm' : '?'
        const nok = sc.double ? (sc.double.n_ok + '/' + sc.double.n) : '?'
        lines.push('  cam' + c + ' ' + (sc.verdict || '')
          + '  bull ' + bull + '  D-wires ' + nok + '  |r| ' + med)
      }
      const x = lastVerify.cross_cam
      if (x && x.n_landmarks) {
        lines.push('Cross-cam: ' + x.n_ok + '/' + x.n_landmarks + ' agree (≤8mm)')
      }
    } else {
      lines.push('Landmarks: (not run this visit)')
    }

    const textH = pad + lines.length * lineH + pad
    const contentH = textH + rows.reduce((s, r) => s + labelH + r.h + gap, 0) + pad
    // Stay under central's 4 MB screenshot cap — scale down tall packs.
    const maxH = 3200
    const scale = contentH > maxH ? maxH / contentH : 1
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(W * scale)
    canvas.height = Math.round(contentH * scale)
    const cx = canvas.getContext('2d')
    if (!cx) return null
    cx.scale(scale, scale)
    cx.fillStyle = themeColor('app') || '#000'
    cx.fillRect(0, 0, W, contentH)
    const body = tokenFace('--font-body', 'ui-sans-serif, system-ui, sans-serif')
    cx.fillStyle = themeColor('ink') || '#fff'
    cx.font = '600 15px ' + body
    let y = pad + 14
    for (let i = 0; i < lines.length; i++) {
      cx.fillStyle = i === 0 ? (themeColor('ok-text') || '#fff')
        : (themeColor('ink') || '#fff')
      cx.font = i === 0
        ? '700 16px ' + body
        : '500 13px ui-monospace, ui-sans-serif, monospace'
      cx.fillText(lines[i].slice(0, 110), pad, y)
      y += lineH
    }
    y = textH
    for (const row of rows) {
      cx.fillStyle = 'rgba(0,0,0,0.55)'
      cx.fillRect(0, y, W, labelH)
      cx.fillStyle = themeColor('ink') || '#fff'
      cx.font = '700 14px ' + body
      cx.fillText(row.label, pad, y + 22)
      y += labelH
      try {
        cx.drawImage(row.img, 0, y, W, row.h)
      } catch {
        cx.fillStyle = themeColor('surface-2') || '#000'
        cx.fillRect(0, y, W, row.h)
        cx.fillStyle = themeColor('danger-text') || themeColor('warn-text') || '#fff'
        cx.fillText('(frame unavailable)', pad, y + 24)
      }
      y += row.h + gap
    }
    return canvas.toDataURL('image/png').split(',')[1]
  } catch {
    return null
  }
}

const TONE: Record<string, string> = { ok: 'is-ok', warn: 'is-warn', severe: 'is-severe', muted: '' }

/** A board started without its cameras has nothing to show here; an unread view counts as with.*/
function hasCameras(): boolean {
  return !st.VIEW || st.VIEW.auto !== false
}

/** The pane's one status cell and each feed's name and line, from the last /status the page
 * holds (no new route) and what each feed's own request said. `focus`: the camera a notice named —
 * the pane opens scrolled to it.*/
function paintFit(focus?: number): void {
  // the board named its cameras only after the page was opened: start again with those
  if (boardCams(st.VIEW).join() !== CAMS.join()) { openCameras(focus); return }
  const cf = st.VIEW && st.VIEW.calibration && st.VIEW.calibration.camera_fit
  const v = camerasPane(cf, FEED, Date.now() / 1000, hasCameras(), CAMS)
  const key = JSON.stringify([v, FEED])
  if (key !== lastPaint) {
    lastPaint = key
    // no cameras: no empty pictures and no key that cannot work
    $('cam-feeds').classList.toggle('hidden', !hasCameras())
    $('cam-actions').classList.toggle('hidden', !hasCameras())
    const box = $('cam-status')
    box.dataset.tone = v.status.tone === 'info' ? '' : v.status.tone
    $('cam-status-label').textContent = v.status.label
    $('cam-status-line').textContent = v.status.line
    const note = $('cam-status-note')
    note.textContent = v.status.note || ''
    note.classList.toggle('hidden', !v.status.note)
    const steps = $('cam-status-steps')
    steps.innerHTML = (v.status.steps || []).map(t => '<li>' + esc(t) + '</li>').join('')
    steps.classList.toggle('hidden', !(v.status.steps && v.status.steps.length))
    for (const c of CAMS) {
      const cam = v.cams[c]
      // too narrow for one line: the name breaks before its position, not inside it
      $('cam-label-' + c).textContent = cam.name.replace(/\(.*\)/, p => p.replace(/ /g, '\u00a0'))
      ;($('cam-feed-' + c) as HTMLImageElement).alt = cam.name
      const line = $('cam-fit-' + c)
      // one line, its parts as spans: beside a portrait picture each part takes its own line (CSS)
      line.innerHTML = cam.text ? cam.text.split(' · ').map(t => '<span>' + esc(t) + '</span>').join('') : ''
      line.className = 'cam-state ' + TONE[cam.tone]
      $('cam-row-' + c).dataset.tone = cam.tone
      // the rings can only be hidden where a calibration draws them (or to bring them back)
      $('cam-toggle-' + c).classList.toggle('hidden', FEED[c].cal !== 'saved' && !RAW[c])
    }
  }
  if (focus !== undefined && focus !== null) {
    const row = document.getElementById('cam-row-' + focus)
    if (row) revealNearest(row)
  }
}

export function openCameras(focus?: number): void {
  showScreen('cameras-pane')
  drawFeeds()
  for (const c of CAMS) FEED[c] = { cal: null, raw: !!RAW[c] }   // each feed says again what it sees
  lastPaint = ''
  paintFit(typeof focus === 'number' ? focus : undefined)
  $('cam-drift-out').textContent = ''
  $('cam-drift-out').className = 'flex gap-1 flex-wrap text-sm empty:hidden'
  const vo = $('cam-verify-out')
  if (vo) {
    vo.innerHTML = ''
    vo.className = 'hidden w-full'
  }
  // Keep lastDrift/lastVerify across open — they are still the last measured truth
  // until the user re-runs. Cleared only when the pane is first opened in a session? No —
  // keep them so Feedback right after Verify still has data if they reopened.
  const sc = $('cam-scroll')
  if (sc) sc.scrollTop = 0
  gen += 1                                     // invalidates any pending chains from a prior open
  const g = gen
  for (const c of CAMS) { calSaved[c] = false; if (hasCameras()) tick(c, g) }
}

export function closeCameras(): void {
  gen += 1                                     // stale setTimeouts must not re-arm after reopen
  hideScreen('cameras-pane')
}

export function init(): void {
  // Guest lock: status-line onclick="openCameras(N)" and any other global entry must PIN
  // first. Module `openCameras` stays ungated for callers that already unlocked (#calib,
  // calibStartClick). Recalibrate is gated too — cameras may already be open when the
  // lock is armed, and that path must not reach the wizard without a PIN.
  ;window.openCameras = (focus?: number) => { openCamerasGated(openCameras, focus) }
  window.hideSevereCameraLine = (key: string) => {  // 's ✕: hidden for THIS game, back next game
    hideSevereForGame(key, (st.VIEW && st.VIEW.run_id) || '')
    const d = document.getElementById('drift')
    if (d) { d.innerHTML = ''; d.dataset.html = '' }
  }
  window.dismissCameraNotice = (key: string) => {   // the status line's ✕ on the moved-camera notice
    dismissCameraNotice(key)
    const d = document.getElementById('drift')
    if (d) { d.innerHTML = ''; d.dataset.html = '' }
  }
  // Camera standby: the start screen's "Cameras off · tap to wake" and the status line's
  // "did not start · tap to try again". The next /status shows waking, then on (or failed).
  window.wakeCameras = wake
  window.dismissDatasetHint = () => {               // the status line's ✕ on the dataset hint
    dismissDatasetHint()
    const d = document.getElementById('drift')
    if (d) { d.innerHTML = ''; d.dataset.html = '' }
  }
  $('cameras-close').onclick = closeCameras
  $('calib').onclick = () => {
    requestUnlock('calib', () => openCameras())  // Guest lock: PIN before cameras / calib path
  }
  $('cam-drift').onclick = checkDrift
  const verifyBtn = $('cam-verify')
  if (verifyBtn) verifyBtn.onclick = () => { void checkVerify() }
  $('cam-recal').onclick = () => {
    recalibrateGated(() => {
      closeCameras()                             // never stack two full-screen panes
      void calibrate()
    })
  }
  drawFeeds()
}
