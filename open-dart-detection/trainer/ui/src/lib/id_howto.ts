/**
 * The Player ID how-to, in place: a quiet "How does this work?" on the
 * Player ID screen and in Players opens one small card over the screen, never a page.
 *
 * Every control the steps name is the board's own label: Players' Add and Type my 12 words,
 * the row's Back up ID / Save ID, Show my 12 words, I wrote them down, Create my player ID,
 * Guest pass (QR), Personal archive, Choose the file, Restore this file. The board names no
 * separate app. Pure: no DOM.
*/
import type { ClaimState } from './claim_view.ts'
import { esc } from './dom.ts'

export const ID_HOWTO = {
  link: 'How does this work?',
  title: 'Your Player ID — how it works',
  steps: [
    {
      head: 'Make one here.',
      text: 'Players → type your name → Add → tap Back up ID beside it → Show my 12 words. Write them on paper,'
        + ' then tap I wrote them down: that paper is your ID. (A name that shows Save ID: tap it, then'
        + ' Create my player ID.)',
    },
    {
      head: 'Play on another board.',
      text: 'There, open Players → Guest pass (QR) and scan the code with your phone\'s Player ID app.'
        + ' You play under your own name.',
    },
    {
      head: 'A second board?',
      text: 'Players → type your name → Type my 12 words, and type your 12 words once.',
    },
    {
      head: 'What stays where.',
      text: 'Your games follow your ID on every board you live at. Once you have backed up, no board keeps your 12 words.',
    },
    {
      head: 'Moving to another board?',
      text: 'Player ID → More → Personal archive saves your games. On the other board, Choose the file'
        + ' and Restore this file with your archive key. The full guide is at ocdarts.com/ocd/player-id.html.',
    },
  ],
} as const

/** The step that fits a Player ID screen's state (1-based), or 0 where none does (the Players list):
 *  the card always shows all five steps; this one is marked and scrolled to. Step 5 is never the mark.*/
export function howtoStepFor(state: ClaimState | null | undefined): number {
  switch (state) {
    case 'none': case 'made': return 1
    case 'closed': case 'guest': case 'ended_guest': return 2
    case 'made_backed': case 'key': case 'household': return 4
    default: return 0
  }
}

/** The five steps as escaped HTML list items; `fit` (1-based) carries `data-fit`.*/
export function howtoStepsHtml(fit = 0): string {
  return ID_HOWTO.steps.map((s, i) => '<li class="howto-step"' + (i + 1 === fit ? ' data-fit="1"' : '') + '>'
    + '<b>' + esc(s.head) + '</b> ' + esc(s.text) + '</li>').join('')
}
