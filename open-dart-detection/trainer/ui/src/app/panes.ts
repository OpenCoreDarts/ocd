/** Pane visibility. DOM classList only.*/
import { $ } from '../lib/dom'
import { sweepPress } from '../lib/press'
import { screenByPane } from '../lib/screen'

function applyPane(id: string, on: boolean, flex: boolean): void {
  const el = $(id)
  if (!el) return
  if (on) el.classList.remove('hidden')
  else el.classList.add('hidden')
  // Positive branch on purpose: a bang before this name is a Tailwind important-class.
  if (flex) {
    if (on) el.classList.add('flex')
    else el.classList.remove('flex')
  }
}

/** View switch (tournaments). Sweeps an in-flight press. `block` does not add flex.*/
export function showPane(id: string, mode: 'flex' | 'block' = 'flex'): void {
  sweepPress()                 // a new pane: no button of the old one is still "working"
  applyPane(id, true, mode === 'flex')
}

export function hidePane(id: string): void {
  applyPane(id, false, true)
}

/** One of the registered screens. Does not sweep: opening a screen is not a new press.*/
export function showScreen(pane: string): void {
  const screen = screenByPane(pane)
  if (screen) applyPane(pane, true, screen.flex)
}

export function hideScreen(pane: string): void {
  const screen = screenByPane(pane)
  if (screen) applyPane(pane, false, screen.flex)
}
