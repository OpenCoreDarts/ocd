/** The twenty-three screens, as data. No DOM. (Twenty-two full screens and one card over them: the
 * Player ID how-to.)

 * `app/pane_nav.ts` presses `exit` for Escape and the back key. `app/panes.ts`
 * showScreen/hideScreen is the only code that shows or hides a pane root, and it
 * adds `flex` only when `flex` is true — that is what each root does today.
 *
 * The markup stays in index.html. Heads are not one widget: the ids in `head`
 * are the extra controls that sit in the head row. A step inside a screen
 * (#orient-back, #claim-import-back) is not an exit. The bull-off is absent on
 * purpose: it has no way out. tournaments-root is a view switch, not a screen: its
 * own steps (a cup, its draw order) reach the back key and Escape through
 * pane_nav's setViewNav.
*/

export interface Screen {
  /** Pane root id.*/
  pane: string
  /** The one way out. pane_nav presses this button.*/
  exit: string
  /** Show adds `flex` and hide removes it.*/
  flex: boolean
  /** Other controls in the head row, besides the exit.*/
  head?: readonly string[]
  /** What is different about this screen's chrome.*/
  note: string
}

export const SCREENS: readonly Screen[] = [
  {
    pane: 'lb-pane', exit: 'lb-close', flex: false, head: ['lb-fb'],
    note: 'Feedback sits in the head beside the close button. Show does not add flex.',
  },
  {
    pane: 'help-pane', exit: 'help-close', flex: true,
    note: 'Rules. The head is the title and the close button.',
  },
  {
    pane: 'guide', exit: 'guide-x', flex: false,
    note: 'How to train. The root only toggles hidden; the page scrolls itself.',
  },
  {
    pane: 'settings-pane', exit: 'settings-close', flex: true,
    note: 'The head is the title and the close button. The root gains flex.',
  },
  {
    pane: 'setup-pane', exit: 'setup-cancel', flex: true, head: ['setup-settings'],
    note: 'The head holds Settings. Cancel is the way out and lives in the bottom bar.',
  },
  {
    pane: 'stats-pane', exit: 'stats-close', flex: true, head: ['stats-who'],
    note: 'The player switch sits in the head between the title and the close button.',
  },
  {
    pane: 'calib-pane', exit: 'calib-close', flex: true, head: ['calib-fb'],
    note: 'The close button starts hidden and appears when the solve finishes. Escape stays while it has no box. Feedback sits in the head beside it; the one action sits in #calib-actions under the work.',
  },
  {
    pane: 'cameras-pane', exit: 'cameras-close', flex: true, head: ['cam-fb'],
    note: 'The calibration layout: Feedback sits in the head beside the close button; one status cell tops #cam-scroll, and #cam-actions (one primary) sits right under the work.',
  },
  {
    pane: 'abandon-pane', exit: 'abandon-no', flex: true,
    note: 'Cancel is the way out, left of Abandon.',
  },
  {
    pane: 'follow-pane', exit: 'follow-close', flex: false,
    note: 'The code with which a phone follows a tournament. The close button is the way out. LAN only.',
  },
  {
    pane: 'join-pane', exit: 'join-close', flex: false,
    note: 'Add a player to a running Party 501. The close button is the way out; a tap on a name joins and closes. LAN only.',
  },
  {
    pane: 'game-players-pane', exit: 'game-players-close', flex: false,
    note: 'Everybody in a running Party 501: sit out, come back, add a player, end the game for the places. The close button is the way out.',
  },
  {
    pane: 'fb-pane', exit: 'fb-close', flex: true,
    note: 'Cancel is the way out, left of Send.',
  },
  {
    pane: 'reports-pane', exit: 'reports-close', flex: true,
    note: 'Your reports (#feedback): the board\'s last reports, finished on a PC. Each card saves its own words; the close button is the way out. LAN only.',
  },
  {
    pane: 'orient-pane', exit: 'orient-close', flex: true, head: ['orient-fb'],
    note: 'Cancel is the way out. #orient-back is a step inside the screen, not an exit. Feedback sits in the head.',
  },
  {
    pane: 'guest-pane', exit: 'guest-close', flex: false,
    note: 'Cancel is the way out. The root only toggles hidden.',
  },
  {
    pane: 'claim-pane', exit: 'claim-close', flex: false,
    note: 'The ✕ sits in the head row and shows on the start step only. On the words, import and approve steps it is hidden, so Escape stays. #claim-import-back is a step, not the exit.',
  },
  {
    pane: 'callouts-pane', exit: 'callouts-close', flex: false,
    note: 'Opened from Play, from a party game\'s options and from Settings. The head is the title and the close button; each row records, plays and deletes on its own. LAN only.',
  },
  {
    pane: 'user-pane', exit: 'user-close', flex: false,
    note: 'Players. The root only toggles hidden.',
  },
  {
    pane: 'howto-pane', exit: 'howto-close', flex: false,
    note: 'The Player ID how-to: a small card over the Player ID screen or Players, never a page. Its ✕ is the only way out; it sits above them, so Escape and back close the card and nothing under it.',
  },
  {
    pane: 'big-pane', exit: 'big-close', flex: false,
    note: 'The photo of each 180, opened from a row of the 180s board above the leaderboards. Its close button shows them again.',
  },
  {
    pane: 'summary-pane', exit: 'summary-close', flex: false,
    note: 'Game over. The close button is the way out. Share, Leaderboards, rematch and Back to room stay on the page.',
  },
  {
    pane: 'play-opts-pane', exit: 'play-opts-cancel', flex: false, head: ['play-opts-settings'],
    note: 'Play compact game options. Settings sits in the head beside the close button. Cancel / ✕ returns to Play home. No player slots.',
  },
  {
    pane: 'sharing-pane', exit: 'sharing-cancel', flex: true,
    note: 'May this player’s games leave the board? Two answers drawn alike in the card, Cancel alone in the bar: it answers nothing and starts nothing.',
  },
  {
    pane: 'pin-pane', exit: 'pin-close', flex: true,
    note: 'Guest PIN pad. Local unlock for leave-Play / Settings / Calibration / key delete. Hosted never shows it.',
  },
]

const BY_PANE = new Map(SCREENS.map(s => [s.pane, s]))

export function screenByPane(pane: string): Screen | undefined {
  return BY_PANE.get(pane)
}

/** pane id, exit id. The order is the order screens were registered.*/
export const EXITS: ReadonlyArray<readonly [pane: string, exit: string]> =
  SCREENS.map(s => [s.pane, s.exit] as const)
