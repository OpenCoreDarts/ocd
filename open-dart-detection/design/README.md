# UI design harness

Local trainer with a scenario switcher. Renders the **real** UI from real `/status`
so you can click through new-game, 501, cricket, race, batch review, and an
online-bound paint without a board.

**Never point this at a live board.** `POST /game/new` replaces the live game.

## Run

```bash
./design/dev.sh
```

Both listen on every interface (loopback and LAN). Vite still
proxies API calls to `127.0.0.1:$DESIGN_PORT` on this box.

Open side by side (same host, any of its addresses):

- `http://<host>:5173` — Vite HMR of `trainer/ui`
- `http://<host>:8000/__design` — scenario buttons

The Vite tab live-updates via the 400 ms `/poll` loop when it already has a
game (`st.MODE` set). Scenario switches are atomic from the tab's view: a
design-only middleware holds `/poll` and `/status` while the switch applies, so
the tab's in-flight poll answers late with the NEW game instead of observing the
abandon→new gap (which used to drop it to the start picker on every switch —
the SSE doorbell made that race deterministic). The remaining case — switching
**away from the "start" scenario**, where a client parked on the picker is not
polling at all — is covered by a dev-serve-only watchdog that
`design/vite.config.ts` injects (picker visible + server has a game → reload).
It never reaches a build or plain `npm run dev`; delete it
when the trainer-UI picker learns to watch `/status` itself.
If the wrapper's imports fail to resolve, install the UI dependencies in
`trainer/ui` (`cd trainer/ui && npm ci`).

## Live reload — and how it goes stale

| Edit | Reloads | How |
|---|---|---|
| `styles/*.css` | instant | vite CSS HMR |
| new Tailwind class in markup/TS | ~2 s | postcss regenerates the sheet |
| `src/**/*.ts`, `index.html` | instant | full page reload (no `import.meta.hot`); the server holds the game, so the scenario survives |
| `design/*.py`, `trainer/**/*.py` | ~2 s | uvicorn `--reload` (⚠ **resets the scenario** — the app is rebuilt) |

`DESIGN_RELOAD=0` disables the backend reload when you want to hold a state you are
studying. The watcher is `*.py`-only, so `npm run build` into `trainer/static/` does
not bounce the backend.

Install `design/requirements-dev.txt` (one package: `watchfiles`). Without it uvicorn
falls back to `StatReload`, which polls every file under `design/` + `trainer/` four
times a second — **6% CPU for the whole session**. Rigs never need it: the board
package already ships `uvicorn` with `uvloop`.

If either port is already taken, `design/dev.sh` exits. Run a second harness
on other ports rather than starting a half one.

Port collision — run a second harness beside the first:

```bash
DESIGN_PORT=8010 TRAINER_API=http://127.0.0.1:8010 VITE_PORT=5174 ./design/dev.sh
```

`dev.sh` exits non-zero if either port is taken rather than half-starting. (Before
this, the backend died on bind while vite came up on the *next* port and proxied to
the OLD backend — you then review a mix of two harnesses with no way to tell.)

## Which port shows your working tree

**`:5173` only.** `:8000/` serves `trainer/static/index.html` — the last `npm run
build`, not your source. Use `:8000` for `/__design` and the API; review design on
`:5173`.

## Live: land darts (visits sheet)

`/__design` → "Live: land darts" posts `/__design/add-visit?seat=N&darts=S5,S1,S1` (darts,
confirm, pull) or `/__design/add-dart?seat=N&darts=T20` (one held dart). Only the seat that is
up can throw — any other seat gets a 409 naming who is; a full visit still in the board is
pulled first. Like a scenario switch, the action is held from the tab so it lands in ONE
repaint. Online scenarios: a dart for the OTHER board moves the local replica by one dart
and stands in `open_visit` — what the bridge's poll does (it rebuilds the replica from the
journal, every committed throw included); its add-visit rewinds those darts and lands the whole
visit (standing darts first) through the routes, so the chalk gets the row.

The probe that took the screenshots: `python3 -m design.visit_sheet_probe`,
against a harness on :8010/:5174. That probe needs Playwright
(`python3 -m pip install playwright` and `playwright install chromium`).
The online probe is a paint-fidelity fake.

Use with the `*-sheet` scenarios: open a score card's sheet on :5173, land a visit for another
seat, watch whether the sheet stays open.

## What this is not

`online-bound` attaches a **paint-fidelity fake**. `live()` is False so
`/game/new` does not 409. There is no hub round-trip.

Detection is a stub too, but a *model-flavored* one: `StubModelSource` reports
`source = "model"` so `has_model: True` paints the Detect button and the
model-regime copy — what real boards show within ~15 min of first boot. Its
`propose()` returns a fixed T20 so clicking Detect actually places a dart. The
fresh-install manual regime ("no detection model yet" banner, no Detect button)
is the `no-model` scenario, not the default. No ONNX runs anywhere in here.

## Tests

```bash
cd open-dart-detection
python3 -m pytest design/tests -q
```

Not wired into CI (this package is outside `trainer/**` on purpose).
