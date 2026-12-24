import { test } from 'node:test'
import assert from 'node:assert/strict'
import { bridgeLoaded, pairErrorText, pairPaneParts, pairStatusLine } from './pair_errors.ts'

test('hub code words become sentences the person at the tablet can act on', () => {
  assert.match(pairErrorText('bad_code', 422), /isn’t right — check it on ocdarts.com/)
  assert.match(pairErrorText('unknown_or_expired_code', 410), /Code expired — generate a new one/)
  assert.match(pairErrorText('code_already_used', 410), /already used/)
  assert.match(pairErrorText('rig_id_already_owned', 409), /already linked to another account/)
  assert.match(pairErrorText('owned', 409), /already linked to another account/)
  assert.match(pairErrorText('This board id is already linked to another account. If you cloned…', 409), /already linked/)
  assert.match(pairErrorText('invalid pair_token', 401), /copy it again/)
  assert.equal(pairErrorText('something the hub said', 400), 'something the hub said')
  assert.match(pairErrorText('', 0), /Cannot reach the board/)
  assert.match(pairErrorText(undefined, 404), /add-on is not running/)
  assert.match(pairErrorText(null, 502), /not answering/)
})

test('status line and pane parts follow the pair status', () => {
  assert.equal(pairStatusLine(null), 'not paired')
  assert.equal(pairStatusLine({ status: null, rig_id: 'rig-7' }), 'not paired · rig rig-7')
  // must name the page: "on ocdarts.com" alone left the button unfindable
  assert.match(pairStatusLine({ status: 'pending_confirm', rig_id: 'rig-7' }),
               /press Confirm on ocdarts\.com → Account · rig rig-7/)
  assert.equal(pairStatusLine({ status: 'active', paired: true, label: 'garage', rig_id: 'rig-7' }), 'paired as garage · rig rig-7')
  assert.deepEqual(pairPaneParts(null), { code: true, token: false, takeover: false })
  assert.deepEqual(pairPaneParts({ status: 'pending_confirm' }), { code: true, token: true, takeover: false })
  assert.deepEqual(pairPaneParts({ status: 'active', paired: true }), { code: false, token: false, takeover: true })
})

test('the pane is for boards with the add-on loaded, paired or not', () => {
  assert.equal(bridgeLoaded({ plugins: { dart_room: true }, integrations: { dart_room: true } }), true)
  assert.equal(bridgeLoaded({ plugins: { dart_room: false }, integrations: { dart_room: false } }), false)
  assert.equal(bridgeLoaded({ plugins: {}, integrations: { dart_room: true } }), true)   // older /status shape
  assert.equal(bridgeLoaded({}), false)
  assert.equal(bridgeLoaded(null), false)
})

test('a pasted pair token survives whitespace, newlines and quotes; a broken one says what is wrong', async () => {
  const { normalizePairToken } = await import('./pair_errors.ts')
  const tok = 'aB3_-'.repeat(8) + 'xyz'                 // 43 chars, token_urlsafe alphabet
  assert.equal(normalizePairToken('  ' + tok.slice(0, 20) + '\n' + tok.slice(20) + '\n').token, tok)
  assert.equal(normalizePairToken('“' + tok + '”.').token, tok)
  assert.match(normalizePairToken(tok.slice(0, 30)).error, /too short — 30 of 43/)
  assert.match(normalizePairToken(tok + '!').error, /contains “!”/)
  assert.match(normalizePairToken('   ').error, /Paste the pair token/)
})
