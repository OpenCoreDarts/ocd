// The board screen that opened a household slot keeps its host key, so Remove can
// send it after a restart of this screen. A damaged entry is the same as none;
// a browser that blocks storage still ends the pass when the PIN is given.

const SLOT_PREFIX = 'ocd-household-slot:'

export function rememberHouseholdSlot(grant: string, nonce: string, hostKey: string) {
  try { localStorage.setItem(SLOT_PREFIX + grant, JSON.stringify({ nonce, host_key: hostKey })) }
  catch { /* a browser that blocks storage still ends the pass when the PIN is given */ }
}

export function householdSlot(grant: string): { nonce: string; host_key: string } | null {
  try {
    const raw = localStorage.getItem(SLOT_PREFIX + grant)
    if (!raw) return null
    const o = JSON.parse(raw)
    if (typeof o?.nonce === 'string' && typeof o?.host_key === 'string') return o
  } catch { /* a damaged entry is the same as none */ }
  return null
}

export function forgetHouseholdSlot(grant: string) {
  try { localStorage.removeItem(SLOT_PREFIX + grant) } catch { /* nothing stored */ }
}
