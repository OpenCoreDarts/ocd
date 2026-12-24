/**
 * Settings → "Controlled by" (control API): which outside app this board is
 * linked to, with Unlink. The name is whatever the controller reported at link — data, not a product
 * this page knows. Unlink is the board's own action: a POST without a token, accepted on the LAN.
 * Inert on the hosted build: the hub tunnel never carries /api/control (allowlist DENY).
*/
import { boardJson, boardPost } from '../lib/api'
import { $ } from '../lib/dom'
import { isRelay } from '../lib/transport'

interface Hello {
  linked?: boolean
  controller_name?: string | null
  linked_since?: string | null
}

function paint(h: Hello | null): void {
  const line = $('control-line')
  const btn = $('control-unlink')
  if (!line || !btn) return
  if (!h || !h.linked) {
    line.textContent = 'Not linked'
    btn.classList.add('hidden')
    return
  }
  const since = (h.linked_since || '').slice(0, 10)
  line.textContent = 'Controlled by: ' + (h.controller_name || 'an outside app') + (since ? ' since ' + since : '')
  btn.classList.remove('hidden')
}

export async function loadControl(): Promise<void> {
  const sec = $('control-section')
  if (!sec) return
  if (isRelay()) { sec.classList.add('hidden'); return }
  sec.classList.remove('hidden')
  const out = await boardJson<Hello>('/api/control/v1/hello')
  paint(out.ok ? (out.body || null) : null)
}

export async function onUnlink(): Promise<void> {
  const out = await boardPost<Hello>('/api/control/v1/unlink', {})
  if (out.ok && out.body) paint(out.body)
}
