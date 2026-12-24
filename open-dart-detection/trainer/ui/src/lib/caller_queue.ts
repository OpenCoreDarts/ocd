/**
 * Tablet call queue. Pure: no audio, no DOM.
 *
 * A call is stale when now - ts is greater than 3 s (exactly 3 is still fresh).
 * Stale calls are dropped on arrival and again in next, so a burst that waited
 * for the first tap does not play. Empty clips are a clear, not a phrase.
 * The newest run is the last non-null run_id passed to accept, not a string sort.
*/

const STALE_S = 3

function stale(ts: number, nowS: number): boolean {
  return nowS - ts > STALE_S
}

export interface CallEvent {
  cid: number
  clips: string[]
  sinks: string[]
  volume: number
  /** Which voice speaks (a board with two installed). Absent on a board before 0.11.20.*/
  voice?: string | null
  visit: number | null
  replaces: number | null
  run_id: string | null
  ts: number
}

export class CallQueue {
  #seen = new Set<number>()
  #seenRuns = new Set<string>()
  #q: CallEvent[] = []
  #newest: string | null = null

  accept(ev: CallEvent, nowS: number): void {
    if (this.#seen.has(ev.cid)) return
    this.#seen.add(ev.cid)

    const run = ev.run_id
    if (run != null) {
      if (run !== this.#newest) {
        // Seen before and no longer newest: a replay of the previous game.
        if (this.#seenRuns.has(run)) return
        this.#newest = run
        this.#q = this.#q.filter((item) => item.run_id === run)
      }
      this.#seenRuns.add(run)
    }

    // A late call is dropped whole. It must not clear a phrase still inside the window.
    // A new run_id above has already retired the previous game.
    if (stale(ev.ts, nowS)) return

    if (ev.replaces != null) {
      const drop = ev.replaces
      this.#q = this.#q.filter((item) => item.cid !== drop)
    }

    if (ev.clips.length === 0) return
    if (!ev.sinks.includes('tablet')) return
    this.#q.push(ev)
  }

  next(nowS: number): CallEvent | null {
    this.#q = this.#q.filter((item) => !stale(item.ts, nowS))
    return this.#q.shift() ?? null
  }
}
