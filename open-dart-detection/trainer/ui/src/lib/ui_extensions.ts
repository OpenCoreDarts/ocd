/**
 * Same-origin UI add-ons. GET /plugins/ui once at boot, then inject each enabled
 * script that lives under /plugins/. A relay (hosted) build does nothing.
 * Plugin errors are stopped before the gear's error canary sees them.
*/
import { boardFetch } from './transport.ts'

export type UiExtension = {
  id: string
  label: string
  script: string
  default_enabled: boolean
}

export type ListedExtension = UiExtension & { enabled: boolean }

/** One /events message as the stream sends it. `data` is the event's own payload.*/
export type BoardEventEnvelope = { type: string, ts?: number, id?: number, data?: unknown }

/** The window event that carries each envelope to add-ons.*/
export const BOARD_EVENT = 'ocd:event'

let sharing = false

/** The page's /events doorbell (app/poll.ts) hands every parsed envelope here. Nothing is
 *  dispatched until an add-on is installed, so a board without one pays nothing.*/
export function shareBoardEvent(
  envelope: unknown,
  target: EventTarget | undefined = typeof window !== 'undefined' ? window : undefined,
  on: boolean = sharing,
): boolean {
  if (!on || !target || !envelope || typeof envelope !== 'object') return false
  if (typeof (envelope as { type?: unknown }).type !== 'string') return false
  target.dispatchEvent(new CustomEvent(BOARD_EVENT, { detail: envelope }))
  return true
}

/** Listen for the envelopes shareBoardEvent dispatches. Returns the unsubscribe.*/
export function subscribeBoardEvents(
  fn: (envelope: BoardEventEnvelope) => void,
  target: EventTarget = window,
): () => void {
  const h = (ev: Event) => { fn((ev as CustomEvent).detail as BoardEventEnvelope) }
  target.addEventListener(BOARD_EVENT, h)
  return () => { target.removeEventListener(BOARD_EVENT, h) }
}

const ID_OK = /^[A-Za-z0-9_-]{1,64}$/
const STORE = 'ocd.ext.'

declare global {
  interface Window {
    __OCD_EXT__?: {
      isEnabled(id: string): boolean
      setEnabled(id: string, on: boolean): void
      list(): ListedExtension[]
      /** Every /events envelope the page's own stream receives ({type, ts, data}). Returns
       *  the unsubscribe. An add-on uses this instead of opening a second /events stream.*/
      onEvent(fn: (envelope: BoardEventEnvelope) => void): () => void
    }
  }
}

/** A byte below space. A regex here is a control-character pattern, which the linter rejects.*/
function hasControlChar(script: string): boolean {
  for (let i = 0; i < script.length; i++) {
    if (script.charCodeAt(i) <= 0x1f) return true
  }
  return false
}

/** True only for a same-origin path under /plugins/.*/
export function scriptAllowed(script: string): boolean {
  if (!script.startsWith('/plugins/')) return false
  if (script.includes('..') || script.includes('\\') || script.includes('://')) return false
  if (hasControlChar(script)) return false
  return /^\/plugins\/[A-Za-z0-9_./-]+$/.test(script)
}

/** `?ext=<id>=0|1`, last occurrence wins. Null when the page did not say.*/
export function queryFlag(search: string, id: string): boolean | null {
  const q = search.startsWith('?') ? search.slice(1) : search
  let found: boolean | null = null
  for (const raw of new URLSearchParams(q).getAll('ext')) {
    const i = raw.lastIndexOf('=')
    if (i <= 0 || raw.slice(0, i) !== id) continue
    const v = raw.slice(i + 1)
    if (v === '0' || v === '1') found = v === '1'
  }
  return found
}

/** Query override, then localStorage `ocd.ext.<id>` of "0" or "1", then the plugin default.*/
export function enabledNow(
  id: string, fallback: boolean, search: string, read: (key: string) => string | null,
): boolean {
  const flag = queryFlag(search, id)
  if (flag !== null) return flag
  const stored = read(STORE + id)
  if (stored === '0') return false
  if (stored === '1') return true
  return fallback
}

/** Drop anything that is not a same-origin add-on. `enabled` is the boot choice.*/
export function acceptExtensions(
  items: unknown, search: string, read: (key: string) => string | null,
): { ext: UiExtension; enabled: boolean }[] {
  const out: { ext: UiExtension; enabled: boolean }[] = []
  if (!Array.isArray(items)) return out
  for (const item of items) {
    if (!item || typeof item !== 'object') continue
    const rec = item as Record<string, unknown>
    const id = String(rec.id || '').trim()
    const script = String(rec.script || '').trim()
    if (!ID_OK.test(id) || !scriptAllowed(script)) continue
    const ext: UiExtension = {
      id,
      label: String(rec.label || id),
      script,
      default_enabled: rec.default_enabled !== false,
    }
    out.push({ ext, enabled: enabledNow(id, ext.default_enabled, search, read) })
  }
  return out
}

let guarded = false

function guardPluginErrors(): void {
  if (guarded) return
  guarded = true
  const stop = (ev: Event) => {
    const err = ev as ErrorEvent
    const file = typeof err.filename === 'string' ? err.filename : ''
    const reason = (ev as PromiseRejectionEvent).reason
    const stack = reason && typeof reason === 'object' && typeof (reason as { stack?: unknown }).stack === 'string'
      ? (reason as { stack: string }).stack : ''
    const msg = typeof reason === 'string' ? reason : ''
    if (file.indexOf('/plugins/') === -1 && stack.indexOf('/plugins/') === -1 && msg.indexOf('/plugins/') === -1) return
    ev.stopImmediatePropagation()
    ev.preventDefault()
  }
  window.addEventListener('error', stop, true)
  window.addEventListener('unhandledrejection', stop, true)
}

function inject(ext: UiExtension): void {
  const sel = 'script[data-ocd-ext="' + ext.id + '"]'
  if (document.querySelector(sel)) return
  const s = document.createElement('script')
  s.src = ext.script
  s.defer = true
  s.async = false
  s.dataset.ocdExt = ext.id
  document.head.appendChild(s)
}

let shown: UiExtension[] = []
const session = new Map<string, boolean>()

function readStored(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}

function isOn(ext: UiExtension): boolean {
  if (session.has(ext.id)) return session.get(ext.id) as boolean
  return enabledNow(ext.id, ext.default_enabled, location.search, readStored)
}

function publish(exts: UiExtension[]): void {
  shown = exts
  sharing = exts.length > 0
  window.__OCD_EXT__ = {
    isEnabled(id: string) {
      const ext = shown.find((e) => e.id === id)
      return ext ? isOn(ext) : false
    },
    setEnabled(id: string, on: boolean) {
      const ext = shown.find((e) => e.id === id)
      if (!ext) return
      session.set(id, on)
      try { localStorage.setItem(STORE + id, on ? '1' : '0') } catch { /* private mode*/ }
      if (on) inject(ext)
      window.dispatchEvent(new CustomEvent('ocd:ext-toggle', { detail: { id, enabled: on } }))
    },
    list() {
      return shown.map((ext) => ({ ...ext, enabled: isOn(ext) }))
    },
    onEvent(fn: (envelope: BoardEventEnvelope) => void) {
      return subscribeBoardEvents(fn)
    },
  }
  window.dispatchEvent(new CustomEvent('ocd:ext-list'))
}

/** Boot hook. `relay` is the build's __DT_RELAY__ flag: hosted pages load no add-on. `namedOnly`
 *  (a viewer): just those the link switches on. An add-on talks to the board itself, so the page
 *  cannot promise for it that it only reads.*/
export function initUiExtensions(relay: boolean, namedOnly = false): Promise<void> {
  if (relay) return Promise.resolve()
  guardPluginErrors()
  return boardFetch('/plugins/ui', { cache: 'no-store' })
    .then((r) => (r.ok ? r.json() : null))
    .then((body) => {
      if (!body || typeof body !== 'object') return
      const planned = acceptExtensions(
        (body as { extensions?: unknown }).extensions, location.search, readStored)
        .filter((p) => !namedOnly || queryFlag(location.search, p.ext.id) === true)
      publish(planned.map((p) => p.ext))
      for (const p of planned) if (p.enabled) inject(p.ext)
    })
    .catch(() => { /* no add-ons, or the board has no such route*/ })
}
