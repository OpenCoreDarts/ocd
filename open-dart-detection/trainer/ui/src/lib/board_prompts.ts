/**
 * The decisions and the words behind four moments the
 * tablet got wrong, kept pure so node tests pin them.
 *
 *  - abandonStep: New game asks to abandon only a game that is RUNNING on the board, decided from
 *    a fresh /status — never from the tab's cached mode (a tab idle for an hour asked to abandon
 *    a game the board had released long before).
 *  - Latest: only the newest of several in-flight asks may act (a slow /status answering after a
 *    newer tap had already started the game flashed the abandon screen over it).
 *  - disputePrompt: the PULL prompt in plain words, and once the board's 60 s re-read went
 *    unanswered, the way out said outright.
 *  - clearVisitLine: Clear visit says it is checking, then what it found.
 *  - reviewVerbsOffered: no ➕ Dart / 💥 / 👻 on a game that is over.
*/

/** What /status says about the board's game, as far as these decisions need it.*/
export interface BoardGame {
  mode?: string | null
  state?: unknown
  is_over?: boolean | null
}

/** 'run' = nothing to abandon, go on; 'release' = a finished game, let it go without asking;
 *  'ask' = a game is running, ask first. `fresh` is /status's answer, or null when it could not be
 *  asked (offline): then the last view the tab had decides, and a known game is asked about.*/
export type AbandonStep = 'run' | 'release' | 'ask' | 'drop'

/** `starting`: a game start is in flight, or began while the ask waited for /status (st.STARTING,
 *  or st.START_UNTIL moved). An ask that answers then is stale — its /status was read before the start — and does nothing ('drop'):
 *  neither the question over the new game nor a second run of its `then`.*/
export function abandonStep(fresh: BoardGame | null, lastView: BoardGame | null,
                            starting = false): AbandonStep {
  if (starting) return 'drop'
  const g = fresh ?? lastView
  if (!g) return 'run'
  const hasGame = g.mode != null || !!g.state
  if (!hasGame) return 'run'
  if (g.is_over) return 'release'
  return 'ask'
}

/** Newest-wins token: `next()` when an ask starts, `current(n)` after every await.*/
export class Latest {
  private n = 0
  next(): number { return ++this.n }
  current(n: number): boolean { return n === this.n }
}

// Short instructions at the title size. The key beside the cell is "🖐 Pulled — re-sync";
// the prompt names it by its first word. The pull first, the cameras last.
export const PROMPT_PULL = 'Pull your darts, then tap 🖐 Pulled'
export const PROMPT_UNANSWERED = 'The board still sees darts — pull ALL, then tap 🖐 Pulled'
export const PROMPT_STALE = '⚠ Board not empty — pull ALL darts, then tap 🖐 Pulled (stuck? 📷 Cameras)'
export const PROMPT_BULL = 'Pull your dart — tap 🖐 Pulled only if the board missed it'
export const DISPUTE_PROMPTS = [PROMPT_PULL, PROMPT_UNANSWERED, PROMPT_STALE, PROMPT_BULL]

export function disputePrompt(o: { bull?: boolean, suspect?: boolean, unanswered?: boolean }): string {
  if (o.bull && !o.suspect) return PROMPT_BULL
  if (o.suspect) return PROMPT_STALE
  if (o.unanswered) return PROMPT_UNANSWERED
  return PROMPT_PULL
}

export const CLEAR_CHECKING = 'checking the board…'
export const CLEAR_DIRTY = 'board not empty — pull the remaining darts, then throw again'
export const CLEAR_DONE = 'visit cleared — same player throws again'

/** The line after /review/clear answered: `v` is its reply (null = it failed, req() said why).*/
export function clearVisitLine(v: { warning?: string | null } | null): string | null {
  if (!v) return null
  return v.warning ? CLEAR_DIRTY : CLEAR_DONE
}

/** ➕ Dart / 💥 Bounce / 👻 Phantom create or remove darts of a visit: none is offered once the game
 *  is over. A game ended by a dart still on the card (preview_over) keeps them — that dart may be
 *  the phantom, and a miss thrown before it still goes in front of it.*/
export function reviewVerbsOffered(v: { is_over?: boolean | null } | null | undefined): boolean {
  return !(v && v.is_over)
}
