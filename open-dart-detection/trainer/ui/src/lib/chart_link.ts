/** The checkout chart — the board serves it at /checkout-chart. A hosted
 * page is not on the board's own address, so there the link opens the public copy kept beside the
 * trainer guide. */
export const CHART_HREF = '/checkout-chart'
export const HOSTED_CHART_HREF = '/trainer/checkout-chart.html'

export function chartLinks(html: string, hosted: boolean): string {
  return hosted ? html.split('href="' + CHART_HREF + '"').join('href="' + HOSTED_CHART_HREF + '"') : html
}
