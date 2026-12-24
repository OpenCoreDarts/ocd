/**
 * Tablet playback. Sound stays locked until the first document pointerdown
 * (capture) — the user gesture this WebView requires. That turn resumes the
 * Web Audio context and always calls play() on the fallback element: the queued
 * call if there is one, otherwise a src-less play() that only primes autoplay.
 * The phrase itself arrives later, after transient activation has expired.
 *
 * A call is played GAPLESS where Web Audio runs: every clip of the call is
 * fetched and decoded first, then scheduled back to back on the audio clock, so
 * the only pause between two clips is the silence inside them. Before, each clip
 * was fetched only after the previous one ENDED, so every gap held a request to
 * the Pi, a decode and a media start. Decoded clips are cached (a few hundred
 * small files; names and numbers repeat all evening). Without Web Audio, or while
 * its context is not running, the one-element path below plays as before.
 *
 * Calls are accepted as they arrive, including while locked, so replaces and
 * run_id still apply before the tap. next() runs only when playback is allowed:
 * on that pointerdown, and again when a call's clips finish. A call next()
 * already returned is not interrupted; replaces only drops one still queued.
*/
import { CallQueue, type CallEvent } from '../lib/caller_queue'
import { boardFetch } from '../lib/transport'
import { clipUrl, legacyClipUrl } from '../lib/caller_clips'

const queue = new CallQueue()

let audioEl: HTMLAudioElement | null = null
let unlockArmed = false
let unlocked = false
/** The call next() handed us. Null while nothing is playing.*/
let active: CallEvent | null = null
let clipIndex = 0
/** Bumped per clip. A signal for any other generation does not advance.*/
let clipGen = 0
let liveGen = 0

/** Web Audio: one context for the page, created and resumed inside the unlock gesture.*/
let ctx: AudioContext | null = null
/** Bumped per call on the Web Audio path; a late decode or `ended` of another call does nothing.*/
let callGen = 0
const CLIP_CACHE_MAX = 160
const clipCache = new Map<string, Promise<AudioBuffer | null>>()
/** Lead-in before the first clip: scheduling in the past would clip its first samples.*/
const START_LEAD_S = 0.03

export function armCallerUnlock(): void {
  if (unlockArmed) return
  unlockArmed = true
  document.addEventListener('pointerdown', onPointerDown, { capture: true })
}

export function onCall(ev: CallEvent): void {
  queue.accept(ev, Date.now() / 1000)
  if (!unlocked || active !== null) return
  const next = queue.next(Date.now() / 1000)
  if (next) startCall(next)
}

function onPointerDown(): void {
  if (unlocked) return
  unlocked = true
  resumeWebAudio()
  const next = queue.next(Date.now() / 1000)
  if (next) {
    // The element is primed in this turn too: if the context does not come up,
    // the fallback path still has its gesture.
    primeElement()
    startCall(next)
    return
  }
  primeElement()
}

/** Nothing queued (or Web Audio will play). play() still has to run inside this
 * turn or a later element clip is NotAllowedError, and that rejection would skip
 * the phrase. No handlers: the prime's own ended/error/rejection must not advance
 * a real clip.*/
function primeElement(): void {
  const a = audio()
  if (a.src) return
  a.onended = null
  a.onerror = null
  try {
    void a.play().catch(() => {})
  } catch { /* no src: the call itself is what the gesture policy remembers*/ }
}

function resumeWebAudio(): void {
  const w = window as unknown as { AudioContext?: typeof AudioContext; webkitAudioContext?: typeof AudioContext }
  const Ctor = w.AudioContext || w.webkitAudioContext
  if (!Ctor) return
  try {
    ctx = ctx || new Ctor()
    void ctx.resume().catch(() => {})
  } catch {
    ctx = null
  }
}

function webAudioReady(): boolean {
  if (ctx === null) return false
  // Android suspends a context when the screen locks; ask again (without a gesture this may be
  // refused, and then this call plays on the element, which the first tap primed).
  if (ctx.state !== 'running') void ctx.resume().catch(() => {})
  return ctx.state === 'running'
}

function audio(): HTMLAudioElement {
  if (audioEl === null) audioEl = new Audio()
  return audioEl
}


function startCall(ev: CallEvent): void {
  active = ev
  clipIndex = 0
  if (webAudioReady()) {
    playCallWebAudio(ev)
    return
  }
  playCurrent()
}

function finishCall(): void {
  active = null
  if (audioEl) releaseFetch(audioEl)
  const next = queue.next(Date.now() / 1000)
  if (next) startCall(next)
}

/** The decoded clip, or null when it is missing or does not decode (skipped, as on the element path).*/
function decodedClip(c: AudioContext, stem: string, voice?: string | null): Promise<AudioBuffer | null> {
  const key = (voice || '') + '/' + stem      // two voices share the clip names
  const hit = clipCache.get(key)
  if (hit) {
    clipCache.delete(key)           // re-insert: the Map's order is the LRU order
    clipCache.set(key, hit)
    return hit
  }
  // a board older than the extensionless route answers 404 there: ask it for the .wav it has
  const legacy = legacyClipUrl(stem, voice)
  const p = boardFetch(clipUrl(stem, voice))
    .then(r => (r.status === 404 && legacy ? boardFetch(legacy) : r))
    .then(r => (r.ok ? r.arrayBuffer() : null))
    .then(ab => (ab ? c.decodeAudioData(ab) : null))
    .catch(() => null)
  // a failed clip is not cached: the pack may be installed a minute later
  void p.then(b => { if (b === null) clipCache.delete(key) })
  clipCache.set(key, p)
  while (clipCache.size > CLIP_CACHE_MAX) {
    const oldest = clipCache.keys().next().value
    if (oldest === undefined) break
    clipCache.delete(oldest)
  }
  return p
}

function playCallWebAudio(ev: CallEvent): void {
  const c = ctx
  if (c === null) { playCurrent(); return }
  const gen = ++callGen
  void Promise.all(ev.clips.map(s => decodedClip(c, String(s), ev.voice))).then(bufs => {
    if (gen !== callGen || active !== ev) return
    if (c.state !== 'running') { playCurrent(); return }   // suspended meanwhile: the element plays it
    const gain = c.createGain()
    const vol = Number(ev.volume)
    gain.gain.value = Number.isFinite(vol) ? Math.min(1, Math.max(0, vol)) : 1
    gain.connect(c.destination)
    let t = c.currentTime + START_LEAD_S
    let last: AudioBufferSourceNode | null = null
    for (const b of bufs) {
      if (b === null) continue
      const src = c.createBufferSource()
      src.buffer = b
      src.connect(gain)
      src.start(t)
      t += b.duration
      last = src
    }
    if (last === null) { finishCall(); return }
    last.onended = () => {
      if (gen !== callGen) return
      gain.disconnect()
      finishCall()
    }
  })
}

/** Cancel the in-flight fetch so its error task cannot retire the next clip.*/
function releaseFetch(a: HTMLAudioElement): void {
  a.onended = null
  a.onerror = null
  a.removeAttribute('src')
  try { a.load() } catch { /* element had nothing loaded*/ }
}

/** The fallback: one element, one clip at a time.*/
function playCurrent(): void {
  const ev = active
  if (ev === null) return
  if (clipIndex >= ev.clips.length) {
    finishCall()
    return
  }
  const a = audio()
  try {
    a.volume = ev.volume
  } catch { /* out of range: keep the volume already on the element*/ }
  const gen = ++clipGen
  liveGen = gen
  const url = clipUrl(ev.clips[clipIndex], ev.voice)
  const advance = () => finishGen(gen)
  // Detach before the reset: a sync error from load() must not advance.
  // An ended/error whose src is not this clip (the src-less prime) is ignored.
  const forThisClip = (): boolean => a.src === new URL(url, document.baseURI).href
  a.onended = null
  a.onerror = null
  releaseFetch(a)
  a.onended = () => {
    if (gen !== liveGen || !forThisClip()) return
    advance()
  }
  a.onerror = () => {
    if (gen !== liveGen || !forThisClip()) return
    if (a.error && a.error.code === MediaError.MEDIA_ERR_ABORTED) return
    advance()
  }
  a.src = url
  if (liveGen !== gen) return
  let pending: Promise<void>
  try {
    pending = a.play()
  } catch {
    advance()
    return
  }
  // play() resolving means it started, not that the clip finished.
  // Rejection is the same skip as `error`; a retired generation no-ops.
  void pending.catch(() => advance())
}

function finishGen(gen: number): void {
  if (gen !== liveGen) return
  liveGen = 0
  clipIndex += 1
  playCurrent()
}
