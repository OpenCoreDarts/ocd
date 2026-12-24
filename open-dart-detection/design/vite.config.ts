// @ts-nocheck — bundled by vite's esbuild at load time; no tsconfig owns design/ and
// the `npm run check` gate is include:["src/**"], so tsc never sees this file.
// Design-harness vite config: the REAL trainer config plus one dev-serve-only plugin.
// dev.sh passes `--config design/vite.config.ts`; plain `npm run dev` in trainer/ui and
// `npm run build` never load this file, so the shipping artifact is untouched.
import { defineConfig, mergeConfig } from 'vite'
import base from '../trainer/ui/vite.config'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

// Layout variants (design/variants.js): read per page load, so an edit shows on reload.
const VARIANTS_JS = fileURLToPath(new URL('./variants.js', import.meta.url))

// A tab parked on the start picker is not polling (pollOnce early-outs), so a scenario
// switch into a game can never reach it — the switch-hold middleware fixes game→game,
// but start→game needs the client's cooperation. This is the harness CRUTCH for that:
// picker visible + server has a game = reload (exactly the manual reload, automated;
// boot() then enters the game). The PRODUCT fix — the picker itself watching /status —
// is a trainer-UI change, deliberately deferred; delete this watchdog when it lands.
const WATCHDOG = `
setInterval(async () => {
  try {
    const start = document.getElementById('start');
    if (!start || getComputedStyle(start).display === 'none') return;
    const s = await (await fetch('/status')).json();
    if (s && s.state) location.reload();
  } catch (e) { /* backend mid-reload: try again next tick */ }
}, 1000);
`

export default defineConfig((env) => mergeConfig(
  (base as any)(env),
  {
    plugins: [{
      name: 'design:picker-watchdog',
      apply: 'serve' as const,               // never part of a build
      transformIndexHtml() {
        return [{ tag: 'script', attrs: { 'data-design-watchdog': '' },
                  children: WATCHDOG, injectTo: 'body' as const },
                { tag: 'script', attrs: { 'data-design-variants': '' },
                  children: readFileSync(VARIANTS_JS, 'utf8'), injectTo: 'body' as const }]
      },
    }],
  },
))
