/** Policy for the hosted /board page while the live lane is coming up.

The default HTML paints #start (empty modes, no player) until boot() runs.
boot() waits on the live-lane connect, so a 15s hang looked like a broken New Game.

After Start match the page must stay on this wait overlay until the Pi has a
live game — never flash the LAN picker, never flash "no board seated".
*/
export type HostedPhase = 'connecting' | 'error' | 'ready'

export const HOSTED_WAIT_MSG = 'Starting your match…'
export const HOSTED_RETRY_MS = 400
export const HOSTED_RETRY_GIVE_UP_MS = 15_000
export const HOSTED_GAME_WAIT_MS = 20_000

/** `seated: false` = the viewer holds no seat in this match. End match POSTs
 *  /void, which 403s for a non-seat-holder — so hide it and offer the room's
 *  "Play seat 2 on my board" card instead.*/
export type HostedExtra = {
  retryable?: boolean; roomId?: string; seated?: boolean
  /** The match is finished or was ended: nothing to end, nothing to claim.*/
  ended?: boolean
}

export function claimSeatHref(extra?: HostedExtra): string | null {
  if (!extra || extra.ended || extra.seated !== false || !extra.roomId) return null
  return '/r/' + encodeURIComponent(extra.roomId)
}

export function hostedBootChrome(
  phase: HostedPhase,
  extra?: HostedExtra,
): {
  startHidden: boolean
  overlayVisible: boolean
  overlayKind: 'wait' | 'error'
  showRetry: boolean
  showEnd: boolean
  claimHref: string | null
  message: string
} {
  if (phase === 'ready') {
    return {
      startHidden: true,
      overlayVisible: false,
      overlayKind: 'error',
      showRetry: false,
      showEnd: false,
      claimHref: null,
      message: '',
    }
  }
  if (phase === 'connecting') {
    return {
      startHidden: true,
      overlayVisible: true,
      overlayKind: 'wait',
      showRetry: false,
      showEnd: false,
      claimHref: null,
      message: HOSTED_WAIT_MSG,
    }
  }
  return {
    startHidden: true,
    overlayVisible: true,
    overlayKind: 'error',
    showRetry: !!extra?.retryable,
    showEnd: extra?.seated !== false && !extra?.ended,
    claimHref: claimSeatHref(extra),
    message: '',
  }
}

/** Retryable races (board not acked yet, live-token blip) stay silent.*/
export function hostedAutoRetryMs(
  extra: { retryable?: boolean } | undefined,
  waitedMs: number,
): number | null {
  if (!extra?.retryable) return null
  if (waitedMs >= HOSTED_RETRY_GIVE_UP_MS) return null
  return HOSTED_RETRY_MS
}

export function hostedPaintKind(
  extra: { retryable?: boolean } | undefined,
  waitedMs: number,
): 'wait' | 'error' {
  return hostedAutoRetryMs(extra, waitedMs) != null ? 'wait' : 'error'
}

export function hostedGameReady(status: unknown): boolean {
  return !!(status && typeof status === 'object' && (status as { state?: unknown }).state)
}

export async function waitForHostedGame(
  fetchStatus: () => Promise<unknown>,
  opts: {
    timeoutMs?: number
    intervalMs?: number
    now?: () => number
    sleep?: (ms: number) => Promise<void>
  } = {},
): Promise<'ready' | 'timeout'> {
  const timeoutMs = opts.timeoutMs ?? HOSTED_GAME_WAIT_MS
  const intervalMs = opts.intervalMs ?? 250
  const now = opts.now ?? Date.now
  const sleep = opts.sleep ?? ((ms) => new Promise(r => setTimeout(r, ms)))
  const t0 = now()
  for (;;) {
    try {
      if (hostedGameReady(await fetchStatus())) return 'ready'
    } catch { /* board not answering yet*/ }
    if (now() - t0 >= timeoutMs) return 'timeout'
    await sleep(intervalMs)
  }
}

export type HostedChromeEls = {
  start: { style: { display: string } } | null
  overlay: { classList: { add(...c: string[]): void; remove(...c: string[]): void } } | null
  msg: { textContent: string; classList: { toggle(c: string, on: boolean): void } } | null
  retry: { classList: { toggle(c: string, on: boolean): void } } | null
  end: { classList: { toggle(c: string, on: boolean): void } } | null
  /** "Claim seat 2 in the room" link — shown only for a viewer with no seat.*/
  claim?: { href: string; classList: { toggle(c: string, on: boolean): void } } | null
}

export function applyHostedBootChrome(
  els: HostedChromeEls,
  phase: HostedPhase,
  extra?: HostedExtra,
  errorMsg?: string,
): void {
  const c = hostedBootChrome(phase, extra)
  if (els.claim) {
    if (c.claimHref) els.claim.href = c.claimHref
    els.claim.classList.toggle('hidden', !c.claimHref)
  }
  if (els.start) els.start.style.display = c.startHidden ? 'none' : ''
  if (els.overlay) {
    if (c.overlayVisible) {
      els.overlay.classList.remove('hidden')
      els.overlay.classList.add('flex')
    } else {
      els.overlay.classList.add('hidden')
      els.overlay.classList.remove('flex')
    }
  }
  if (els.msg) {
    // A wait can name what it waits FOR ("Waiting for Bob's board…").
    els.msg.textContent = errorMsg || c.message
    els.msg.classList.toggle('text-danger-text', c.overlayKind === 'error')
    els.msg.classList.toggle('text-ink', c.overlayKind === 'wait')
  }
  if (els.retry) els.retry.classList.toggle('hidden', !c.showRetry)
  if (els.end) els.end.classList.toggle('hidden', !c.showEnd)
}
