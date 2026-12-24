import { test } from 'node:test'
import assert from 'node:assert/strict'
import { chartLinks, CHART_HREF, HOSTED_CHART_HREF } from './chart_link.ts'

test('the checkout chart link opens the board page, and the public copy on a hosted page', () => {
  const html = '<p><a href="' + CHART_HREF + '">chart</a></p>'
  assert.equal(chartLinks(html, false), html)
  assert.equal(chartLinks(html, true), '<p><a href="' + HOSTED_CHART_HREF + '">chart</a></p>')
})
