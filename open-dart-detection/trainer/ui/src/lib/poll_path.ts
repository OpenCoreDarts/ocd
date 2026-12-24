/**
 * What a /poll says about this page's open correction.
 *
 * While a dart is being moved here, the board holds a pull back so the correction can land first
 * (`dirty=1`). Several pages may be open on one board, and only the page that set the hold may
 * release it, so both messages carry this page's id. A page with nothing open asks for plain
 * /poll, which leaves the hold alone.
 *
 * DOM-free on purpose: node --test drives this file directly.
*/

export interface HoldPoll {
  /** The path of the next /poll. `dirty`: a moved, unsaved dart is on this page right now.*/
  path(dirty: boolean): string
  /** The board answered the last one. Until then a release is repeated.*/
  answered(): void
}

// Not crypto.randomUUID: the board's page is plain HTTP, where browsers do not offer it.
const newId = (): string => Math.random().toString(36).slice(2, 12) || 'page'

export function holdPoll(page: string = newId()): HoldPoll {
  let holding = false          // the board may be holding a pull back for this page
  let releasing = false        // the /poll on its way says the correction is over
  return {
    path(dirty) {
      releasing = holding && !dirty
      if (dirty) holding = true
      if (!holding) return '/poll'
      return '/poll?dirty=' + (dirty ? '1' : '0') + '&page=' + page
    },
    answered() {
      if (releasing) holding = false
      releasing = false
    },
  }
}
