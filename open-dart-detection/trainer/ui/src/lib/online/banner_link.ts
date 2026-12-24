/** The match-page link beside the online banner. On the board's own screen it says why to open
 *  it: that page shows the opponent's close-ups, this one never does.*/
export function bannerLinkText(url: string, hosted: boolean): string {
  const bare = (url || '').replace(/^https?:\/\//, '')
  if (!bare) return ''
  return hosted ? bare : 'Opponent’s darts: ' + bare
}
