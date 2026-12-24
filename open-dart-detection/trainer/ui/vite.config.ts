import { existsSync, readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, type Plugin } from 'vite'
import { viteSingleFile } from 'vite-plugin-singlefile'

// Production builds drop comments. minify stays off so served-page tests can still
// grep symbol names. A comment is replaced with spaces, and its newlines stay, so
// `a/*c*/b` does not become `ab` and a line break that ends a statement stays put.
// A comment is kept when it is a licence header (@license, @preserve, SPDX,
// Copyright, Licence/License) or starts with `!`.

const REGEX_AFTER = new Set([
  'return', 'case', 'delete', 'typeof', 'void', 'throw', 'else', 'do', 'in', 'of',
  'yield', 'await', 'instanceof', 'new',
])

function blankComment(text: string): string {
  let out = ''
  for (let i = 0; i < text.length; i++) out += text[i] === '\n' ? '\n' : ' '
  return out
}

function keepComment(text: string): boolean {
  const inner = text.replace(/^\/\*/, '').replace(/\*\/$/, '').replace(/^\/\//, '').replace(/^<!--/, '').replace(/-->$/, '')
  if (/^\s*!/.test(inner)) return true
  // The served page slices the home bar up to this marker, so the marker stays.
  if (/^\s*Hosted-only wait\/error surface\b/.test(inner)) return true
  return /@license|@preserve|\bSPDX\b|\bCopyright\b|\bLicen[cs]e\b/i.test(text)
}

export function stripJsComments(code: string): string {
  const n = code.length
  let i = 0

  function scan(inExpr: boolean): string {
    let out = ''
    let canRegex = true
    let depth = inExpr ? 1 : 0
    while (i < n) {
      const c = code[i]
      const d = i + 1 < n ? code[i + 1] : ''

      if (c === '/' && d === '/') {
        const start = i
        i += 2
        while (i < n && code[i] !== '\n') i++
        const body = code.slice(start, i)
        out += keepComment(body) ? body : blankComment(body)
        continue
      }
      if (c === '/' && d === '*') {
        const start = i
        i += 2
        while (i + 1 < n && !(code[i] === '*' && code[i + 1] === '/')) i++
        if (i + 1 < n) i += 2
        else i = n
        const body = code.slice(start, i)
        out += keepComment(body) ? body : blankComment(body)
        continue
      }
      if (c === '/' && canRegex) {
        const start = i
        let j = i + 1
        let inClass = false
        let closed = false
        while (j < n) {
          const ch = code[j]
          if (ch === '\\') { j += 2; continue }
          if (ch === '\n') break
          if (ch === '[' && !inClass) inClass = true
          else if (ch === ']' && inClass) inClass = false
          else if (ch === '/' && !inClass) { j++; closed = true; break }
          else j++
        }
        if (closed) {
          while (j < n && /[a-z]/i.test(code[j])) j++
          out += code.slice(start, j)
          i = j
          canRegex = false
          continue
        }
      }
      if (c === "'" || c === '"') {
        const start = i
        const q = c
        i++
        while (i < n) {
          if (code[i] === '\\') { i += 2; continue }
          if (code[i] === '\n') break
          if (code[i] === q) { i++; break }
          i++
        }
        out += code.slice(start, i)
        canRegex = false
        continue
      }
      if (c === '`') {
        out += '`'
        i++
        while (i < n) {
          if (code[i] === '\\') {
            out += code[i]
            if (i + 1 < n) out += code[i + 1]
            i += 2
            continue
          }
          if (code[i] === '`') { out += '`'; i++; break }
          if (code[i] === '$' && code[i + 1] === '{') {
            out += '${'
            i += 2
            out += scan(true)
            continue
          }
          out += code[i]
          i++
        }
        canRegex = false
        continue
      }
      if (c === ' ' || c === '\t' || c === '\n' || c === '\r' || c === '\f') {
        out += c
        i++
        continue
      }
      if ((c >= '0' && c <= '9') || (c === '.' && d >= '0' && d <= '9' && canRegex)) {
        const start = i
        if (code.startsWith('0x', i) || code.startsWith('0X', i) || code.startsWith('0b', i) || code.startsWith('0B', i) || code.startsWith('0o', i) || code.startsWith('0O', i)) {
          i += 2
          while (i < n && /[0-9a-fA-F_]/.test(code[i])) i++
        } else {
          while (i < n && /[0-9_]/.test(code[i])) i++
          if (code[i] === '.' && i + 1 < n && code[i + 1] >= '0' && code[i + 1] <= '9') {
            i++
            while (i < n && /[0-9_]/.test(code[i])) i++
          }
          if (code[i] === 'e' || code[i] === 'E') {
            const e = i
            let k = i + 1
            if (code[k] === '+' || code[k] === '-') k++
            if (k < n && code[k] >= '0' && code[k] <= '9') {
              i = k
              while (i < n && /[0-9_]/.test(code[i])) i++
            } else i = e
          }
        }
        if (code[i] === 'n') i++
        out += code.slice(start, i)
        canRegex = false
        continue
      }
      if (/[A-Za-z_$]/.test(c) || c.charCodeAt(0) > 127) {
        const start = i
        i++
        while (i < n && (/[A-Za-z0-9_$]/.test(code[i]) || code.charCodeAt(i) > 127)) i++
        const word = code.slice(start, i)
        out += word
        canRegex = REGEX_AFTER.has(word)
        continue
      }
      if (c === '{') {
        out += c
        i++
        if (inExpr) depth++
        canRegex = true
        continue
      }
      if (c === '}') {
        out += c
        i++
        canRegex = false
        if (inExpr) {
          depth--
          if (depth === 0) return out
        }
        continue
      }
      const three = c + d + (i + 2 < n ? code[i + 2] : '')
      if (three === '===' || three === '!==' || three === '>>>' || three === '...') {
        out += three
        i += 3
        canRegex = true
        continue
      }
      const two = c + d
      if (two === '?.') {
        out += two
        i += 2
        canRegex = false
        continue
      }
      if (two === '=>' || two === '&&' || two === '||' || two === '??' || two === '==' || two === '!='
        || two === '<=' || two === '>=' || two === '<<' || two === '>>' || two === '+=' || two === '-='
        || two === '*=' || two === '/=' || two === '%=' || two === '&=' || two === '|=' || two === '^='
        || two === '**') {
        out += two
        i += 2
        canRegex = true
        continue
      }
      if (two === '++' || two === '--') {
        out += two
        i += 2
        continue
      }
      if (c === '(' || c === '[') {
        out += c
        i++
        canRegex = true
        continue
      }
      if (c === ')' || c === ']') {
        out += c
        i++
        canRegex = false
        continue
      }
      if (c === '.') {
        out += c
        i++
        canRegex = false
        continue
      }
      out += c
      i++
      canRegex = '?:;,~!+-*%&|^<>='.includes(c)
    }
    return out
  }
  return scan(false)
}

export function stripCssComments(code: string): string {
  const n = code.length
  let i = 0
  let out = ''
  while (i < n) {
    const c = code[i]
    if (c === '/' && i + 1 < n && code[i + 1] === '*') {
      const start = i
      i += 2
      while (i + 1 < n && !(code[i] === '*' && code[i + 1] === '/')) i++
      if (i + 1 < n) i += 2
      else i = n
      const body = code.slice(start, i)
      out += keepComment(body) ? body : blankComment(body)
      continue
    }
    if (c === '"' || c === "'") {
      const q = c
      const start = i
      i++
      while (i < n) {
        if (code[i] === '\\') { i += 2; continue }
        if (code[i] === q) { i++; break }
        i++
      }
      out += code.slice(start, i)
      continue
    }
    out += c
    i++
  }
  return out
}

function scriptIsJs(attrs: string): boolean {
  const m = attrs.match(/\btype\s*=\s*["']?\s*([^"'\s>]*)/i)
  if (!m) return true
  const t = m[1].toLowerCase()
  return t === '' || t === 'text/javascript' || t === 'application/javascript' || t === 'module'
}

export function stripHtmlComments(html: string): string {
  const re = /<script\b([^>]*)>([\s\S]*?)<\/script>|<style\b([^>]*)>([\s\S]*?)<\/style>|<!--([\s\S]*?)-->/gi
  return html.replace(re, (full, scriptAttrs: string | undefined, scriptBody: string | undefined, styleAttrs: string | undefined, styleBody: string | undefined, htmlComment: string | undefined) => {
    if (htmlComment !== undefined) return keepComment(htmlComment) ? full : ''
    if (scriptBody !== undefined) {
      if (!scriptIsJs(scriptAttrs || '')) return full
      return `<script${scriptAttrs}>${stripJsComments(scriptBody)}</script>`
    }
    return `<style${styleAttrs}>${stripCssComments(styleBody || '')}</style>`
  })
}

function bundleText(source: string | Uint8Array): string {
  return typeof source === 'string' ? source : new TextDecoder().decode(source)
}

function stripBuildComments(): Plugin {
  return {
    name: 'strip-build-comments',
    apply: 'build',
    enforce: 'post',
    generateBundle(_options, bundle) {
      for (const item of Object.values(bundle)) {
        if (item.type === 'chunk') {
          item.code = stripJsComments(item.code)
          continue
        }
        const name = item.fileName
        const text = bundleText(item.source)
        if (name.endsWith('.html')) item.source = stripHtmlComments(text)
        else if (name.endsWith('.css')) item.source = stripCssComments(text)
        else if (/\.[mc]?js$/.test(name)) item.source = stripJsComments(text)
      }
    },
  }
}

const here = dirname(fileURLToPath(import.meta.url))

// FE_BUILD shows on support screenshots; it must track the shipped deb version
// rather than being hand-edited in source.
const VERSION = readFileSync('../../packaging/ocd-core/VERSION', 'utf8').trim()

const API = process.env.TRAINER_API ?? 'http://127.0.0.1:8000'

// Two targets, one source. The rig build inlines one file. DT_UI_TARGET=hub emits external JS.
const HUB = process.env.DT_UI_TARGET === 'hub'

// Hosted build only: DT_RELAY_PROVIDER and DT_HUB_OUT_DIR, or the filename below.
// The open LAN build does not read it.
const HUB_TARGET_FILE = '.dart-room-hub-target.json'
function hubTarget(): { relayProvider: string; outDir: string } {
  let cfg: { relayProvider?: string; outDir?: string } = {}
  let base = here
  for (let dir = here; ; dir = dirname(dir)) {
    const f = resolve(dir, HUB_TARGET_FILE)
    if (existsSync(f)) { cfg = JSON.parse(readFileSync(f, 'utf8')); base = dir; break }
    if (dirname(dir) === dir) break
  }
  const relayProvider = process.env.DT_RELAY_PROVIDER ?? (cfg.relayProvider && resolve(base, cfg.relayProvider))
  const outDir = process.env.DT_HUB_OUT_DIR ?? (cfg.outDir && resolve(base, cfg.outDir))
  if (!relayProvider || !outDir) {
    throw new Error(
      'DT_UI_TARGET=hub is the hosted ocdarts.com build: set DT_RELAY_PROVIDER and DT_HUB_OUT_DIR, '
      + 'or provide ' + HUB_TARGET_FILE + ' above ' + here + '. The open LAN build is `npm run build`.')
  }
  return { relayProvider, outDir }
}
const HUB_TARGET = HUB ? hubTarget() : null

// index.html has hand-written inline scripts (theme preload, fullscreen toggle) that are
// not module entries. The hub build rewrites each one (a body, no src) to a same-origin
// file, with no defer and no type=module, so the theme script stays render-blocking.
function hubExternalizeInlineScripts() {
  let n = 0
  return {
    name: 'hub-externalize-inline-scripts',
    apply: 'build' as const,
    transformIndexHtml: {
      // 'post': run after Vite's own html handling has already turned the
      // <script type="module" src="/src/main.ts"> entry into its final hashed
      // chunk reference, so this regex only ever sees the hand-written inline ones.
      order: 'post' as const,
      handler(html: string) {
        html = html.replace('<html lang="en">', '<html lang="en" data-hosted="1">')
        // The hosted page is the board: it keeps the board's name, Open Core Darts (OCD).
        html = html.replace(
          'id="relay-error" class="hidden fixed inset-0 z-20 bg-app items-center justify-center p-6 text-center"',
          'id="relay-error" class="flex fixed inset-0 z-20 bg-app items-center justify-center p-6 text-center"',
        )
        html = html.replace(
          '<div id="relay-error-msg" class="text-danger-text text-lg font-semibold leading-relaxed"></div>',
          '<div id="relay-error-msg" class="text-ink text-lg font-semibold leading-relaxed">Starting your match…</div>',
        )
        return html.replace(
          /<script(?![^>]*\ssrc=)([^>]*)>([\s\S]*?)<\/script>/g,
          (tag: string, attrs: string, body: string) => {
            if (!body.trim()) return tag
            // Only externalize plain JS: an absent type, 'text/javascript', or
            // 'module'. Anything else (e.g. type="application/json" data blocks)
            // is left inline untouched — a non-JS type gets no `src` fetch from
            // the browser, so externalizing it would silently delete the data
            // from the page rather than move it.
            const typeMatch = attrs.match(/\btype\s*=\s*["']?\s*([^"'\s>]*)/i)
            const type = typeMatch ? typeMatch[1].toLowerCase() : ''
            if (type && type !== 'text/javascript' && type !== 'module') return tag
            n += 1
            const fileName = `assets/inline-${n}.js`
            // Idiomatic emitFile route (works here: transformIndexHtml hooks are
            // invoked with the real Rollup plugin context as `this` during build).
            // @ts-expect-error — `this` is the plugin context Vite binds at call time.
            this.emitFile({ type: 'asset', fileName, source: body })
            // This plugin only ever runs when HUB is true (see `plugins:` below).
            return `<script${attrs} src="/static/board/${fileName}"></script>`
          },
        )
      },
    },
  }
}

const PROXY = [
  '/poll', '/status', '/review', '/game', '/calibrate', '/lb', '/stats',
  '/users', '/groups', '/feedback', '/motion.jpg', '/modes', '/changelog', '/detect',
  '/throw', '/correct', '/visit', '/roster', '/identity', '/insights',
  '/profile', '/settings', '/games', '/tournament', '/tournaments',
  // board geometry, the event stream, and the online/match routes.
  '/board-geometry', '/events', '/elo', '/leaderboard', '/models', '/client',
  '/online', '/match', '/camera', '/perf', '/undo', '/cancel', '/draw',
  '/entrant', '/retire',
]

// Everything inlines into ONE index.html: the rig serves a single static file and
// the artifact makes zero external requests (offline-first is non-negotiable).
export default defineConfig(({ command }) => ({
  // viteSingleFile is a build-only transform; leaving it on `serve` can fight HMR,
  // and the hub target must NOT inline — its whole point is external JS for CSP.
  plugins:
    command === 'build'
      ? [
          ...(HUB ? [hubExternalizeInlineScripts()] : [viteSingleFile()]),
          stripBuildComments(),
        ]
      : [],
  resolve: {
    alias: {
      // Relay transport is injected at build time: null on LAN, hosted adapter
      // on the hub. @ocd/matchview stays for BOTH targets — it is the MatchView
      // renderer (visit/glow/online/render), not the relay SDK.
      'virtual:relay-provider': HUB_TARGET
        ? HUB_TARGET.relayProvider
        : resolve(here, 'src/app/relay_none.ts'),
      // Personal archive inputs exist only on the LAN build.
      'virtual:archive-step': HUB
        ? resolve(here, 'src/lib/archive_step_none.ts')
        : resolve(here, 'src/lib/archive_step.ts'),
      '@ocd/matchview': resolve(here, 'src/matchview/index.ts'),
    },
  },
  // Hub build is served under /static/board/; the LAN build stays relative.
  base: HUB ? '/static/board/' : './',
  define: { __FE_BUILD__: JSON.stringify(VERSION), __DT_RELAY__: JSON.stringify(HUB) },
  build: {
    outDir: HUB_TARGET ? HUB_TARGET.outDir : '../static',
    emptyOutDir: HUB,            // modes.html lives in ../static and must survive
    assetsInlineLimit: HUB ? 4096 : 100_000_000,
    cssCodeSplit: false,
    // Keep symbol names: remaining test_index_served greps still pin function
    // names (fmtScore, openUserManager, …). Minify later once those greps die.
    minify: false,
  },

  server: {
    // All interfaces so a tablet on the LAN can open :5173.
    // allowedHosts: true so a private-network hostname is not blocked.
    host: true,
    allowedHosts: true,
    // dev only — disappears from the built artifact
    proxy: Object.fromEntries(
      PROXY.map(p => [p, { target: API, changeOrigin: true }])
    ),
  },
}))
