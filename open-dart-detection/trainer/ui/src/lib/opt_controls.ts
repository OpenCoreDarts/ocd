/** The setup schema's four controls as markup, for every screen in the setup shell (`.su-row`). */
import { esc } from './dom.ts'
import { shownChoices } from './setup_schema.ts'
import type { Ctx, Opt, Values } from './setup_schema.ts'

/** One answer of a segmented control: a radio in a radiogroup, filled when chosen.*/
export function radio(label: string, attrs: string, on: boolean, title = ''): string {
  return '<button type="button" role="radio" aria-checked="' + on + '" ' + attrs + (on ? ' class="on"' : '')
    + (title ? ' title="' + title + '"' : '') + '>' + label + '</button>'
}

/** `prefix` goes before every id, so two screens can draw the same option.*/
export function optHtml(o: Opt, c: Ctx, prefix: string): string {
  const v = c.values[o.id], id = prefix + o.id
  const note = '<div class="su-note" id="' + id + '-note">' + esc(o.note ? o.note(c) : '') + '</div>'
  const unit = o.unit ? '<span class="su-unit">' + esc(o.unit) + '</span>' : ''
  if (o.kind === 'seg') {
    return '<div class="su-row"><span class="su-lbl">' + esc(o.label) + '</span>'
      + '<div class="su-seg" role="radiogroup" aria-label="' + esc(o.label) + '" data-opt="' + o.id + '"' + (o.wrap ? ' data-wrap="1"' : '') + '>'
      + shownChoices(o, c).map((ch) => radio(esc(ch.label), 'data-v="' + esc(String(ch.v)) + '"', String(ch.v) === String(v))).join('')
      + '</div>' + unit + '</div>' + note
  }
  if (o.kind === 'step') {
    return '<div class="su-row"><span class="su-lbl">' + esc(o.label) + '</span><div class="su-step">'
      + '<button type="button" id="' + id + '-dec" data-step="' + o.id + '" data-d="-1" aria-label="' + esc(o.label) + ': one fewer"'
      + (Number(v) <= o.min ? ' disabled' : '') + '>−</button>'
      + '<span id="' + id + '-val" role="status" aria-label="' + esc(o.label) + '">' + esc(String(v)) + '</span>'
      + '<button type="button" id="' + id + '-inc" data-step="' + o.id + '" data-d="1" aria-label="' + esc(o.label) + ': one more"'
      + (Number(v) >= o.max ? ' disabled' : '') + '>+</button>'
      + '</div>' + unit + '</div>' + note
  }
  if (o.kind === 'toggle') {
    const can = !o.enabled || o.enabled(c)       // locked = shown off, whatever was wished
    return '<label class="su-row su-toggle' + (can ? '' : ' is-locked') + '"><span>' + esc(o.label) + '</span>'
      + '<input type="checkbox" role="switch" class="su-switch" id="' + id + '" data-toggle="' + o.id + '"'
      + (v && can ? ' checked' : '') + (can ? '' : ' disabled') + '></label>' + note
  }
  return '<label class="su-text"><span>' + esc(o.label) + '</span>'
    + '<input id="' + id + '-in" data-text="' + o.id + '" inputmode="text" autocomplete="off" placeholder="'
    + esc(o.placeholder) + '" value="' + esc(String(v || '')) + '"></label>' + note
}

/** An answer can show or hide other rows, and what stood under the finger is another one's key then.
 *  The second tap of a double tap is no answer to it.*/
const SECOND_TAP_MS = 400
const guarded = new WeakSet<HTMLElement>()
const rowOf = (t: EventTarget | null): string => {
  const el = (t as HTMLElement | null)?.closest?.<HTMLElement>('[data-opt],[data-step],[data-toggle],[data-text]')
  return el?.dataset.opt || el?.dataset.step || el?.dataset.toggle || el?.dataset.text
    || ((t as HTMLElement | null)?.closest?.('button') ? 'player' : '')      // a player's own row
}
export function guardSecondTap(root: HTMLElement): void {
  if (guarded.has(root) || !root.addEventListener) return
  guarded.add(root)
  let last = { row: '', at: 0, x: 0, y: 0 }
  root.addEventListener('click', (ev) => {
    const row = rowOf(ev.target)
    if (!row) return
    const near = Math.hypot(ev.clientX - last.x, ev.clientY - last.y) < 24
    if (near && row !== last.row && ev.timeStamp - last.at < SECOND_TAP_MS) {
      ev.preventDefault()
      ev.stopPropagation()
      return
    }
    last = { row, at: ev.timeStamp, x: ev.clientX, y: ev.clientY }
  }, true)
}

/** Every control drawn into `root` answers through `answer`; the caller stores it and redraws.*/
export function wireOpts(root: HTMLElement, values: Values,
  answer: (id: string, raw: unknown, kind: Opt['kind']) => void): void {
  guardSecondTap(root)
  for (const b of root.querySelectorAll<HTMLElement>('.su-seg[data-opt]>button')) {
    b.onclick = () => answer((b.parentElement as HTMLElement).dataset.opt!, b.dataset.v, 'seg')
  }
  for (const b of root.querySelectorAll<HTMLElement>('[data-step]')) {
    b.onclick = () => answer(b.dataset.step!, Number(values[b.dataset.step!]) + Number(b.dataset.d), 'step')
  }
  for (const b of root.querySelectorAll<HTMLInputElement>('[data-toggle]')) {
    b.onchange = () => answer(b.dataset.toggle!, b.checked, 'toggle')
  }
  for (const b of root.querySelectorAll<HTMLInputElement>('[data-text]')) {
    b.oninput = () => answer(b.dataset.text!, b.value, 'text')
  }
}
