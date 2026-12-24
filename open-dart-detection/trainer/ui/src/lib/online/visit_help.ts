/**
 * The ? help's part about the other player's visit pictures.
 *
 * Over the board the visit viewer carries no hint line any more — the ◀ ▶ arrows and the pills say
 * what they do, and the space goes to the picture — so the one thing they do not say, that a tap
 * on the picture shows the drawn board, lives here. Only on the hosted page (the pictures reach a
 * board through the hosted page's live lane; the LAN page never shows them), and only from the game's
 * own ? button, not from a game's rules on the start screen.
*/
export const VISIT_PICTURES_HELP = `
    <h3 class="font-bold mt-4">Their visit's pictures</h3>
    <p class="mt-1">While another player checks their darts, their pictures cover your board: dart 1, 2, 3 and their whole board. Step through them with ◀ ▶ or tap a dart's button under the picture; the lit one is shown.</p>
    <p class="mt-1">Tap the picture, or <b>Board</b> at the top, to see the drawn board. The pictures go when they pull their darts.</p>`

/** On the board's own page in an online match: where the opponent's darts are. The
 * line beside the online banner went with the banner: the turn is said
 * once, by the status cell, and this is the game's own help.*/
export function matchPageHelp(url: string): string {
  const bare = (url || '').replace(/^https?:\/\//, '')
  if (!bare) return ''
  const href = /^https?:\/\//.test(url) ? url : 'https://' + bare
  const esc = (t: string) => t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
  return `
    <h3 class="font-bold mt-4">Opponent’s darts</h3>
    <p class="mt-1">This board’s screen never shows the other player’s close-ups. The match page does: <a class="text-accent-text font-semibold underline" href="${esc(href)}" target="_blank" rel="noopener">${esc(bare)}</a></p>`
}

/** The rules for the game being played: the visit pictures' part on the hosted page, the match
 *  page's link on the board's own page while it plays an online match.*/
export function inGameRulesHtml(rules: string, hosted: boolean, playUrl = ''): string {
  if (hosted) return rules + VISIT_PICTURES_HELP
  return rules + (playUrl ? matchPageHelp(playUrl) : '')
}
