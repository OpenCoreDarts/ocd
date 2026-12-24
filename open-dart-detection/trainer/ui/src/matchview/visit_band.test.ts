import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { visitBand } from './visit_band.ts'

type Case = {
  total: unknown
  darts: unknown
  busted?: boolean
  checkout?: boolean
  points?: boolean
  band: '180' | '140' | '100' | null
}

const cases = JSON.parse(readFileSync(new URL('./visit_band_cases.json', import.meta.url), 'utf8')) as Case[]

test('the helper matches the board on every shared case', () => {
  for (const c of cases) {
    const got = visitBand(c.total, c.darts, {
      busted: c.busted ?? false,
      checkout: c.checkout ?? false,
      points: c.points ?? true,
    })
    assert.equal(got, c.band, JSON.stringify(c))
  }
})
