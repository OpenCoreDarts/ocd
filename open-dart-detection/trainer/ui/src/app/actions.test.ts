// actions.ts uses Vite's extensionless imports, so node --test cannot load the module.
// The idle-copy helper is a pure function: pull it out of the source, strip types, run it.
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import assert from 'node:assert/strict'

const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'actions.ts'), 'utf8')

function loadIdleMsg(): (alreadyHeld?: boolean) => string {
  const m = src.match(/export function detectNowIdleMsg\([\s\S]*?\n\}/)
  assert.ok(m, 'detectNowIdleMsg must be exported from actions.ts')
  const body = m[0]
    .replace('export function', 'function')
    .replace('(alreadyHeld?: boolean): string', '(alreadyHeld)')
  return new Function(`${body}; return detectNowIdleMsg`)() as (alreadyHeld?: boolean) => string
}

test('Detect now idle copy names an early dart already held', () => {
  assert.equal(loadIdleMsg()(true),
    'early dart already held — tap board if a dart is missing')
  assert.match(src, /detectNowIdleMsg\(d\.already_held\)/)
})

test('Detect now idle copy stays the tap-where-it-landed line when nothing is held', () => {
  const msg = loadIdleMsg()
  assert.equal(msg(false), 'no dart — tap where it landed')
  assert.equal(msg(), 'no dart — tap where it landed')
})
