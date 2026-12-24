/**
 * Keep the tablet's screen on while a game is being played, and for five minutes after it ends, (the tablet goes dark on power save, even in fullscreen). The Screen Wake Lock API; fullscreen
 * alone does not stop the display timeout.
 *
 * The browser drops the lock whenever the page is hidden, so it is asked for again when the
 * page comes back. Only available on a secure page (the hosted board page); on the board's
 * own http address there is no such API and this does nothing — the tablet app keeps the
 * screen on there.
*/
type Sentinel = { release(): Promise<void>; addEventListener?(ev: 'release', fn: () => void): void }
type WakeNav = { wakeLock?: { request(kind: 'screen'): Promise<Sentinel> } }
type Doc = { visibilityState?: string; addEventListener(ev: string, fn: () => void): void }

export type WakeLock = {
  /** Say whether a game is on the board; the lock follows.*/
  want(on: boolean): void
  held(): boolean
}

export function createWakeLock(nav: WakeNav | undefined, doc: Doc | undefined): WakeLock {
  let wanted = false
  let lock: Sentinel | null = null
  let asking = false

  async function acquire(): Promise<void> {
    if (!wanted || lock || asking || !nav?.wakeLock) return
    if (doc && doc.visibilityState && doc.visibilityState !== 'visible') return
    asking = true
    try {
      const s = await nav.wakeLock.request('screen')
      if (!wanted) { void s.release().catch(() => {}); return }
      lock = s
      s.addEventListener?.('release', () => { if (lock === s) lock = null })
    } catch { /* battery saver or no permission: the screen may dim, the game goes on*/ }
    finally { asking = false }
  }

  function drop(): void {
    const s = lock
    lock = null
    if (s) void s.release().catch(() => {})
  }

  doc?.addEventListener('visibilitychange', () => { if (doc.visibilityState === 'visible') void acquire() })

  return {
    want(on) {
      if (on === wanted) { if (on && !lock) void acquire(); return }
      wanted = on
      if (on) void acquire()
      else drop()
    },
    held: () => lock !== null,
  }
}

/** How long a FINISHED game keeps the screen on: long enough to read the recap and start the
 * next game, short enough that a tablet left at the board goes dark by itself. Before this
 * the recap counted as "a game on the board" for ever, and a page left open after the last
 * match kept the screen lit all night.*/
export const AWAKE_AFTER_GAME_OVER_MS = 5 * 60 * 1000

type AwakeView = { state?: { game?: string | null; is_over?: boolean | null } | null
                   online?: { bound?: boolean | null } | null } | null | undefined

/** Decides, from each status envelope, whether the screen should be held on. Pure but for
 *  the clock it is given: it remembers when it first saw the current game finished.*/
export function createAwakeRule(now: () => number = () => Date.now()): (v: AwakeView) => boolean {
  let overSince: number | null = null
  return (v) => {
    const game = v?.state?.game
    const live = !!game && !v?.state?.is_over
    if (live || (v?.online?.bound && !v?.state?.is_over)) { overSince = null; return true }
    if (!game) { overSince = null; return false }
    if (overSince === null) overSince = now()
    return now() - overSince < AWAKE_AFTER_GAME_OVER_MS
  }
}

let shared: WakeLock | null = null
let sharedRule: ((v: AwakeView) => boolean) | null = null

/** Every full status envelope: hold the screen on during a game and briefly after it.*/
export function syncScreenOn(v: AwakeView): void {
  if (!sharedRule) sharedRule = createAwakeRule()
  wantScreenOn(sharedRule(v))
}

/** Hold or release the screen (see `syncScreenOn` for the rule).*/
export function wantScreenOn(on: boolean): void {
  if (typeof navigator === 'undefined' || typeof document === 'undefined') return
  if (!shared) shared = createWakeLock(navigator as unknown as WakeNav, document as unknown as Doc)
  shared.want(on)
}
