import { themeColor } from '../lib/theme'

// Board-diagram semantics — FIXED across themes (root --ring-* in
// styles/theme.css; a double is red in every theme). Getters keep
// RING_COL[p.ring] indexing working while sourcing from the stylesheet.
export const RING_COL: Record<string, string> = {
  get triple() { return themeColor('ring-triple') },
  get double() { return themeColor('ring-double') },
  get single() { return themeColor('ring-single') },
  get bull()   { return themeColor('ring-bull') },
  get '25'()   { return themeColor('ring-bull') },
  get miss()   { return themeColor('ring-miss') },
}
