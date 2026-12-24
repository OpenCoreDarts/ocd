/** The home and game status line while the board clock is not synced.*/

export const CLOCK_LINE = 'Board clock not synced — games stay local until time syncs.'

let unsynced = false

/** Remember the latest `/status`. Only an explicit false shows the line; absent stays hidden.*/
export function noteClock(synced: boolean | undefined): void {
  unsynced = synced === false
}

/** The home bar's sentence, or '' while the clock is synced or not yet known.*/
export function homeClockText(): string {
  return unsynced ? CLOCK_LINE : ''
}

/**
 * Paint `#msg-start` only when it is empty or already this sentence, and clear it when the
 * clock is synced. A start error or a board note already in the bar is left as it is.
*/
export function paintClockLine(): void {
  const el = document.getElementById('msg-start')
  if (!el) return
  const cur = el.textContent || ''
  if (unsynced) {
    if (cur === '' || cur === CLOCK_LINE) el.textContent = CLOCK_LINE
    return
  }
  if (cur === CLOCK_LINE) el.textContent = ''
}
