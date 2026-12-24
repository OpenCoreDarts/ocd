/**
 * The question screen (#sharing-pane): may this player's games leave the board, and may their scores
 * be on the Global board? The words are lib/sharing.ts. One question to one player at a time, Yes and
 * No drawn alike, Cancel answers nothing.
*/
import { $ } from '../lib/dom'
import { boardPost, type BoardResult } from '../lib/api'
import { hideScreen, showScreen } from '../app/panes'
import { isHostedSession } from '../lib/online/hosted_player'
import { type Asked, type Open, type Sending, globalQuestion, question, withAnswers } from '../lib/sharing'

/** The next question's buttons wait this long, so a double tap on one answer never gives another.*/
const NEXT_WAIT_MS = 700

type OnAnswer = (asked: Step, yes: boolean) => void

let settle: ((got: Asked) => void) | null = null

function choices(): HTMLButtonElement[] {
  return [$('sharing-yes') as HTMLButtonElement, $('sharing-no') as HTMLButtonElement]
}

function lines(id: string, texts: string[]): void {
  $(id).replaceChildren(...texts.map((t) => {
    const li = document.createElement('li')
    li.textContent = t
    return li
  }))
}

/** One question to one player. Both are asked on this screen, the same way.*/
type About = 'sending' | 'global'
type Step = { name: string; about: About }

const PATH = { sending: '/roster/sharing', global: '/roster/global' } as const

function answerBody(q: Step, yes: boolean): Record<string, unknown> {
  return q.about === 'sending' ? { player: q.name, yes } : { player: q.name, show: yes }
}

function rowOf(body: unknown, name: string): { name: string; sharing?: string; global?: string } | undefined {
  const rows = (body as { players?: Array<{ name: string; sharing?: string; global?: string }> } | undefined)?.players
  return rows?.find(p => p.name.trim().toLowerCase() === name.trim().toLowerCase())
}

/** Ask, store the answer, and say whether this player has the question about Global next.*/
function askOne(q: Step, step: string, sending: Sending, wait: boolean, onAnswer?: OnAnswer):
    Promise<{ got: Asked; globalNext: boolean }> {
  const text = q.about === 'sending' ? question(q.name, sending, isHostedSession()) : globalQuestion(q.name, sending)
  $('sharing-head').textContent = text.head
  $('sharing-step').textContent = step
  $('sharing-lead').textContent = text.lead
  lines('sharing-yes-lines', text.yes.lines)
  lines('sharing-no-lines', text.no.lines)
  $('sharing-foot').textContent = text.foot
  const msg = $('sharing-msg')
  msg.textContent = ''
  msg.classList.remove('is-err')
  const [yes, no] = choices()
  yes.textContent = text.yes.label
  no.textContent = text.no.label
  const free = (on: boolean) => { for (const b of [yes, no]) b.disabled = !on }
  free(!wait)
  if (wait) setTimeout(() => free(true), NEXT_WAIT_MS)
  $('sharing-body').scrollTop = 0
  return new Promise((done) => {
    const finish = (got: Asked, globalNext = false) => { settle = null; done({ got, globalNext }) }
    settle = finish
    const say = async (ok: boolean) => {
      free(false)
      const out = await boardPost(PATH[q.about], answerBody(q, ok))
      if (settle !== finish) return                    // Cancel came first
      if (out.ok) {
        if (onAnswer) onAnswer(q, ok)
        finish('answered', q.about === 'sending' && ok && rowOf(out.body, q.name)?.global === 'ask')
        return
      }
      if (out.status === 403 || out.status === 404) { finish('refused'); return }
      free(true)
      msg.textContent = 'Not saved: ' + (out.detail || 'the board did not answer') + '. Try again.'
      msg.classList.add('is-err')
    }
    yes.onclick = () => { void say(true) }
    no.onclick = () => { void say(false) }
  })
}

/** Ask these players, one after the other: a yes to sending is followed by the question about the
 *  Global board. Resolves at the first Cancel; answers already given stay.*/
export async function askOpen(open: Open, onAnswer?: OnAnswer): Promise<Asked> {
  if (settle) settle('cancelled')                       // a question still open was for something else
  const people: Step[] = [...open.players.map((name): Step => ({ name, about: 'sending' })),
                          ...open.global.map((name): Step => ({ name, about: 'global' }))]
  showScreen('sharing-pane')
  let got: Asked = 'answered'
  for (let i = 0; i < people.length && got === 'answered'; i++) {
    const step = people.length > 1 ? (i + 1) + ' of ' + people.length : ''
    const first = await askOne(people[i], step, open.sending, i > 0, onAnswer)
    got = first.got
    if (first.globalNext) {
      got = (await askOne({ name: people[i].name, about: 'global' }, step, open.sending, true, onAnswer)).got
    }
  }
  hideScreen('sharing-pane')
  return got
}

export function askSharing(names: string[], sending: Sending, onAnswer?: OnAnswer): Promise<Asked> {
  return askOpen({ players: names, global: [], sending }, onAnswer)
}

export function askGlobal(name: string, sending: Sending, onAnswer?: OnAnswer): Promise<Asked> {
  return askOpen({ players: [], global: [name], sending }, onAnswer)
}

/** A start that waits for open answers (lib/sharing withAnswers) on this screen. null = Cancel.*/
export function startWithAnswers<T>(send: (canAsk: boolean) => Promise<BoardResult<T>>): Promise<BoardResult<T> | null> {
  return withAnswers(send, (open) => askOpen(open))
}

/** Right after a name was added (`body`: the board's answer to POST /roster): ask, once.*/
export async function askAfterAdding(body: unknown, name: string): Promise<void> {
  const sending = (body as { sending?: Sending } | undefined)?.sending
  const row = rowOf(body, name)
  if (!sending || !row) return
  if (row.sharing === 'ask') await askSharing([row.name], sending)
  else if (row.sharing === 'yes' && row.global === 'ask') await askGlobal(row.name, sending)
}

export function initSharing(): void {
  $('sharing-cancel').onclick = () => { if (settle) settle('cancelled'); else hideScreen('sharing-pane') }
}
