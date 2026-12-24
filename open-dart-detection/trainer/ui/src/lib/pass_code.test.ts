import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { v1SignerLine } from './pass_code.ts'

const root = new URL('../..', import.meta.url)

test('the board pass code shows v2 in large type and a muted v1 signer line, naming no app', () => {
  assert.equal(v1SignerLine('0214'), 'v1 signer: 0214')
  assert.equal(/amber|1\.18|1\.19|autodarts/i.test(v1SignerLine('8790')), false)
  const html = readFileSync(new URL('index.html', root), 'utf8')
  assert.match(html, /id="guest-digits" class="num text-5xl font-bold tracking-widest my-3"/)
  assert.match(html, /id="guest-digits-v1" class="hidden text-xs text-ink-muted"/)
  const pane = readFileSync(new URL('src/panes/guest.ts', root), 'utf8')
  assert.match(pane, /v1SignerLine\(o\.digits_v1\)/)
  assert.match(pane, /\$\('guest-digits'\)\.textContent = o\.digits/)
})
