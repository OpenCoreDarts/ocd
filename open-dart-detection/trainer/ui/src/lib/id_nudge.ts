/**
 * Player ID nudges. The pure parts, testable without a browser:
 *
 * - the explainer, ONE text for every place it is shown — the Player ID screen, the roster's "?",
 *   and the hosted site's account page (which repeats it verbatim; a parity test holds them together);
 * - which player, if any, gets the result screen's "Keep this one" card;
 * - the one-time paper check for a player whose key is on this board.
*/
import { esc } from './dom.ts'
import type { IdStatus } from './player_status.ts'

/** The explainer, verbatim. The hub's account page carries the same five
 *  lines: the site's account page.*/
export const ID_EXPLAINER = {
  title: 'Your Player ID: your darts, yours forever.',
  points: [
    'Your stats survive anything: a new SD card, a new board, a new phone. Your history comes back with your 12 words.',
    'Play on another board as yourself: scan the code, and your games count for you, not for "Guest".',
    'Your name on the global leaderboard, provably yours, so nobody can claim your score.',
    'No account, no email, no password. Just 12 words that only you have.',
  ],
} as const

/** The explainer as escaped HTML: the title, then the four points as a list.*/
export function explainerHtml(): string {
  return '<p class="id-explainer-title font-bold text-ink">' + esc(ID_EXPLAINER.title) + '</p>'
    + '<ul class="id-explainer-points list-disc pl-5 mt-1 flex flex-col gap-1">'
    + ID_EXPLAINER.points.map(p => '<li>' + esc(p) + '</li>').join('')
    + '</ul>'
}

// --- the result screen's card ---
// 'Keep this one: save your Player ID (30 s)' / 'Save ID' was replaced: every
// player gets an ID when added; what is left to do is the backup.
export const NUDGE_HEAD = 'Keep this one: back up your Player ID (30 s)'
export const NUDGE_SAVE = 'Back up ID'
export const NUDGE_LATER = 'Not now'

/** A strong game, as the board's recap block says it (trainer/stats/strong_game.py).*/
export type Strong = { kinds: string[]; text: string } | null | undefined

export type NudgeSeat = {
  name: string                 // the recap's key (normalised name)
  display: string              // how the result names them
  strong: Strong
  statsOff: boolean            // this seat's Stats were off: nothing of theirs was kept
}

export type NudgeCard = { name: string; display: string; why: string }

/** A player who can be asked to save an ID: the board answered, and they have none — no key here,
 *  no guest or household pass — and did not say "Not now" in the last week. A board that
 *  cannot tell (no answer, no Player IDs on this rig) asks nobody.*/
export function canNudge(s: IdStatus | null | undefined): boolean {
  if (!s || s.nudge_snoozed) return false
  // a board-made ID not backed up yet lives only on this board: the card asks for the backup
  if (s.claimed && s.made_here && !s.backed_up) return true
  return !s.claimed && !s.guest && !s.household
}

/** The one card of a result, or null: the first seat — the one the result opened on, then
 *  the result's own order — whose game was strong, whose Stats were on, and who can be asked. Never
 *  on the hosted page (Player IDs are managed at the board).*/
export function strongNudge(seats: NudgeSeat[], status: Record<string, IdStatus | null | undefined>,
                            first: string | null, hosted: boolean): NudgeCard | null {
  if (hosted) return null
  const order = first ? [...seats.filter(s => s.name === first), ...seats.filter(s => s.name !== first)] : seats
  for (const s of order) {
    if (!s.strong || !s.strong.text || s.statsOff) continue
    if (!canNudge(status[s.name])) continue
    const multi = seats.length > 1
    return { name: s.name, display: s.display,
             why: (multi ? s.display + ': ' : '') + s.strong.text + '.' }
  }
  return null
}

// --- the paper check  ---
export const WORDS_ASK = 'Do you still have your 12 words on paper?'
export const WORDS_YES = 'Yes'
export const WORDS_HELP = 'Show me how to back up'
/** What "Show me how to back up" says. It names the board's real controls: Settings →
 *  Backup, the keys box's own label, Export now.*/
export const WORDS_HOW = [
  'This board keeps your key, not your 12 words: it cannot show them again.',
  'Words on paper: keep that paper somewhere safe. It is your backup everywhere.',
  'Paper gone: in Settings → Backup, tick "Export now also takes this board\'s key and the player keys", give it a password and tap Export now. That file puts your key on a new SD card.',
] as const

/** The check is for a player whose key is on THIS board, once. A household member's key is
 *  on their phone; a guest has a pass.*/
export function wordsCheckDue(s: IdStatus | null | undefined): boolean {
  // a board-made key is not asked: its screen offers the backup itself
  return !!s && !!s.claimed && !s.guest && !s.household && !s.words_checked && !s.made_here
}
