/**
 * The voice note on the feedback screen. The microphone is touched ONLY inside the
 * Record button's handler; while it records the screen shows a red dot, the time and Stop; it
 * stops by itself at 60 s; Cancel, Delete and a new Record throw the clip away.
*/
import { $ } from '../lib/dom'
import { boardJson, boardPost } from '../lib/api'
import { withAdmin } from '../lib/admin_session'
import { boardFetch } from '../lib/transport'
import { isHostedSession } from '../lib/online/hosted_player'
import { MAX_BYTES, MAX_S, fmtElapsed, pickMime, recordLabel, voiceMode, type VoiceMode } from '../lib/voice_note'

let mode: VoiceMode = null
let recording = false
let started = 0
let ticker: ReturnType<typeof setInterval> | null = null
let rec: MediaRecorder | null = null
let stream: MediaStream | null = null
let clipB64: string | null = null       // a browser clip, ready to send
let boardClip = false                   // a clip waits on the board
let clipToken = ''                      // one-time token for this session's clip
let previewUrl = ''
let clipReady: Promise<void> = Promise.resolve()   // settles once a browser clip is read (or refused)

type MicStatus = {
  available?: boolean, recording?: boolean, elapsed?: number, clip?: boolean, clip_token?: string,
}

function show(id: string, on: boolean): void { $(id).classList.toggle('hidden', !on) }
function say(text: string): void { $('fb-rec-msg').textContent = text }

function paint(): void {
  show('fb-voice', mode !== null)
  show('fb-rec', mode !== null && !recording && !clipB64 && !boardClip)
  show('fb-rec-live', recording)
  show('fb-rec-done', !recording && (!!clipB64 || boardClip))
  $('fb-rec').textContent = recordLabel(mode)
}

function tick(): void {
  const s = (performance.now() - started) / 1000
  $('fb-rec-time').textContent = fmtElapsed(s)
  if (s >= MAX_S) void stop()
}

function startTicker(): void {
  started = performance.now()
  $('fb-rec-time').textContent = fmtElapsed(0)
  ticker = setInterval(tick, 250)
}

function stopTicker(): void { if (ticker) { clearInterval(ticker); ticker = null } }

function releaseMic(): void {
  stream?.getTracks().forEach(t => t.stop())       // the device's light goes off
  stream = null
}

function clearPreview(): void {
  const a = $('fb-rec-play') as HTMLAudioElement
  a.removeAttribute('src')
  a.load()
  if (previewUrl) { URL.revokeObjectURL(previewUrl); previewUrl = '' }
}

async function recordInBrowser(): Promise<void> {
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true })
  } catch {
    stream = null
    // The OCD Board app and the Dart Room app grant no microphone to the page; fall back to the
    // board's own if it has one, else say so and hide the button.
    const board = await boardMicAvailable()
    mode = board ? 'board' : null
    say(board ? 'This screen may not use its microphone — record on the board’s instead.'
              : 'This screen may not use a microphone.')
    paint()
    return
  }
  const mime = pickMime(t => MediaRecorder.isTypeSupported(t))
  const chunks: Blob[] = []
  let settle: () => void = () => {}
  clipReady = new Promise<void>(r => { settle = r })
  rec = new MediaRecorder(stream, mime ? { mimeType: mime, audioBitsPerSecond: 24000 } : { audioBitsPerSecond: 24000 })
  rec.ondataavailable = e => { if (e.data.size) chunks.push(e.data) }
  rec.onstop = () => {
    releaseMic()
    const blob = new Blob(chunks, { type: rec?.mimeType || mime || 'audio/webm' })
    rec = null
    if (blob.size > MAX_BYTES) { say('That note is too long to send — record a shorter one.'); paint(); settle(); return }
    previewUrl = URL.createObjectURL(blob)
    ;($('fb-rec-play') as HTMLAudioElement).src = previewUrl
    const fr = new FileReader()
    fr.onload = () => { clipB64 = String(fr.result).split(',')[1] || null; paint(); settle() }
    fr.onerror = () => { say('The note could not be read.'); paint(); settle() }
    fr.readAsDataURL(blob)
  }
  rec.start()
  recording = true
  startTicker()
  paint()
}

async function playBoardClip(): Promise<void> {
  const token = clipToken
  if (!token) return
  let blob: Blob | null = null
  const got = await withAdmin(async (h) => {
    const r = await boardFetch('/feedback/mic/clip.wav', { headers: { ...h, 'X-OCD-Mic': token } })
    if (r.status === 409) {
      let body: { code?: string, detail?: string } | undefined
      try { body = await r.json() } catch { body = undefined }
      const detail = body && typeof body.detail === 'string' ? body.detail : null
      return { ok: false, status: 409, body, detail }
    }
    if (!r.ok) return { ok: false, status: r.status, body: undefined, detail: null }
    blob = await r.blob()
    return { ok: true, status: r.status, body: undefined, detail: null }
  })
  if (got.ok && blob) {
    if (previewUrl) URL.revokeObjectURL(previewUrl)
    previewUrl = URL.createObjectURL(blob)
    ;($('fb-rec-play') as HTMLAudioElement).src = previewUrl
  }
}

async function recordOnBoard(): Promise<void> {
  const out = await boardPost<MicStatus>('/feedback/mic/start', {})
  if (!out.ok) { say(out.detail || 'The board’s microphone did not start.'); return }
  clipToken = (out.body && out.body.clip_token) || ''
  recording = true
  startTicker()
  paint()
}

async function stop(): Promise<void> {
  if (!recording) return
  recording = false
  stopTicker()
  if (mode === 'browser' && rec) { rec.stop(); paint(); return }
  const out = await boardPost<MicStatus>('/feedback/mic/stop', {})
  boardClip = !!(out.ok && out.body && out.body.clip)
  if (boardClip) {
    try { await playBoardClip() } catch { /* the clip is still on the board for the report */ }
  } else say('Nothing was recorded.')
  paint()
}

async function boardMicAvailable(): Promise<boolean> {
  const out = await boardJson<MicStatus>('/feedback/mic')
  return !!(out.ok && out.body && out.body.available)
}

/** Throw the note away (Cancel, Delete, a new screen). Stops a recording first.*/
export async function discardVoice(): Promise<void> {
  const wasBoard = mode === 'board' && (recording || boardClip)
  recording = false
  stopTicker()
  if (rec) { rec.ondataavailable = null; rec.onstop = null; try { rec.stop() } catch { /* already stopped*/ } rec = null }
  releaseMic()
  clipB64 = null
  boardClip = false
  clipToken = ''
  clipReady = Promise.resolve()                     // a dropped recording has nothing to wait for
  clearPreview()
  if (wasBoard) await boardPost('/feedback/mic/discard', {})
  paint()
}

/** Called each time the feedback screen opens: work out how this screen can record.*/
export async function resetVoice(): Promise<void> {
  await discardVoice()
  say('')
  const md = navigator.mediaDevices
  mode = voiceMode({
    hosted: isHostedSession(),
    secure: window.isSecureContext,
    getUserMedia: !!(md && typeof md.getUserMedia === 'function'),
    mediaRecorder: typeof MediaRecorder !== 'undefined',
    boardMic: false,
  })
  if (mode === null && !isHostedSession()) mode = (await boardMicAvailable()) ? 'board' : null
  paint()
}

/** What the report carries: a browser clip as base64, or the board's clip by reference.
 *  A recording still running is stopped first, so Send never loses the last seconds.*/
export async function voiceForReport(): Promise<{ audio_b64?: string, board_mic?: boolean }> {
  if (recording) await stop()
  if (mode === 'browser') await clipReady                                // onstop → FileReader
  if (clipB64) return { audio_b64: clipB64 }
  if (boardClip) return { board_mic: true }
  return {}
}

/** After the report is sent: the board deleted its copy; forget ours.*/
export function voiceSent(): void {
  clipB64 = null
  boardClip = false
  clipToken = ''
  clearPreview()
  paint()
}

export function init(): void {
  $('fb-rec').onclick = () => { say(''); void (mode === 'browser' ? recordInBrowser() : recordOnBoard()) }
  $('fb-rec-stop').onclick = () => { void stop() }
  $('fb-rec-del').onclick = () => { void discardVoice() }
}
