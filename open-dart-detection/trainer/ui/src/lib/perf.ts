/**
 * Client-side performance telemetry, behind the server's DT_PERF switch.
 *
 * WHY THIS EXISTS
 * The server's /perf answers "where do the milliseconds go on the Pi". It cannot see the tablet,
 * which is where the jank actually lives — every measurement in index.html's header banner was
 * taken by hand once and then never taken again. Two sources feed the same report:
 *
 * drags — the rAF meter in lib/board/pan.ts already measured real frame deltas on every drag,
 * but the result only ever reached a string in the gear pane, and it never recorded
 * WHICH pan driver was active (tap / crosshair / glide) — the exact comparison the
 * pan experiments were about.
 * obs — PerformanceObserver. longtask gives main-thread blocks >50ms WITH attribution, and
 * INP is the tap->pixel latency. When frame time is fine and the board still feels
 * laggy, rendering is innocent and the hunt moves to input latency.
 * A frame counter can never answer that; this can.
 *
 * COST WHEN OFF: one boolean check. Nothing is observed and nothing is sent until /status reports
 * perf enabled, which requires DT_PERF=1 in /etc/ocd-core/config.env and a restart.
 *
 * COST WHEN ON: no per-frame work is added to the drag path. PerformanceObserver batches in the
 * browser and fires off the critical path, and drags post ONE aggregate on release — the numbers
 * pan.ts already computed. The measurement must never become the thing it measures; that rule is
 * why the drag loop itself is untouched by this file.
*/
import { boardJson } from './api.ts'

interface DragSample {
  mode: string; frames: number; jank: number; worst_ms: number
  lag_p50: number; lag_p95: number; lag_worst: number      // touch-to-paint
  beds: number; polls: number; idles: number               // what ran mid-drag
}
export interface DragExtra {
  lags: number[]                 // per-frame touch-to-paint samples, reduced here not on the wire
  beds: number; polls: number; idles: number
}
interface ObsSample { kind: string; ms: number; name: string }

/** One drag, frame by frame, from pointerdown to pointerup.
 *
 * The aggregates say p50 lag is 7ms and p95 is 43ms — fine typically, bad in the tail. They cannot
 * say WHERE in the gesture the tail happens or what ran alongside it. This can: every frame's
 * delta and touch-to-paint, the cost of applyPan inside it, markers for what else fired, and the
 * longtasks that overlapped the gesture window. Flat number arrays, so the recorder allocates
 * almost nothing per frame — the trace must not become the stall it is looking for.*/
export interface DragTrace {
  mode: string
  dur_ms: number
  frames: number[]     // flat triples: [t_rel, dt, lag] * n
  marks: number[]      // flat triples: [t_rel, code, dur] * n   (codes in MARK_NAMES)
  longtasks: number[]  // flat pairs:   [t_rel, dur] * n         (overlapping the drag only)
}
export const MARK_NAMES = ['?', 'applyPan', 'xhairTick', 'bumpZoom', 'bedChange', 'poll', 'idleCommit']

const MAX_TRACES = 8
const traces: DragTrace[] = []
// rolling window of recent longtasks with absolute start, so a finished drag can claim its own
const ltWindow: Array<[number, number]> = []

export function recordTrace(t: DragTrace): void {
  if (!enabled) return
  const t0abs = performance.now() - t.dur_ms
  for (const [start, dur] of ltWindow) {
    if (start + dur > t0abs && start < t0abs + t.dur_ms) {
      t.longtasks.push(Math.round(start - t0abs), Math.round(dur))
    }
  }
  if (traces.length < MAX_TRACES) traces.push(t)
  flushSoon()
}

let enabled = false
let observer: PerformanceObserver | null = null
const drags: DragSample[] = []
const obs: ObsSample[] = []
let flushTimer: number | null = null

const MAX_BUFFER = 200          // bound the buffer: a long session must not grow without limit
const FLUSH_MS = 15_000

/** Called once from the poll/status path. Idempotent; starts observing on the first true.*/
export function setPerfEnabled(on: boolean): void {
  if (on === enabled) return
  enabled = on
  if (on) startObserving()
  else stopObserving()
}

export function perfEnabled(): boolean { return enabled }

function pctl(sorted: number[], p: number): number {
  if (!sorted.length) return 0
  return sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * p))]
}

/** One finished drag. `mode` is the correction style: tap | crosshair (older reports also carry glide).
 *
 * `extra.lags` is reduced to p50/p95/worst HERE rather than shipped raw — a long drag is hundreds
 * of samples and this runs on release, on the tablet whose budget the whole exercise is about.*/
export function recordDrag(mode: string, frames: number, jank: number, worstMs: number,
                           extra?: DragExtra): void {
  if (!enabled) return
  const l = extra ? [...extra.lags].sort((a, b) => a - b) : []
  if (drags.length < MAX_BUFFER) drags.push({
    mode, frames, jank, worst_ms: worstMs,
    lag_p50: Math.round(pctl(l, 0.50)), lag_p95: Math.round(pctl(l, 0.95)),
    lag_worst: Math.round(l.length ? l[l.length - 1] : 0),
    beds: extra ? extra.beds : 0, polls: extra ? extra.polls : 0, idles: extra ? extra.idles : 0,
  })
  flushSoon()
}

const SPAN_MIN_MS = 16          // one frame: below this it cannot have dropped anything

/** Time a synchronous block and report it BY NAME.
 *
 * PerformanceObserver's longtask attribution names the container frame, not the function, so all
 * 70 long tasks in one measured round came back `unknown` — including a 655ms one. The browser
 * will not tell us what blocked; this does. Only spans >=16ms are kept, so the instrument stays
 * far cheaper than the thing it measures.*/
export function timed<T>(name: string, fn: () => T): T {
  if (!enabled) return fn()
  const t0 = performance.now()
  try {
    return fn()
  } finally {
    const ms = performance.now() - t0
    if (ms >= SPAN_MIN_MS && obs.length < MAX_BUFFER) {
      obs.push({ kind: 'span', ms, name })
      flushSoon()
    }
  }
}

function startObserving(): void {
  if (observer || typeof PerformanceObserver === 'undefined') return
  try {
    observer = new PerformanceObserver(list => {
      for (const e of list.getEntries()) {
        if (obs.length >= MAX_BUFFER) break
        const kind = e.entryType === 'event' ? 'inp'
                   : e.entryType === 'layout-shift' ? 'layout-shift'
                   : 'longtask'
        // attribution differs per type: longtask names the container, event names the interaction
        const anyE = e as any
        const name = e.entryType === 'longtask'
          ? ((anyE.attribution && anyE.attribution[0] && anyE.attribution[0].name) || e.name || '')
          : (e.name || '')
        const ms = e.entryType === 'layout-shift' ? (anyE.value || 0) * 1000 : e.duration
        if (ms > 0) obs.push({ kind, ms, name })
        // keep longtask start times so a drag trace can overlay what blocked DURING the gesture
        if (e.entryType === 'longtask') {
          ltWindow.push([e.startTime, e.duration])
          if (ltWindow.length > 100) ltWindow.shift()
        }
      }
      flushSoon()
    })
    // durationThreshold keeps INP reporting to interactions a human can actually feel
    observer.observe({ entryTypes: ['longtask'] })
    try { observer.observe({ type: 'event', buffered: true, durationThreshold: 100 } as any) } catch { /* older engines*/ }
    try { observer.observe({ type: 'layout-shift', buffered: true }) } catch { /* not everywhere*/ }
  } catch {
    observer = null                 // never let telemetry break the app
  }
}

function stopObserving(): void {
  if (observer) { try { observer.disconnect() } catch { /* ignore*/ } observer = null }
  drags.length = 0
  obs.length = 0
}

function flushSoon(): void {
  if (!enabled || flushTimer !== null) return
  flushTimer = window.setTimeout(() => { flushTimer = null; void flush() }, FLUSH_MS)
}

/** POST whatever is buffered. Failure is silently dropped — this is telemetry, not data.*/
export async function flush(): Promise<void> {
  if (!enabled || (!drags.length && !obs.length && !traces.length)) return
  const body = { drags: drags.splice(0, drags.length), obs: obs.splice(0, obs.length),
                 traces: traces.splice(0, traces.length) }
  // boardJson, NOT req: req writes every failure to #msg, the player's status line. On
  // ocdarts.com the board refuses this route, and the tablet showed "not relayed: POST
  // /perf/client" in the WAIT box mid-match. Telemetry stays silent.
  try {
    await boardJson('/perf/client', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                      body: JSON.stringify(body) })
  } catch { /* dropped on purpose: a telemetry failure must never surface to the player*/ }
}
