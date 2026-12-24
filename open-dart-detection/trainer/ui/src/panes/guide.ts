/** How-to-train guide pane.*/
import { $ } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'

export function init(): void {
  const close = () => { hideScreen('guide') }
  $('guide-x')!.onclick = close
  $('show-guide')!.onclick = () => {
    showScreen('guide')
    const g = $('guide')
    if (g) g.scrollTop = 0
  }
}
