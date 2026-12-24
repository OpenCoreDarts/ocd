/**
 * Which model this board runs — the Model section of the settings pane.
 *
 * Two sources: follow the promoted stable head, or pin one published version by name. The list
 * comes from central via the rig, so it can be absent; an unreachable registry is a NOTE, never an
 * error, and the section still shows what is installed. Offline-first is a hard requirement, and a
 * board that plays fine must never look broken because a server is down.
 *
 * DT_MODEL_PIN (a rig config file, not a UI setting) locks the whole section: a player running a
 * field A/B must not have it ended by whoever walks up to the board.
*/
import { boardJson, req } from '../lib/api'
import { refusalText } from '../lib/admin_session'
import { $, esc } from '../lib/dom'
import { fieldBit, modelMm, modelPct } from '../lib/model_label.ts'

interface ModelRow {
  version: string
  stable?: boolean
  created_ts?: string
  n_total?: number
  metrics?: { exact?: number; sector?: number; median?: number; p90?: number }
  provenance?: { channel_order?: string; geometry?: string; conf_threshold?: number }
  field?: { throws?: number; correction_rate?: number | null }
}
interface ModelState {
  mode: string
  version: string
  locked: boolean
  current?: { version?: string; provenance?: Record<string, unknown> }
  pending?: string
  registry: ModelRow[] | null
  registry_error?: string
  fieldab?: boolean
}

let state: ModelState | null = null
let srcEdited = false
let verEdited = false

/** Opening Settings starts a new visit: a choice from last time must not block the fill.*/
export function resetModelEdits(): void {
  srcEdited = false
  verEdited = false
}

// Metrics arrive at full float precision (p90 38.4588); a picker is for comparing, not auditing.

/** One line per model, dense on purpose: picking wrong is expensive, so show what differs.*/
function label(m: ModelRow): string {
  const me = m.metrics || {}, pv = m.provenance || {}, fl = m.field || {}
  const bits = [m.version]
  if (m.stable) bits.push('★ stable')
  if (typeof me.exact === 'number') bits.push('exact ' + modelPct(me.exact))
  if (typeof me.p90 === 'number') bits.push('p90 ' + modelMm(me.p90))
  if (pv.geometry) bits.push(pv.geometry)
  // The frame is the dangerous field: the wrong camera order costs 18.6 points and errors nowhere.
  if (pv.channel_order) bits.push(pv.channel_order)
  const field = fieldBit(fl)
  if (field) bits.push(field)
  return bits.join(' · ')
}

function render(): void {
  const wrap = $('model-section'); if (!wrap || !state) return
  const src = $('set-model-src') as HTMLSelectElement | null
  const pick = $('set-model-ver') as HTMLSelectElement | null
  const note = $('model-note')
  const s = state

  if (src) {
    if (!srcEdited) src.value = s.mode === 'manual' ? 'manual' : 'stable'
    src.disabled = s.locked
  }

  if (pick) {
    const rows = s.registry || []
    const keep = verEdited ? pick.value : ''
    pick.innerHTML = rows.length
      ? rows.map(m => '<option value="' + esc(m.version) + '">' + esc(label(m)) + '</option>').join('')
      : '<option value="">' + (s.registry === null ? 'no connection to check' : 'nothing published') + '</option>'
    if (verEdited && keep) pick.value = keep
    else if (s.version) pick.value = s.version
    pick.disabled = s.locked || !rows.length
    // Only meaningful when pinning; hiding it keeps the common case (follow stable) to one control.
    const manual = srcEdited && src ? src.value === 'manual' : s.mode === 'manual'
    pick.parentElement?.classList.toggle('hidden', !manual)
  }

  if (note) {
    if (s.fieldab) {
      // Blind A/B: never reveal which model serves — corrections are the gold.
      note.textContent = "blind A/B running — model hidden" + (s.locked ? " · ⚿ locked by rig config" : "");
    } else {
      const parts = ["running " + (s.current && s.current.version || "none yet")];
      if (s.pending) parts.push("→ " + s.pending + " after this game");
      if (s.locked) parts.push("⚿ locked by rig config");
      // plain words: never "registry"
      else if (s.registry === null) parts.push("no connection to look for a newer model — this one stays");
      note.textContent = parts.join(" · ");
    }
  }
}

export async function loadModels(): Promise<void> {
  const d = await req<ModelState>('/models')
  if (!d) return                       // req() already put the reason in #msg; keep the last view
  state = d as ModelState
  render()
  // a choice made while /models was in flight never reached onModelChange (`state` was still empty)
  if ((srcEdited || verEdited) && !state.locked) await onModelChange()
}

export async function onModelChange(): Promise<void> {
  if (!state || state.locked) return
  const mode = ($('set-model-src') as HTMLSelectElement).value
  const version = mode === 'manual'
    ? (($('set-model-ver') as HTMLSelectElement).value
       || (state.registry && state.registry[0] && state.registry[0].version) || '')
    : ''
  if (mode === 'manual' && !version) return    // nothing to pin to — leave the rig as it is
  // Optimistic so the picker appears immediately on switching to manual; the POST corrects it.
  state.mode = mode; state.version = version
  render()
  const out = await boardJson<ModelState>('/models/select', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode, version }),
  })
  const d = out.ok ? out.body : null
  if (!out.ok && out.status !== 0) {
    // a PIN-protected board: the hosted page changes nothing here, a cancelled PIN neither
    srcEdited = false
    verEdited = false
    await loadModels()
    const note = $('model-note'); if (note) note.textContent = refusalText(out, 'not changed')
    return
  }
  if (d) {
    // Keep the list we already have if the response carries none — merging a null registry over a
    // good one is what made a successful select look like "registry unreachable".
    const r = d as ModelState
    state = { ...state, ...r, registry: r.registry ?? state.registry }
    render()
  }
  else {
    srcEdited = false
    verEdited = false
    await loadModels()                      // rejected (locked, or a bad version) — re-sync
  }
}

export function init(): void {
  const src = $('set-model-src'), ver = $('set-model-ver')
  if (src) {
    src.addEventListener('input', () => { srcEdited = true })
    ;(src as HTMLSelectElement).onchange = onModelChange
  }
  if (ver) {
    ver.addEventListener('input', () => { verEdited = true })
    ;(ver as HTMLSelectElement).onchange = onModelChange
  }
}
