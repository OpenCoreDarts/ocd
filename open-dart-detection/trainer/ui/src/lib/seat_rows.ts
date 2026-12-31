/** Per-player answers (a handicap's own rules, a Killer number): one row per player, so a full party
 *  still reads as a list. On a phone the switches stand beside the name and a choice of several keys
 *  goes on a line of its own below.*/
import { seatAnswers, seatChoices, seatOpts } from './setup_schema.ts'
import type { Ctx, ModeSetup } from './setup_schema.ts'

/** A key that says whether it is chosen, at a thumb's 44 px.*/
export function segBtn(label: string, on: boolean, small = false): HTMLButtonElement {
  const b = document.createElement('button')
  b.type = 'button'
  b.className = (small ? 'min-h-[44px] px-2.5 rounded-theme text-xs font-bold ' : 'min-h-[44px] px-3 rounded-theme text-sm font-bold ')
    + (on ? 'bg-accent text-accent-contrast' : 'bg-surface-2')
  b.setAttribute('aria-pressed', on ? 'true' : 'false')
  b.textContent = label
  return b
}

/** Null when the mode asks the players nothing now. `answer` gets an option's whole row.*/
export function seatRows(s: ModeSetup, c: Ctx, names: string[],
  answer: (id: string, row: (string | number)[]) => void): HTMLElement | null {
  const opts = seatOpts(s, c)
  if (!opts.length) return null
  const answers = seatAnswers(s, c)
  const wrap = document.createElement('div')
  wrap.className = 'flex flex-col gap-2'
  wrap.dataset.playSeats = opts.map(o => o.id).join(' ')
  names.forEach((name, i) => {
    const card = document.createElement('div')
    card.className = 'rounded-theme bg-surface-1 px-3 py-1.5 flex flex-wrap items-center gap-x-3 gap-y-1'
    const nm = document.createElement('div')
    nm.className = 'font-bold text-sm truncate flex-1 min-w-[7rem]'
    nm.textContent = name
    const keys = document.createElement('div')
    keys.className = 'contents sm:flex sm:flex-wrap items-center gap-x-3 gap-y-1'
    card.append(nm, keys)
    for (const o of opts) {
      const choices = seatChoices(o, answers[o.id], i)
      const set = (v: string | number) => {
        const row = [...answers[o.id]]
        row[i] = v
        answer(o.id, row)
      }
      if (o.kind === 'pick') {
        const sel = document.createElement('select')
        sel.className = 'min-h-[44px] px-3 rounded-theme bg-surface-2 text-base font-bold'
        sel.setAttribute('aria-label', name + ' ' + o.label.toLowerCase())
        for (const ch of choices) {
          const op = document.createElement('option')
          op.value = String(ch.v)
          op.textContent = ch.label
          op.selected = String(ch.v) === String(answers[o.id][i])
          sel.appendChild(op)
        }
        sel.onchange = () => {
          const hit = choices.find(ch => String(ch.v) === sel.value)
          if (hit) set(hit.v)
        }
        keys.appendChild(sel)
      } else if (o.kind === 'toggle') {
        const on = answers[o.id][i] === 'on'
        const b = segBtn(o.label, on, true)
        b.setAttribute('aria-label', name + ' ' + o.label.toLowerCase())
        b.onclick = () => set(on ? 'off' : 'on')
        keys.appendChild(b)
      } else {
        const row = document.createElement('div')
        row.className = 'flex flex-wrap gap-1 order-last sm:order-none'
        row.setAttribute('aria-label', name + ' ' + o.label.toLowerCase())
        for (const ch of choices) {
          const b = segBtn(ch.label, String(ch.v) === String(answers[o.id][i]), true)
          b.onclick = () => set(ch.v)
          row.appendChild(b)
        }
        keys.appendChild(row)
      }
    }
    wrap.appendChild(card)
  })
  return wrap
}
