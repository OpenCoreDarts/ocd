/**
 * The board page as a viewer (`?viewer=1`): a screen that follows the board and can change nothing.
 *
 * What it may ask the board, and what is on screen when. The page's side (the input gate, the
 * reading loop) is app/viewer.ts.
 *
 * DOM-free on purpose: node --test drives this file directly.
*/
import type { BoardTransport } from './transport.ts'

/** How long the winning dart stays on screen before the result opens over it.*/
export const RESULT_AFTER_MS = 4000

export function viewerAsked(search: string): boolean {
  return new URLSearchParams(search).get('viewer') === '1'
}

// Everything the board screen and the results screen read. /poll is not here on purpose: it is a
// GET, but it tells the board what the asking page is doing. Camera pictures are not here because
// asking for them keeps the cameras awake.
const READS = new Set(['/status', '/board-geometry', '/plugins/ui'])
// A tournament is read by the page that follows one (app/follow.ts).
const READS_BELOW = ['/stats/run/', '/stats/diagnosis/', '/tournament/']

/** True for a read a viewer needs. A new route is refused until it is added to the lists above.*/
export function viewerReads(path: string, method = 'GET'): boolean {
  if (method.toUpperCase() !== 'GET') return false
  // the browser's own parser, so /stats/run/../../poll is judged by where it really goes
  const at = new URL(path, 'http://board.invalid/').pathname
  return READS.has(at) || READS_BELOW.some((p) => at.startsWith(p) && at.length > p.length)
}

/** The board, reads only. A refused call is never sent and never answers: an error reply would put
 *  a line on the screen, and nobody is there to act on it.*/
export function viewerTransport(board: BoardTransport): BoardTransport {
  return {
    relay: false,
    fetch: (path, opts) => viewerReads(path, opts?.method)
      ? board.fetch(path, opts) // not-a-board-path: the board transport this one wraps, not the browser's fetch
      : new Promise(() => {}),
  }
}

export interface Shown {
  shown: 'wait' | 'game' | 'result'
  /** The game this is about.*/
  run: string | null
  /** When that game was first seen finished; null while it is on, or with no game at all.*/
  overAt: number | null
}

export const IDLE: Shown = { shown: 'wait', run: null, overAt: null }

/** What to show after one read. `game` is null when the board has none.*/
export function nextShown(prev: Shown, game: { run: string | null, over: boolean } | null, now: number): Shown {
  if (game && !game.over) return { shown: 'game', run: game.run, overAt: null }
  const run = game ? game.run : prev.run
  // A finished game keeps its result when the board lets go of it (someone left the results).
  const overAt = prev.overAt !== null && run === prev.run ? prev.overAt : game ? now : null
  if (overAt === null) return IDLE
  return { shown: now - overAt >= RESULT_AFTER_MS ? 'result' : 'game', run, overAt }
}
