/** The interface's own icons: inline SVG, drawn here, no font and no download — the board is offline.
 *
 * Real icons instead of emoji on the controls. An emoji renders
 * differently on every tablet, its width wanders, and it cannot take the button's colour. These draw
 * with `currentColor`, so an icon takes its button's ink or a tint class (`text-danger-text`).
 *
 * Static markup carries a placeholder `<i data-icon="trophy" class="...">`; hydrateIcons() swaps it for
 * the SVG once at boot, keeping its classes. Code that writes a label at run time uses setIconLabel(),
 * which leaves the node alone when the label did not change (renderView runs every poll).
 * Words stay where they were: the icon sits OUTSIDE a button's <span>, which a narrow row hides.
*/

const PATHS = {
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  hand: '<path d="M8 13V6.5a1.5 1.5 0 0 1 3 0V11m0-1V4.5a1.5 1.5 0 0 1 3 0V11m0-4.5a1.5 1.5 0 0 1 3 0V14'
    + 'a7 7 0 0 1-7 7h-.5a6 6 0 0 1-5-2.7L4.2 14.6a1.5 1.5 0 0 1 2.4-1.8L8 14.5"/>',
  flag: '<path d="M5 21V4m0 0h11l-2.5 4L16 12H5"/>',
  share: '<path d="M12 3v12M7.5 7.5L12 3l4.5 4.5M5 14v5a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-5"/>',
  bounce: '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v4M12 17.5v4M2.5 12h4M17.5 12h4'
    + 'M5.3 5.3l2.8 2.8M15.9 15.9l2.8 2.8M18.7 5.3l-2.8 2.8M8.1 15.9l-2.8 2.8"/>',
  ghost: '<path d="M5.5 20.5V10a6.5 6.5 0 0 1 13 0v10.5l-2.2-1.6-2.1 1.6-2.2-1.6-2.1 1.6-2.2-1.6z"/>'
    + '<circle cx="9.8" cy="10" r="1" fill="currentColor" stroke="none"/>'
    + '<circle cx="14.2" cy="10" r="1" fill="currentColor" stroke="none"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  turnleft: '<path d="M5 8.5a8 8 0 1 1-1 4.5M5 3.5v5h5"/>',
  turnright: '<path d="M19 8.5a8 8 0 1 0 1 4.5M19 3.5v5h-5"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/>'
    + '<circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/>',
  trophy: '<path d="M8 4h8v5a4 4 0 0 1-8 0zM8 6H5a3 3 0 0 0 3 4m8-4h3a3 3 0 0 1-3 4M12 13v4m-4 4h8m-6.5-4h5"/>',
  camera: '<path d="M4 8h3.2l1.8-2.8h6L16.8 8H20v11H4z"/><circle cx="12" cy="13.2" r="3.4"/>',
  message: '<path d="M4 5h16v11H9.5L5 20v-4H4z"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3M8.5 21h7"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.6 9.4a2.5 2.5 0 1 1 3.4 2.4c-.6.3-1 .8-1 1.5v.4"/>'
    + '<circle cx="12" cy="16.8" r="1" fill="currentColor" stroke="none"/>',
  // sliders, not a cog: a cog's teeth read as the bounce burst at button size
  settings: '<path d="M4 7h9m4 0h3M4 17h3m4 0h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.8a3.5 3.5 0 0 1 0 6.4M18 14a6.5 6.5 0 0 1 3.5 6"/>',
  repeat: '<path d="M4 11V9.5A3.5 3.5 0 0 1 7.5 6H19m-3-3l3 3-3 3M20 13v1.5a3.5 3.5 0 0 1-3.5 3.5H5'
    + 'm3 3l-3-3 3-3"/>',
  chart: '<path d="M4 20h16M7 16.5V11m5 5.5V6m5 10.5V8.5"/>',
  sparkles: '<path d="M11 3.5l1.7 4.3 4.3 1.7-4.3 1.7L11 15.5l-1.7-4.3L5 9.5l4.3-1.7z'
    + 'M18 14.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>',
  play: '<path d="M7.5 5v14l11-7z" fill="currentColor"/>',
  pause: '<path d="M8.5 5v14M15.5 5v14"/>',
  book: '<path d="M4.5 19.5V5A2 2 0 0 1 6.5 3H19v14H6.5a2 2 0 0 0-2 2.5zM19 17v4H6.5"/>',
  rotate: '<path d="M4 8h14m-4-4l4 4-4 4M20 16H6m4-4l-4 4 4 4"/>',
  shuffle: '<path d="M3 7h3c4 0 6 10 10 10h5m-3-3l3 3-3 3M3 17h3c1.6 0 2.8-1.4 3.8-3.3'
    + 'M14.2 9.4C15.1 8 16.3 7 18 7h3m-3-3l3 3-3 3"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  undo: '<path d="M9 14L4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
} as const

export type IconName = keyof typeof PATHS
export const ICON_NAMES = Object.keys(PATHS) as IconName[]

export function isIconName(name: string): name is IconName {
  return Object.prototype.hasOwnProperty.call(PATHS, name)
}

/** The SVG markup of one icon. `cls` adds classes (a tint, a size) to the base `ico`.*/
export function icon(name: IconName, cls = ''): string {
  return '<svg class="ico' + (cls ? ' ' + cls : '') + '" viewBox="0 0 24 24" fill="none" stroke="currentColor"'
    + ' stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">'
    + PATHS[name] + '</svg>'
}

/** Swap every `<i data-icon="name">` under `root` for its SVG, keeping the placeholder's classes. An
 *  unknown name is left as it is (a typo stays visible in review, it never throws at boot).*/
export function hydrateIcons(root: ParentNode = document): void {
  for (const el of Array.from(root.querySelectorAll<HTMLElement>('i[data-icon]'))) {
    const name = el.dataset.icon || ''
    if (isIconName(name)) el.outerHTML = icon(name, el.getAttribute('class') || '')
  }
}

/** An icon and a text label, written only when they changed. `side` puts the icon before the words
 *  (default) or after them ("Darts pulled ✓"). The text goes through textContent, never as markup.*/
export function setIconLabel(el: HTMLElement, name: IconName, text: string, side: 'before' | 'after' = 'before'): void {
  const key = name + '|' + side + '|' + text
  if (el.dataset.iconLabel === key) return
  el.dataset.iconLabel = key
  const words = document.createElement('span')
  words.className = 'ico-words'
  words.textContent = text
  el.innerHTML = ''
  const svg = icon(name)
  if (side === 'before') { el.insertAdjacentHTML('beforeend', svg); el.appendChild(words) }
  else { el.appendChild(words); el.insertAdjacentHTML('beforeend', svg) }
}

/** A label without an icon, through the same bookkeeping (so the next setIconLabel writes again).*/
export function setPlainLabel(el: HTMLElement, text: string): void {
  const key = '|' + text
  if (el.dataset.iconLabel === key) return
  el.dataset.iconLabel = key
  el.textContent = text
}
