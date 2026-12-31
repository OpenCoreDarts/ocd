/**
 * "Follow on a phone" (#follow-pane): the code that opens a tournament on somebody's own phone
 * (app/follow.ts). LAN only: the code holds the board's address at home.
 */
import { $ } from '../lib/dom'
import { boardJson } from '../lib/api'
import { hideScreen, showScreen } from '../app/panes'

interface Code { url?: string; qr_png?: string | null }

export async function openFollowCode(tid: string): Promise<void> {
  const img = $('follow-code-img') as HTMLImageElement
  img.classList.add('hidden')
  $('follow-code-msg').textContent = ''
  $('follow-code-url').textContent = ''
  showScreen('follow-pane')
  const out = await boardJson<Code>('/follow?tournament=' + encodeURIComponent(tid))
  if (!out.ok || !out.body?.url) {
    $('follow-code-msg').textContent = 'The board did not answer. Close this and try again.'
    return
  }
  if (!out.body.qr_png) {                               // this board can not draw a code
    $('follow-code-msg').textContent = 'Type this address into the phone:'
    $('follow-code-url').textContent = out.body.url
    return
  }
  $('follow-code-url').textContent = out.body.url
  img.src = out.body.qr_png
  img.classList.remove('hidden')
}

export function init(): void {
  $('follow-close').onclick = () => hideScreen('follow-pane')
}
