import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { ICON_NAMES, icon, isIconName } from './icons.ts'

test('every icon is a 24x24 currentColor SVG hidden from screen readers, with no colour of its own', () => {
  assert.ok(ICON_NAMES.length >= 21)
  for (const n of ICON_NAMES) {
    const svg = icon(n)
    assert.match(svg, /^<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor"/, n)
    assert.match(svg, /aria-hidden="true"/, n)
    assert.doesNotMatch(svg, /#[0-9a-f]{3,6}\b|rgb\(|url\(|https?:/i, n + ' carries its own colour or a link')
  }
  assert.match(icon('check', 'text-ok-text'), /class="ico text-ok-text"/)
  assert.equal(isIconName('trophy'), true)
  assert.equal(isIconName('toString'), false)
})

// These controls carry an icon, not an emoji.
const CONTROLS = ['results', 'share', 'bounce', 'phantom', 'missing', 'detect', 'lb', 'calib', 'fb',
  'settings', 'repeatgame', 'dart-view-photo', 'dart-view-board', 'show-lb', 'show-stats', 'calib-start',
  'start-settings', 'home-fb', 'resume-go', 'home-again-go', 'firstrun-calib', 'show-guide', 'play-opts-start', 'play-rotate', 'play-shuffle']

test('the panel, home and Play controls carry SVG icons instead of emoji (no emoji left in their markup)', () => {
  const html = readFileSync(new URL('../../index.html', import.meta.url), 'utf8')
  const emoji = /\p{Extended_Pictographic}/u
  for (const id of CONTROLS) {
    const m = new RegExp('<button id="' + id + '"[^>]*>([\\s\\S]*?)</button>').exec(html)
    assert.ok(m, id + ' is not in index.html')
    const body = m[1]
    assert.match(body, /<i data-icon="([a-z]+)"/, id + ' has no icon')
    const name = /<i data-icon="([a-z]+)"/.exec(body)![1]
    assert.ok(isIconName(name), id + ': unknown icon ' + name)
    assert.doesNotMatch(body, emoji, id + ' still shows an emoji')
  }
  // the What's new link on the home keys is an <a>
  const wn = /<a href="\/changelog" class="home-bkey"[^>]*>([\s\S]*?)<\/a>/.exec(html)
  assert.ok(wn && /data-icon="sparkles"/.test(wn[1]) && !emoji.test(wn[1]))
})
