import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { CONSENT_BACKUP_NOTE, REPLACE_BOARD_KEY, rescanAppLine, rescanKeyLine } from './rescan_key.ts'
import { rosterIdBadge } from './roster_ui.ts'

const here = dirname(fileURLToPath(import.meta.url))

test('a replaced board key asks them to scan once more, with Renew', () => {
  assert.equal(rescanKeyLine('Ada'), 'Ada: scan once more so your games count for you.')
  assert.equal(rosterIdBadge({ claimed: false, closed: true }).renew, true)
  const row = readFileSync(join(here, 'roster_ui.ts'), 'utf8')
  assert.ok(row.includes('rescanKeyLine(p.name)'))
  assert.ok(!row.includes('update your Player ID app'))
})

test('Replace board key confirms with the settings sentence', () => {
  assert.equal(
    REPLACE_BOARD_KEY,
    'Every phone Player ID that plays here will need to scan once more.',
  )
  const html = readFileSync(join(here, '../../index.html'), 'utf8')
  for (const id of ['replace-key', 'replace-key-confirm', 'replace-key-go', 'replace-key-cancel']) {
    assert.ok(html.includes('id="' + id + '"'), id)
  }
  const settings = readFileSync(join(here, '../panes/settings.ts'), 'utf8')
  assert.ok(settings.includes('textContent = REPLACE_BOARD_KEY'))
  assert.ok(settings.includes("section.classList.toggle('hidden', isHostedSession())"))
})

test('the legacy play-only line is the other update sentence', () => {
  assert.equal(
    rescanAppLine('Ada'),
    'Ada: update your Player ID app and scan once more so your games count for you.',
  )
  const row = readFileSync(join(here, 'roster_ui.ts'), 'utf8')
  assert.ok(row.includes('rescanAppLine(p.name)'))
  assert.ok(row.includes("later.textContent = 'Not now'"))
  assert.ok(row.includes('opts.hosted'))
  assert.ok(!row.includes('update your Player ID app'))
})

test('a legacy play-only Home pass shows the update line, once, with Renew and Not now', () => {
  const row = readFileSync(join(here, 'roster_ui.ts'), 'utf8')
  assert.ok(row.includes('id.rescan_app && !opts.hosted'))
  assert.ok(row.includes('rescanAppLine(p.name)'))
  assert.ok(row.includes("renew.textContent = 'Renew'"))
  assert.ok(row.includes('opts.onDismissRescan'))
  const users = readFileSync(join(here, '../panes/users.ts'), 'utf8')
  assert.ok(users.includes("'/guest/rescan-dismiss'"))
  assert.ok(users.includes('onDismissRescan: hosted ? undefined'))
})

test('the backup card names consent passes only when the board holds one', () => {
  assert.equal(
    CONSENT_BACKUP_NOTE,
    'A backup with consent passes needs up-to-date board software to restore.',
  )
  const html = readFileSync(join(here, '../../index.html'), 'utf8')
  assert.ok(html.includes('id="backup-consent-note"'))
  const settings = readFileSync(join(here, '../panes/settings.ts'), 'utf8')
  assert.ok(settings.includes('consent.textContent = CONSENT_BACKUP_NOTE'))
  assert.ok(settings.includes('consent.classList.toggle(\'hidden\', !out.body.consent_passes)'))
})
