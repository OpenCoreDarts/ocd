// Theme switching + the ONE way TS reads a color. TS never holds a hex literal
// (guard: tests/test_theme.py) — chrome colors change per theme, board-diagram
// colors live on:root in styles/theme.css. themeColor('ok') resolves the
// --c-ok triplet; themeColor('ring-triple') falls through to the plain
// --ring-triple hex. Cached per theme; setTheme drops the cache and fires
// 'themechange' on window for any consumer that paints outside the DOM.
const KEY = 'dt_theme'
const FALLBACK = 'ocd'
const THEMES = ['ocd', 'dark', 'dart-room', 'light', 'amber']
let cache: Record<string, string> = {}

export function currentTheme(): string {
  const t = document.documentElement.dataset.theme || ''
  return THEMES.indexOf(t) >= 0 ? t : FALLBACK
}

export function themeColor(name: string, alpha?: number): string {
  const key = alpha == null ? name : name + '/' + alpha
  const hit = cache[key]
  if (hit) return hit
  const cs = getComputedStyle(document.documentElement)
  const trip = cs.getPropertyValue('--c-' + name).trim()
  const v = trip
    ? (alpha == null
        ? 'rgb(' + trip.split(/\s+/).join(',') + ')'
        : 'rgba(' + trip.split(/\s+/).join(',') + ',' + alpha + ')')
    : cs.getPropertyValue('--' + name).trim()
  cache[key] = v
  return v
}

export function setTheme(t: string): void {
  if (THEMES.indexOf(t) < 0) t = FALLBACK
  document.documentElement.dataset.theme = t
  try { localStorage.setItem(KEY, t) } catch (e) { /* storage blocked: the choice still applies to this page, it just is not remembered*/ }
  cache = {}
  const m = document.querySelector('meta[name=theme-color]')
  if (m) m.setAttribute('content', themeColor('app'))
  window.dispatchEvent(new CustomEvent('themechange', { detail: { theme: t } }))
}
