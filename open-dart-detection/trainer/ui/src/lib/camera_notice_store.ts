/**
 * Which moved-camera notices this tablet has dismissed. A per-viewer convenience: kept in
 * localStorage, wrapped in try/catch, and a page without storage just shows the notice again.
*/
const KEY = 'dt_camfit_dismissed'
let mem: string[] | null = null

function load(): string[] {
  if (mem) return mem
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || '[]')
    mem = Array.isArray(v) ? v.filter(x => typeof x === 'string') : []
  } catch { mem = [] }
  return mem
}

export function cameraNoticeDismissed(key: string): boolean {
  return load().includes(key)
}

export function dismissCameraNotice(key: string): void {
  const list = load().filter(k => k !== key).concat([key]).slice(-20)
  mem = list
  try { localStorage.setItem(KEY, JSON.stringify(list)) } catch { /* no storage: this page only*/ }
}

// The severe line is hidden for ONE game: key -> the game (run id, '' = no game) it was hidden in.
// A new game brings it back. Kept apart from the mild-notice list, so closing the mild notice never hides it.
const SEVERE_KEY = 'dt_camfit_severe_hidden'
let severeMem: Record<string, string> | null = null

function loadSevere(): Record<string, string> {
  if (severeMem) return severeMem
  try {
    const v = JSON.parse(localStorage.getItem(SEVERE_KEY) || '{}')
    severeMem = v && typeof v === 'object' && !Array.isArray(v) ? v : {}
  } catch { severeMem = {} }
  return severeMem as Record<string, string>
}

export function severeHiddenFor(game: string): (key: string) => boolean {
  return (key: string) => loadSevere()[key] === game
}

export function hideSevereForGame(key: string, game: string): void {
  const m = loadSevere()
  const next: Record<string, string> = {}
  for (const k of Object.keys(m).slice(-9)) if (k !== key) next[k] = m[k]
  next[key] = game
  severeMem = next
  try { localStorage.setItem(SEVERE_KEY, JSON.stringify(next)) } catch { /* no storage: this page only*/ }
}

// The "not connected to the dataset" hint: one flag of its own, so the 20-entry cap on
// camera notices can never bring it back.
const DATASET_KEY = 'dt_dataset_hint_dismissed'
let datasetMem = false

export function datasetHintDismissed(): boolean {
  if (datasetMem) return true
  try { datasetMem = localStorage.getItem(DATASET_KEY) === '1' } catch { /* no storage*/ }
  return datasetMem
}

export function dismissDatasetHint(): void {
  datasetMem = true
  try { localStorage.setItem(DATASET_KEY, '1') } catch { /* no storage: this page only*/ }
}
