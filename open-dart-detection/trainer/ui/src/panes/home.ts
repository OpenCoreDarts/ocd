/**
 * Paints the home from lib/home_model's HomeView into the
 * #start markup in index.html. No data fetching here — panes/start.ts builds the view.
 *
 * Elements other panes wire by id are left alone: #user-chip (users.ts), #resume-go /
 * #resume-discard (start.ts), #show-guide (guide.ts), the bottom keys (leaderboard, stats,
 * calibrate, settings). This only shows or hides them and fills the dynamic parts.
*/
import type { HomeView } from '../lib/home_model.ts'
import { modeTitle } from '../lib/home_model.ts'
import { modeTip, RULES_FOOT } from '../lib/mode_tips.ts'
import type { LastGame } from '../lib/rematch.ts'
import type { HomeSessionView } from '../lib/practice_session.ts'

export type HomeActions = {
  /** Open a game's setup; `config` (a recent game's own settings) preselects its options.*/
  play(mode: string, config?: Record<string, unknown>): void
  again(g: LastGame): void
  help(mode: string): void
  /** Open the practice tile's game; absent where no game may be started from here
   *  (the hosted page, an online match holding the board).*/
  practise?: (mode: string, config: Record<string, unknown>) => void
  /** The 3-block session on the practice tile; absent where no game may start
   *  from here, as `practise`. `view` says whether to offer one or where the running one is.*/
  session?: {
    view: HomeSessionView | null
    start(): void
    resume(): void
    end(): void
  }
}

const el = (id: string): any => document.getElementById(id)

function node(tag: string, cls: string, text?: string): any {
  const n: any = document.createElement(tag)
  if (cls) n.className = cls
  if (text !== undefined) n.textContent = text
  return n
}

/** Quick info on a held tile; the `?` beside it still opens the full rules. */
function tipOn(b: HTMLElement, title: string, tip: string): void {
  if (!tip) return
  b.dataset.tip = tip
  b.dataset.tipTitle = title
  b.dataset.tipFoot = RULES_FOOT
}

function tile(mode: string, desc: Record<string, string>, on: HomeActions): any {
  const t = node('div', 'home-tile')
  const play = node('button', 'home-play')
  play.setAttribute('type', 'button')
  play.appendChild(node('span', 'home-tn', modeTitle(mode)))
  if (desc[mode]) play.appendChild(node('span', 'home-td', desc[mode]))
  play.onclick = () => on.play(mode)
  tipOn(play, modeTitle(mode), modeTip(mode))
  const help = node('button', 'home-help', '?')
  help.setAttribute('type', 'button')
  help.setAttribute('aria-label', 'Rules: ' + modeTitle(mode))
  help.onclick = (e: { stopPropagation?: () => void }) => { e?.stopPropagation?.(); on.help(mode) }
  t.appendChild(play); t.appendChild(help)
  return t
}

function group(g: HomeView['groups'][number], desc: Record<string, string>, on: HomeActions): any {
  const s = node('section', 'home-group' + (g.column ? ' col' : ''))
  s.setAttribute('aria-label', g.name)
  s.appendChild(node('h3', '', g.name))
  const tiles = node('div', 'home-tiles')
  for (const m of g.modes) tiles.appendChild(tile(m, desc, on))
  s.appendChild(tiles)
  return s
}

/** The practice tile: never a filled card (green fill is a game in progress),
 *  its key outlined, not the green key of Play again.*/
function practiceTile(p: NonNullable<HomeView['practice']>, on: HomeActions): any {
  const c = node('div', 'home-qtile home-practice')
  c.id = 'home-practice'
  c.appendChild(node('span', 'text-xs font-bold tracking-widest uppercase text-ink-muted', 'Last 7 days'))
  c.appendChild(node('span', 'text-sm text-ink', p.counts))
  if (p.line) c.appendChild(node('span', 'text-sm font-bold text-ink-bright', p.line))
  if (p.drill && on.practise) {
    const d = p.drill
    const b = node('button', 'home-key-outline', d.label)
    b.setAttribute('type', 'button')
    b.id = 'home-practice-go'
    b.onclick = () => on.practise!(d.mode, d.config)
    c.appendChild(b)
  }
  const sv = on.session && on.session.view
  if (sv && on.session) {
    // outlined like the focus key — the tile stays a quiet card
    const ses = on.session
    if (sv.kind === 'start') {
      c.appendChild(node('span', 'text-xs text-ink-muted', sv.preview))
      const k = node('button', 'home-key-outline', '3-block session')
      k.setAttribute('type', 'button')
      k.id = 'home-session-go'
      k.onclick = () => ses.start()
      c.appendChild(k)
    } else {
      c.appendChild(node('span', 'text-sm font-bold text-ink-bright', sv.line))
      const row = node('div', 'home-session-row')
      const k = node('button', 'home-key-outline', 'Continue session')
      k.setAttribute('type', 'button')
      k.id = 'home-session-go'
      k.onclick = () => ses.resume()
      const end = node('button', 'home-key-quiet', 'End')
      end.setAttribute('type', 'button')
      end.id = 'home-session-end'
      end.onclick = () => ses.end()
      row.appendChild(k); row.appendChild(end)
      c.appendChild(row)
    }
  }
  return c
}

export function renderHome(v: HomeView, on: HomeActions, desc: Record<string, string> = {}): void {
  const who = el('home-who-line')
  if (who) who.textContent = v.who.line || ''

  const resume = el('resume-card'), again = el('home-again'), first = el('home-firstrun')
  resume?.classList.toggle('hidden', v.quick.kind !== 'resume')
  again?.classList.toggle('hidden', v.quick.kind !== 'again')
  first?.classList.toggle('hidden', v.quick.kind !== 'first-run')
  // No dart scores without a calibration, so that is the first step and the one filled key; the guide comes second.
  const uncalibrated = v.calibrate === 'needed'
  el('firstrun-calib')?.classList.toggle('hidden', !uncalibrated)
  el('show-guide')?.classList.toggle('home-step-2', uncalibrated)
  const sub = el('home-firstrun-sub')
  if (sub) sub.textContent = uncalibrated ? 'Two steps before your first game.' : 'Train the machine that trains you.'
  if (v.quick.kind === 'again') {
    const q = v.quick
    el('home-again-title').textContent = q.title
    el('home-again-sub').textContent = q.sub
    el('home-again-past').textContent = q.past
    // nothing exact to replay (a multi-player game with nothing stored): open its setup
    // …with its own settings: a 3-player friendly reopens on the x01 tile (setup's openAs)
    el('home-again-go').onclick = () => (q.last ? on.again(q.last) : on.play(q.mode, q.config))
  }

  const rec = el('home-recents')
  if (rec) {
    const cards = v.recents.map(r => {
      const c = node('button', 'home-qtile')
      c.setAttribute('type', 'button')
      c.appendChild(node('span', 'text-base font-bold text-ink-bright', r.title))
      c.appendChild(node('span', 'text-sm text-ink-muted', r.when))
      const last = node('span', 'home-last')
      last.appendChild(node('span', '', 'last '))
      last.appendChild(node('b', 'num fig', r.last))
      c.appendChild(last)
      if (r.extra) c.appendChild(node('span', 'text-sm text-ink-muted', r.extra))
      c.onclick = () => on.play(r.mode, r.config)
      return c
    })
    if (v.practice) cards.push(practiceTile(v.practice, on))
    rec.replaceChildren(...cards)
  }

  const box = el('modes')
  if (box) {
    // A group of one or two games is a column; consecutive columns share one row.
    const out: any[] = []
    let row: any = null
    for (const g of v.groups) {
      if (g.column) {
        if (!row) { row = node('div', 'home-colrow'); out.push(row) }
        row.appendChild(group(g, desc, on))
      } else {
        row = null
        out.push(group(g, desc, on))
      }
    }
    box.replaceChildren(...out)
  }

  el('calib-start')?.classList.toggle('needed', uncalibrated)
}
