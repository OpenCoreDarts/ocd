/**
 * The visits sheet a tapped score card opens, on the board's own
 * screen and the hosted board page. The sheet ROLLS OVER the screen: one fixed element laid on the
 * tapped card by `placeSheet` (the same placement a hosted match page uses), so it
 * reads as the card grown open. It never takes room in any layout: nothing under or beside it moves.
 *
 * Its rows are the board's own `chalk` column for that player (x01 or Cricket); the painter is
 * the same one the hosted match and watch pages use.
 *
 * It closes on a second tap of the card, on ✕, on Escape, on its own player's next dart and when the
 * leg or the game changes. Another player's darts only repaint it.
*/
import { placeSheet, sheetFromChalk, sheetHtml, unjoinCard } from '@ocd/matchview'

const HOST_ID = 'vs-host'
let openSeat: number | null = null
let openSig = ''                 // what the board looked like when it opened: a change closes it
let lastSig = ''
let bound = false
let lastV: any = null

/** What closes the sheet: its own player's darts (the visits and darts of their chalk column, and the
 *  darts held on the board while it is their turn), the leg, the run. Another player's darts only
 *  repaint it.*/
function signature(v: any, seat: number | null): string {
  if (seat == null) return ''
  const col = v && v.chalk && Array.isArray(v.chalk.cols) ? v.chalk.cols[seat] : null
  const mine = col ? [col.n ?? '', col.darts ?? ''].join(',') : ''
  const card = cardFor(seat)
  const held = card && card.classList.contains('is-turn') && Array.isArray(v && v.held) ? v.held.length : 0
  return [v && v.run_id, v && v.chalk && v.chalk.leg, mine, held].join('|')
}

function host(): HTMLElement {
  let el = document.getElementById(HOST_ID)
  if (!el) {
    el = document.createElement('div')
    el.id = HOST_ID
    document.body.appendChild(el)
  }
  return el
}

export function closeSheet(): void {
  openSeat = null
  const el = document.getElementById(HOST_ID)
  if (el) el.innerHTML = ''
  for (const c of document.querySelectorAll('[data-vs-seat][aria-expanded="true"]')) {
    c.setAttribute('aria-expanded', 'false')
    unjoinCard(c)
  }
}

function cardFor(seat: number): HTMLElement | null {
  return document.querySelector('#match-board [data-vs-seat="' + seat + '"], #match-ui-root [data-vs-seat="' + seat + '"]')
}

function paint(): void {
  const v = lastV
  if (openSeat == null || !v || !v.chalk || !Array.isArray(v.chalk.cols)) { closeSheet(); return }
  const col = v.chalk.cols[openSeat]
  const card = cardFor(openSeat)
  if (!col || !card) { closeSheet(); return }
  const kind = v.chalk.kind === 'cricket' ? 'cricket' : 'x01'
  const el = host()
  const data = sheetFromChalk(col, kind, v.chalk.leg ?? null, (col.out ?? v.chalk.out) !== 'straight')
  // the name the card shows (a display name), not the stored one
  const shown = card.querySelector('.sc-name, .pcard-name, [data-mu="player-name"], .cr-name')
  const nm = shown && shown.textContent ? shown.textContent.trim() : ''
  if (nm) data.name = nm
  el.innerHTML = sheetHtml(data, { closeId: 'vs-close' })
  const sheet = el.firstElementChild as HTMLElement | null
  if (sheet) {
    placeSheet(sheet, card)
    const rows = sheet.querySelector('.vs-rows') as HTMLElement | null
    if (rows) rows.scrollTop = rows.scrollHeight          // the newest visit in view
  }
  card.setAttribute('aria-expanded', 'true')
}

function open(seat: number): void {
  if (openSeat === seat) { closeSheet(); return }
  closeSheet()
  openSeat = seat
  openSig = signature(lastV, seat)
  paint()
}

function bind(): void {
  if (bound) return
  bound = true
  document.addEventListener('click', (e) => {
    const t = e.target as HTMLElement | null
    if (!t) return
    if (t.closest('[data-vs-close]')) { closeSheet(); return }
    const card = t.closest('[data-vs-seat]') as HTMLElement | null
    if (card) open(Number(card.dataset.vsSeat))
  })
  document.addEventListener('keydown', (e) => {
    if (openSeat == null) return
    if (e.key === 'Escape') { closeSheet(); e.stopPropagation() }
  }, true)
  document.addEventListener('keydown', (e) => {
    const card = (e.target as HTMLElement | null)?.closest?.('[data-vs-seat]') as HTMLElement | null
    if (card && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); open(Number(card.dataset.vsSeat)) }
  })
  window.addEventListener('resize', () => { if (openSeat != null) paint() })
}

/** Called on every render, after the cards are painted.*/
export function syncVisitsSheet(v: any): void {
  bind()
  lastV = v
  if (openSeat == null) return
  lastSig = signature(v, openSeat)
  if (lastSig !== openSig) { closeSheet(); return }        // a dart landed, a leg or game changed
  paint()
}
