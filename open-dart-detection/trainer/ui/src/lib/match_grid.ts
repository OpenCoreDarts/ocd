// The end-of-match comparison for three or more players: the label column
// first, then a column per player. Two players keep the face-to-face layout in panes/summary.ts.
// Pure — the pane passes the chips (names, already escaped) and a raw formatter; values are
// escaped here.

type Row = [key: string, label: string, dir: number]

const esc = (s: unknown): string => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
  .replace(/>/g, '&gt;').replace(/"/g, '&quot;')

/** The seats holding the best value (dir +1: highest wins, -1: lowest). Fewer than two values,
 *  or everyone level: none — the same as the two-player "a tie bolds neither".*/
export function bestSeats(values: Array<number | null | undefined>, dir: number): number[] {
  const have = values.map((v, i) => [v, i] as const).filter(([v]) => v != null) as Array<readonly [number, number]>
  if (have.length < 2) return []
  const best = dir > 0 ? Math.max(...have.map(([v]) => v)) : Math.min(...have.map(([v]) => v))
  const at = have.filter(([v]) => v === best).map(([, i]) => i)
  return at.length === have.length ? [] : at
}

export function matchGridHtml(P: any[], rows: Row[], fmt: (p: any, k: string) => string,
  chip: (p: any, i: number) => string): string {
  const grid = 'grid-template-columns:minmax(6.5rem,auto) repeat(' + P.length + ',minmax(0,1fr))'
  const line = (cls: string, label: string, cells: string[]) =>
    '<div class="mr-row grid ' + cls + '" style="' + grid + '"><div class="mr-lbl text-xs text-ink-muted px-3">' + label + '</div>'
    + cells.join('') + '</div>'
  let html = '<div class="mr-table">' + line('mr-head', '', P.map((p, i) => '<div class="text-right px-3">' + chip(p, i) + '</div>'))
  for (const [k, label, dir] of rows) {
    const bold = new Set(bestSeats(P.map((p) => p[k]), dir))
    html += line('text-sm items-center', esc(label),
      P.map((p, i) => '<div class="mr-val text-right px-3' + (bold.has(i) ? ' font-bold' : '') + '">' + esc(fmt(p, k)) + '</div>'))
  }
  html += line('text-xs text-ink-muted', 'per leg',
    P.map((p) => '<div class="mr-val text-right px-3">' + esc((p.leg_avgs || []).join(' · ')) + '</div>'))
  return html + '</div>'
}
