// The page a visitor's phone opens. The page script itself is hand-written
// JS served by the board (trainer/guest_page/guest.js); it is tested here so it runs with the UI's tests.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { buildTags, expTonight, exp24h, unsignedEvent, passContent, consentLine, signerUrl, GuestFlow, NO_SIGNER, BACKED_OUT, EXPIRED }
  from '../../../guest_page/guest.js'

const vectors = JSON.parse(readFileSync(new URL('../../../tests/fixtures/pass_vectors.json', import.meta.url), 'utf8'))

function challengeOf(v: any) {
  const tag = (k: string) => v.event.tags.find((t: string[]) => t[0] === k)[1]
  return { grant_id: tag('d'), guest_pk: v.guest_pk, rig_id: v.rig_id, nonce: v.nonce,
    exp: v.household ? null : Number(tag('expiration')), name: tag('name') }
}

test('guest: tags are in the spec\'s order', () => {
  for (const v of vectors.passes) {
    if (v.expect !== 'ok') continue
    const c = challengeOf(v)
    assert.deepEqual(buildTags(c, c.exp, c.name), v.event.tags, v.name)
  }
})

const H = 3600_000
const DAY = Date.UTC(2026, 10, 21)
test('guest: tonight ends at the next 04:00 local', () => {
  const cases: Array<[number, number, number]> = [
    // [local hh:mm as ms after local midnight, offset east of UTC (min), expected local ms after midnight]
    [20 * H, 0, 28 * H],
    [0.5 * H, 0, 4 * H],
    [3 * H + 59 * 60_000, 0, 4 * H],
    [4 * H, 0, 28 * H],
    [20 * H, 60, 28 * H],
    [0.5 * H, -300, 4 * H],
  ]
  for (const [local, off, want] of cases) {
    const nowMs = DAY + local - off * 60_000
    assert.equal(expTonight(nowMs, off), (DAY + want - off * 60_000) / 1000, `${local / H}h @ ${off}`)
  }
})

test('guest: 24 hours is exactly one day', () => {
  assert.equal(exp24h(DAY + 1234), Math.floor((DAY + 1234) / 1000) + 86400)
})

const C = { grant_id: 'cc'.repeat(16), guest_pk: 'aa'.repeat(32), rig_id: 'board-1', nonce: 'bb'.repeat(16),
  digits: '1518', expires_s: 120, board_name: 'Garage', return_base: 'http://192.0.2.10:8788/g/' + 'bb'.repeat(16) + '/r/',
  accept_url: '/api/guest/v1/accept' }

test('guest: the event carries no pubkey, id or sig', () => {
  const e = unsignedEvent(C, 1790010800, 'Kim', 1790000000)
  assert.equal(e.kind, 31210)
  assert.equal(e.created_at, 1790000000)
  assert.equal(e.content, '')
  for (const k of ['pubkey', 'id', 'sig']) assert.ok(!(k in e), k)
})

test('the phone page records games when the board shows its key, and names no app', () => {
  const k = 'ab'.repeat(32)
  const guest = { ...C, rig_pk: k, household: false }
  const home = { ...guest, household: true }
  assert.equal(passContent(guest), 'ocd-consent:v1:' + k)
  assert.equal(passContent(C), '')
  assert.equal(passContent({ ...C, rig_pk: true }), '')
  assert.equal(passContent({ ...C, rig_pk: k.toUpperCase() }), '')
  assert.equal(consentLine(guest),
    'Record my games (including ranked matches) on Garage under my Player ID, and send them to the stats service it uses.')
  assert.equal(consentLine(home),
    'Record my games (including ranked matches) on Garage under my Player ID until removed, and send them to the stats service it uses.')
  assert.equal(consentLine(C),
    'Older board software — your games play here and stay off Global and Ranked until the board updates.')
  const said = consentLine(guest) + consentLine(home) + consentLine(C)
  assert.equal(/amber|1\.18|1\.19/i.test(said), false)
  const evt = unsignedEvent(guest, 1790010800, 'Kim', 1790000000)
  assert.equal(evt.content, 'ocd-consent:v1:' + k)
  assert.equal(unsignedEvent({ ...C, rig_pk: true }, 1790010800, 'Kim', 1790000000).content, '')
  const html = readFileSync(new URL('../../../guest_page/guest.html', import.meta.url), 'utf8')
  assert.match(html, /id="g-consent"/)
  const page = readFileSync(new URL('../../../guest_page/guest.js', import.meta.url), 'utf8')
  assert.match(page, /consentLine\(c\)/)
})

test('guest: the signer url has no ? or # in its callback', () => {
  const e = unsignedEvent(C, 1790010800, 'Kim', 1790000000)
  const u = signerUrl(e, C.return_base)
  assert.ok(u.startsWith('intent:' + encodeURIComponent(JSON.stringify(e)) + '#Intent;scheme=nostrsigner;'))
  assert.match(u, /;S\.type=sign_event;S\.returnType=event;S\.compressionType=none;/)
  const cb = decodeURIComponent(u.split(';S.callbackUrl=')[1].replace(/;end$/, ''))
  assert.equal(cb, C.return_base)
  assert.throws(() => signerUrl(e, 'http://x/g/n/r/?a=1'))
  assert.throws(() => signerUrl(e, 'http://x/g/n/r'))
})

function flow(opts: { nostr?: any, post?: any } = {}) {
  const log: string[] = []
  const opened: string[] = []
  const timers: Array<() => void> = []
  let now = DAY + 20 * H
  let busy = false
  const f = new GuestFlow(C, {
    now: () => now, tzOffset: () => 0, nostr: opts.nostr ?? null,
    post: opts.post ?? (async () => ({ ok: true })),
    open: (u: string) => opened.push(u), later: (fn: () => void) => timers.push(fn),
    say: (t: string) => log.push(t), busy: (b: boolean) => { busy = b },
  })
  return { f, log, opened, timers, isBusy: () => busy, advance: (ms: number) => { now += ms } }
}

test('guest: backing out of the signer gives the button back', async () => {
  const t = flow()
  await t.f.approve('Kim', 'tonight')
  assert.equal(t.opened.length, 1)
  assert.equal(t.isBusy(), true)
  t.f.visibility(true)                 // the signer app is in front
  t.f.visibility(false)                // ...and the visitor came back without approving
  assert.equal(t.log.at(-1), BACKED_OUT)
  assert.equal(t.isBusy(), false)
})

test('guest: no signer app opened says so after the wait', async () => {
  const t = flow()
  await t.f.approve('Kim', '24h')
  t.timers.forEach((fn) => fn())       // 2.5 s later, the page never went hidden
  assert.equal(t.log.at(-1), NO_SIGNER)
  assert.equal(t.isBusy(), false)
})

test('guest: an expired code says so', async () => {
  const t = flow()
  t.advance(121_000)
  t.f.tick()
  assert.equal(t.log.at(-1), EXPIRED)
  await t.f.approve('Kim', 'tonight')
  assert.equal(t.opened.length, 0)
})

test('guest: with an extension the event is posted to accept_url', async () => {
  const posted: any[] = []
  const nostr = { signEvent: async (e: any) => ({ ...e, pubkey: 'ee'.repeat(32), id: 'ff'.repeat(32), sig: '11'.repeat(64) }) }
  const t = flow({ nostr, post: async (url: string, body: any) => { posted.push([url, body]); return { ok: true } } })
  await t.f.approve('Kim', 'tonight')
  assert.equal(t.opened.length, 0)
  assert.equal(posted[0][0], '/api/guest/v1/accept')
  assert.equal(posted[0][1].nonce, C.nonce)
  assert.equal(posted[0][1].event.sig, '11'.repeat(64))
  assert.match(t.log.at(-1)!, /^Approved/)
})

test('guest: a Renew code for someone else says whose code it is (SIGNER_CONTRACT §8 wrong_person)', async () => {
  const nostr = { signEvent: async (e: any) => ({ ...e, pubkey: 'ee'.repeat(32), id: 'ff'.repeat(32), sig: '11'.repeat(64) }) }
  const t = flow({ nostr, post: async () => ({ ok: false, code: 'wrong_person',
    detail: 'This code is for tester — ask for a new code.' }) })
  await t.f.approve('Kim', 'tonight')
  assert.equal(t.log.at(-1), 'This code is for tester — ask for a new code.')
  assert.equal(t.isBusy(), false)
})

test('household: a household slot builds a pass with no end, and says who confirms', async () => {
  const v = vectors.passes.find((p: any) => p.household && p.expect === 'ok')
  const c = challengeOf(v)
  assert.deepEqual(buildTags(c, null, c.name)[3], ['length', 'permanent'])
  const posted: any[] = []
  const nostr = { signEvent: async (e: any) => ({ ...e, pubkey: 'ee'.repeat(32), id: 'ff'.repeat(32), sig: '11'.repeat(64) }) }
  const log: string[] = []
  const f = new GuestFlow({ ...C, household: true }, {
    now: () => DAY, tzOffset: () => 0, nostr,
    post: async (url: string, body: any) => { posted.push(body); return { ok: true } },
    open: () => {}, later: () => {}, say: (t: string) => log.push(t), busy: () => {},
  })
  assert.equal(f.ends('tonight'), null)
  await f.approve('Kim', 'tonight')
  const tags = posted[0].event.tags
  assert.deepEqual(tags[3], ['length', 'permanent'])
  assert.ok(!tags.some((t: string[]) => t[0] === 'expiration'))
  assert.match(log.at(-1)!, /someone who lives here confirms you/)
})

test('guest: a name is required', async () => {
  const t = flow()
  await t.f.approve('  ', 'tonight')
  assert.equal(t.opened.length, 0)
  assert.match(t.log.at(-1)!, /name/i)
})
