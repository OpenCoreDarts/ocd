/**
 * The Personal archive step. LAN build only: the hub build aliases
 * virtual:archive-step to archive_step_none.ts, so this file's inputs are not in that bundle.
 *
 * Words, the archive key and the passphrase stay in the inputs. They are not written into
 * the message line, and a failure shows archiveSentence, never the response body.
*/
import { $ } from './dom.ts'
import {
  CHOOSE_FILE, FILE_FIRST, FOREIGN_NOTE, KEY_HINT, KEY_LABEL, KEY_LINK, KEY_PURPOSE,
  NEED_KEY, NEED_KEY_ONLY, NEED_PASS, NEED_WORDS, OWN_NOTE, PASS_HINT, PASS_LABEL, PASS_LINK,
  PLAYER_ID_HINT, PLAYER_ID_LABEL, RESTORE_FILE, RESTORE_HEAD, SAVE_ARCHIVE, SAVE_HEAD,
  SHOW_ARCHIVE_KEY, WORDS_CONFIRM, WORDS_LINK, WORDS_MEMORY, WORDS_WARN,
  type ArchiveHooks, type ArchiveMode, type ArchiveOpen,
  archiveFields, archiveSentence, exportDone, restoredLine, showArchiveKey, unownedCount,
} from './archive_view.ts'

let hooks: ArchiveHooks | null = null
let open: ArchiveOpen | null = null
let mode: ArchiveMode = 'key'
let file: File | null = null
let busy = false

export function mountArchive(next: ArchiveHooks): void {
  hooks = next
  const back = $('arc-back')
  if (back) back.onclick = () => {
    clearArchive()
    next.show('claim-init')
  }
}

export function clearArchive(): void {
  file = null
  open = null
  mode = 'key'
  busy = false
  const body = $('arc-body')
  if (body) body.replaceChildren()
  const msg = $('arc-msg')
  if (msg) msg.textContent = ''
}

export function openArchive(next: ArchiveOpen): void {
  if (!hooks) return
  open = { player: next.player, keyHeld: next.keyHeld, npub: (next.npub || '').trim() }
  mode = 'key'
  file = null
  busy = false
  const msg = $('arc-msg')
  if (msg) msg.textContent = ''
  paint()
  hooks.show('claim-archive-step')
}

function say(text: string, warn = false): void {
  const msg = $('arc-msg')
  if (!msg) return
  msg.textContent = text
  msg.className = warn ? 'text-sm my-3 text-warn-text' : 'text-sm my-3'
}

function val(id: string): string {
  const n = document.getElementById(id)
  if (n instanceof HTMLInputElement || n instanceof HTMLTextAreaElement) return n.value
  return ''
}

function knownId(): boolean {
  return !!open && open.npub.trim() !== ''
}

function currentFields(): ReturnType<typeof archiveFields> | null {
  const cur = open
  if (!cur) return null
  return archiveFields(false, cur.keyHeld, mode, knownId())
}

function paint(): void {
  const body = $('arc-body')
  const cur = open
  const f = currentFields()
  if (!body || !cur || !f) return
  body.replaceChildren()
  const note = document.createElement('p')
  note.className = 'text-sm text-ink-muted'
  note.textContent = cur.keyHeld ? OWN_NOTE : FOREIGN_NOTE
  const parts: Node[] = [note, block(SAVE_HEAD, exportBlock(f)), block(RESTORE_HEAD, importBlock(f))]
  if (showArchiveKey(false, cur.keyHeld)) parts.push(btn('arc-show-key', SHOW_ARCHIVE_KEY, () => { void onShowKey() }))
  body.append(...parts)
}

function block(title: string, kids: Node[]): HTMLElement {
  const s = document.createElement('section')
  s.className = 'cl-archive'
  const h = document.createElement('h3')
  h.className = 'cl-h'
  h.textContent = title
  s.append(h, ...kids)
  return s
}

function exportBlock(f: ReturnType<typeof archiveFields>): Node[] {
  const kids: Node[] = []
  if (f.exportPassphrase) kids.push(field('arc-export-pass', PASS_LABEL, PASS_HINT, 'password'))
  kids.push(btn('arc-export-go', SAVE_ARCHIVE, () => { void onExport() }))
  return kids
}

function importBlock(f: ReturnType<typeof archiveFields>): Node[] {
  const kids: Node[] = []
  if (f.file) {
    const pick = btn('arc-pick', CHOOSE_FILE, () => {
      const input = document.getElementById('arc-file')
      if (input instanceof HTMLInputElement) input.click()
    })
    const input = document.createElement('input')
    input.id = 'arc-file'
    input.type = 'file'
    input.className = 'hidden'
    input.accept = '.ocd-archive,application/octet-stream'
    input.addEventListener('change', () => {
      file = input.files && input.files[0] ? input.files[0] : null
      const name = document.getElementById('arc-file-name')
      if (name) name.textContent = file ? file.name : ''
    })
    const name = document.createElement('p')
    name.id = 'arc-file-name'
    name.className = 'text-sm text-ink-muted'
    kids.push(pick, input, name)
  }
  if (f.archiveKey) {
    kids.push(field('arc-key', KEY_LABEL, KEY_HINT, 'text'))
    if (f.playerId) kids.push(field('arc-npub', PLAYER_ID_LABEL, PLAYER_ID_HINT, 'text'))
  }
  if (f.wordsLink) kids.push(link('arc-words-link', WORDS_LINK, () => { mode = 'words-warn'; paint() }))
  if (f.warning) {
    const p = document.createElement('p')
    p.id = 'arc-warn'
    p.className = 'text-sm text-warn-text'
    p.textContent = WORDS_WARN
    kids.push(p, btn('arc-words-confirm', WORDS_CONFIRM, () => { mode = 'words'; paint() }))
  }
  if (f.words) {
    const mem = document.createElement('p')
    mem.className = 'text-sm text-ink-muted'
    mem.textContent = WORDS_MEMORY
    const ta = document.createElement('textarea')
    ta.id = 'arc-words'
    ta.rows = 3
    ta.autocomplete = 'off'
    ta.spellcheck = false
    ta.autocapitalize = 'off'
    ta.className = 'cl-area'
    ta.setAttribute('aria-label', '12 recovery words')
    kids.push(mem, ta, link('arc-key-link', KEY_LINK, () => { mode = 'key'; paint() }))
  }
  if (f.passphraseLink) kids.push(link('arc-pass-link', PASS_LINK, () => { mode = 'passphrase'; paint() }))
  if (f.importPassphrase) {
    kids.push(field('arc-import-pass', PASS_LABEL, PASS_HINT, 'password'))
    kids.push(link('arc-key-link', KEY_LINK, () => { mode = 'key'; paint() }))
  }
  kids.push(btn('arc-import-go', RESTORE_FILE, () => { void onImport() }))
  return kids
}

function field(id: string, label: string, hint: string, kind: 'text' | 'password', value = ''): HTMLLabelElement {
  const wrap = document.createElement('label')
  wrap.className = 'block'
  const span = document.createElement('span')
  span.className = 'text-sm text-ink-muted'
  span.textContent = label
  const p = document.createElement('p')
  p.className = 'text-sm text-ink-muted'
  p.textContent = hint
  const input = document.createElement('input')
  input.id = id
  input.type = kind
  input.autocomplete = 'off'
  input.spellcheck = false
  input.className = 'cl-input w-full mt-1'
  input.value = value
  wrap.append(span, p, input)
  return wrap
}

function btn(id: string, text: string, on: () => void): HTMLButtonElement {
  const b = document.createElement('button')
  b.id = id
  b.type = 'button'
  b.className = 'cl-secondary'
  b.textContent = text
  b.addEventListener('click', on)
  return b
}

/** A secondary path (the 12 words, a passphrase, back to the archive key): the how-to link's look.*/
function link(id: string, text: string, on: () => void): HTMLButtonElement {
  const b = btn(id, text, on)
  b.className = 'cl-text-link'
  return b
}

async function readCode(r: Response): Promise<string> {
  try {
    const b = await r.json()
    if (b && typeof b === 'object' && typeof (b as { code?: unknown }).code === 'string')
      return (b as { code: string }).code
  } catch { /* not JSON, and the body is not shown*/ }
  if (r.status === 413) return 'archive_too_large'
  return 'archive_failed'
}

function filenameOf(r: Response, player: string): string {
  const cd = r.headers.get('Content-Disposition') || ''
  const m = /filename="([^"]+)"/.exec(cd)
  const name = m ? m[1] : ''
  if (name && !name.includes('/') && !name.includes('\\') && !name.includes('..')) return name
  const safe = player.toLowerCase().replace(/[^a-z0-9_-]/g, '') || 'player'
  return safe + '.ocd-archive'
}

async function saveFile(r: Response, player: string): Promise<void> {
  const blob = await r.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filenameOf(r, player)
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

function paintKey(key: string, png: unknown, svg: unknown): void {
  const body = $('arc-body')
  if (!body || !key) return
  const old = document.getElementById('arc-key-panel')
  if (old) old.remove()
  const panel = document.createElement('section')
  panel.id = 'arc-key-panel'
  panel.className = 'cl-archive'
  const purpose = document.createElement('p')
  purpose.id = 'arc-key-purpose'
  purpose.className = 'text-sm text-ink-muted'
  purpose.textContent = KEY_PURPOSE
  const text = document.createElement('p')
  text.id = 'arc-key-text'
  text.className = 'text-sm break-all'
  text.textContent = key
  panel.append(purpose, text)
  if (typeof png === 'string' && png.startsWith('data:image/')) {
    const im = document.createElement('img')
    im.id = 'arc-key-qr'
    im.alt = 'QR of your archive key'
    im.className = 'mx-auto w-48 h-48'
    im.src = png
    panel.append(im)
  } else if (typeof svg === 'string' && svg.includes('<svg')) {
    const holder = document.createElement('div')
    holder.id = 'arc-key-qr'
    holder.innerHTML = svg
    panel.append(holder)
  }
  body.append(panel)
}

async function onShowKey(approver?: string): Promise<void> {
  const cur = open
  const send = hooks && hooks.fetch
  if (!cur || !send || busy || !showArchiveKey(false, cur.keyHeld)) return
  const body: Record<string, string> = { player: cur.player }
  if (approver) body.approver = approver
  busy = true
  try {
    const r = await send('/identity/archive/key', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    let parsed: { code?: string; key?: unknown; qr_png?: unknown; qr_svg?: unknown; residents?: { npub: string; name: string }[] } | null = null
    try { parsed = await r.json() } catch { parsed = null }
    const code = parsed && typeof parsed.code === 'string' ? parsed.code : ''
    if (r.status === 403 && code === 'not_a_resident' && parsed && Array.isArray(parsed.residents) && hooks && hooks.approve) {
      busy = false
      const tapped = await hooks.approve(parsed.residents)
      if (tapped) await onShowKey(tapped)
      return
    }
    if (!r.ok) {
      say(archiveSentence(code || (r.status === 413 ? 'archive_too_large' : 'archive_failed')), true)
      return
    }
    const key = parsed && typeof parsed.key === 'string' ? parsed.key : ''
    if (!key) { say(archiveSentence('archive_failed'), true); return }
    paintKey(key, parsed ? parsed.qr_png : null, parsed ? parsed.qr_svg : null)
  } catch {
    say(archiveSentence('archive_failed'), true)
  } finally {
    busy = false
  }
}

async function onExport(approver?: string): Promise<void> {
  const cur = open
  const send = hooks && hooks.fetch
  if (!cur || !send || busy) return
  const f = currentFields()
  if (!f) return
  const body: Record<string, string> = { player: cur.player }
  if (f.exportPassphrase) {
    const phrase = val('arc-export-pass')
    if (phrase.length < 8) { say(NEED_PASS, true); return }
    body.passphrase = phrase
    if (cur.npub.trim()) body.npub = cur.npub.trim()
    if (approver) body.approver = approver
  }
  busy = true
  try {
    const r = await send('/identity/archive/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    let parsed: { code?: string; residents?: { npub: string; name: string }[] } | null = null
    if (!r.ok) {
      try { parsed = await r.clone().json() } catch { parsed = null }
    }
    const code = parsed && typeof parsed.code === 'string' ? parsed.code : ''
    if (r.status === 403 && code === 'not_a_resident' && parsed && Array.isArray(parsed.residents) && hooks && hooks.approve) {
      busy = false
      const tapped = await hooks.approve(parsed.residents)
      if (tapped) await onExport(tapped)
      return
    }
    if (!r.ok) { say(archiveSentence(code || (await readCode(r))), true); return }
    const left = unownedCount(r.headers)
    await saveFile(r, cur.player)
    say(exportDone(left))
  } catch {
    say(archiveSentence('archive_failed'), true)
  } finally {
    busy = false
  }
}

async function onImport(): Promise<void> {
  const cur = open
  const send = hooks && hooks.fetch
  if (!cur || !send || busy) return
  if (!file) { say(FILE_FIRST, true); return }
  const f = currentFields()
  if (!f) return
  const headers: Record<string, string> = {
    'X-OCD-Player': cur.player,
    'Content-Type': 'application/octet-stream',
  }
  if (f.words) {
    const words = val('arc-words').trim()
    if (!words) { say(NEED_WORDS, true); return }
    headers['X-OCD-Words'] = words
  } else if (f.importPassphrase) {
    const phrase = val('arc-import-pass')
    if (phrase.length < 8) { say(NEED_PASS, true); return }
    headers['X-OCD-Passphrase'] = phrase
    if (cur.npub.trim()) headers['X-OCD-Npub'] = cur.npub.trim()
  } else if (f.archiveKey) {
    const key = val('arc-key').trim()
    const npub = (f.playerId ? val('arc-npub') : cur.npub).trim()
    if (!key || !npub) { say(f.playerId ? NEED_KEY : NEED_KEY_ONLY, true); return }
    headers['X-OCD-Archive-Key'] = key
    headers['X-OCD-Npub'] = npub
  }
  busy = true
  try {
    const r = await send('/identity/archive/import', { method: 'POST', headers, body: file })
    if (!r.ok) { say(archiveSentence(await readCode(r)), true); return }
    let games = 0
    try {
      const b = await r.json()
      if (b && typeof b === 'object' && typeof (b as { games_written?: unknown }).games_written === 'number')
        games = (b as { games_written: number }).games_written
    } catch { /* the count is optional*/ }
    say(restoredLine(games))
    if (mode === 'words' || mode === 'passphrase') { mode = 'key'; paint() }
  } catch {
    say(archiveSentence('archive_failed'), true)
  } finally {
    busy = false
  }
}
