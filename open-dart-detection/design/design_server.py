"""create_app + seeding + /__design switcher. Never point this at a real rig."""
from __future__ import annotations

import asyncio
import os
import time
import tempfile
from pathlib import Path

import uvicorn
from fastapi import HTTPException
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from design.scenarios import SCENARIOS, NotUp, add_dart, add_visit, apply_scenario
from design.seed import seed_calibration, seed_roster
from design.stub_rig import StubModelSource, StubMonitor, _blank_frames
from trainer.server import create_app


# ── switch hold ───────────────────────────────────────────────────────────────────────
# A scenario switch is abandon → game/new → replayed visits: hundreds of ms of "no
# game". The tab polls every 400ms AND the SSE doorbell fires an immediate poll off the
# abandon event, so without a hold it reliably sees the gap — and render.ts (correctly,
# for a real board restart) drops to the start picker and parks. Every switch then
# needed a manual tab reload. Held reads simply answer late, with the NEW game.
SWITCH_HOLD_MAX_S = 5.0                 # belt: a leaked flag must not wedge the harness
_INTERNAL_HEADER = b"x-design-internal"  # apply_scenario's own reads must not self-hold
_HELD_PATHS = ("/poll", "/status")


class _HoldReadsDuringSwitch:
    """Pure ASGI on purpose: BaseHTTPMiddleware would sit in the /events SSE path,
    whose cancellation behaviour is exactly what the drain-cap saga was about."""

    def __init__(self, inner, state):
        self.inner = inner
        self.state = state

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and scope["path"] in _HELD_PATHS
                and not any(k == _INTERNAL_HEADER for k, _ in scope["headers"])):
            deadline = asyncio.get_event_loop().time() + SWITCH_HOLD_MAX_S
            while (getattr(self.state, "design_switching", False)
                   and asyncio.get_event_loop().time() < deadline):
                await asyncio.sleep(0.05)
        await self.inner(scope, receive, send)


def build_app(data_dir: str):
    # Blank frames: no hand will leave. Don't burn the production clean-board wait.
    from trainer import params
    params._CLEAN_BOARD_WAIT_S = 0.0
    params._CLEAN_BOARD_TRIES = 3

    seed_calibration(data_dir)
    # Model regime by default (has_model: True) — what real boards converge to within
    # ~15 min. The no-model fresh-install paint is a scenario, not the accident it was.
    # One session name per PROCESS, as on a rig (a start-up timestamp). A constant here made
    # every reload reuse the run ids of the process before it — same data dir, round counter
    # back at 0 — so anything read back from the stats store (the chalkboard) showed the
    # darts of earlier scenarios mixed into the current game.
    boot = "design-%d" % time.time()
    app = create_app(
        data_dir,
        capture_fn=_blank_frames,
        ts_fn=lambda: boot,
        monitor=StubMonitor(),
        throw_source=StubModelSource(),
        model_version="design-stub",
        batch_review=True,
        telemetry_start=False,
    )
    # Before seed_roster: its TestClient STARTS the app, which freezes the middleware
    # stack — add_middleware after that raises. Seeding itself is never held (flag off).
    app.state.design_switching = False
    app.add_middleware(_HoldReadsDuringSwitch, state=app.state)
    seed_roster(app)
    _mount_switcher(app)
    return app


def _mount_switcher(app) -> None:
    buttons = "\n".join(
        '<button type="button" data-name="%s">%s</button>' % (name, sc.label)
        for name, sc in SCENARIOS.items()
    )
    page = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<title>OCD design switcher</title>
<style>
  body{font:14px/1.4 system-ui,sans-serif;background:#1a1a2e;color:#eee;margin:16px}
  h1{font-size:16px;color:#00d4aa;margin:0 0 12px}
  p{color:#9aa4b2;max-width:36rem}
  button{display:block;width:100%%;max-width:22rem;text-align:left;margin:0 0 6px;
    padding:8px 10px;border:1px solid #3a4a7a;border-radius:8px;background:#16213e;
    color:#eee;cursor:pointer}
  button:hover{border-color:#00d4aa}
  button.on{outline:2px solid #00d4aa;background:#0f3d34}
  #err{color:#ff6b6b;white-space:pre-wrap}
</style></head>
<body>
<h1>Design scenarios</h1>
<p>Posts into the local trainer. The Vite tab at :5173 rev-resyncs from /poll.
A stuck client-side pane just needs a reload. Never point this server at a rig.</p>
<p>Home and match-panel mocks are not part of this tree.</p>
<p><a href="/__design/space/" style="color:#7cc4ff">Panel space report</a> — run <code>python3 -m design.space_report</code> to refresh it.</p>
<div id="btns">%s</div>
<h1 style="margin-top:18px">Live: land darts</h1>
<p>Open a visits sheet on :5173, then land a visit for a seat and watch whether it stays open.
Only the seat that is up can throw (409 otherwise). Online scenarios: one dart of the other board
moves the replica by one dart (as the bridge's poll does) and stands in the turn line; its visit
lands with the pull.</p>
<div id="live">
  <label>seat <select id="seat"><option>0</option><option>1</option><option>2</option></select></label>
  <label>darts <input id="darts" value="S5,S1,S1" size="12"></label>
  <button type="button" data-live="add-visit">Add a visit (confirm + pull)</button>
  <button type="button" data-live="add-dart">Add one dart (first of the darts)</button>
</div>
<pre id="live-out" style="color:#9aa4b2"></pre>
<pre id="err"></pre>
<script>
let cur = null;
document.getElementById('btns').addEventListener('click', async (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  const name = b.dataset.name;
  document.getElementById('err').textContent = '';
  const r = await fetch('/__design/scenario/' + name, {method: 'POST', headers: {'Content-Type': 'application/json'}});
  if (!r.ok) {
    document.getElementById('err').textContent = r.status + ' ' + await r.text();
    return;
  }
  cur = name;
  for (const x of document.querySelectorAll('#btns button')) {
    x.classList.toggle('on', x.dataset.name === cur);
  }
});
document.getElementById('live').addEventListener('click', async (e) => {
  const b = e.target.closest('button[data-live]');
  if (!b) return;
  const seat = document.getElementById('seat').value;
  const darts = document.getElementById('darts').value;
  const out = document.getElementById('live-out');
  const r = await fetch('/__design/' + b.dataset.live + '?seat=' + seat
    + '&darts=' + encodeURIComponent(darts), {method: 'POST', headers: {'Content-Type': 'application/json'}});
  const t = await r.text();
  if (!r.ok) { out.textContent = r.status + ' ' + t; return; }
  const s = JSON.parse(t).state || {};
  out.textContent = 'ok · remaining ' + JSON.stringify(s.remaining || s.score)
    + ' · up: ' + (s.current_player || '');
});
</script>
</body></html>
""" % buttons

    @app.get("/__design", response_class=HTMLResponse)
    def design_page():
        return page

    # The space report (python3 -m design.space_report) is plain files; serve whatever the
    # last run wrote. check_dir=False: the folder does not exist until the first run.
    from pathlib import Path
    from fastapi.staticfiles import StaticFiles
    app.mount("/__design/space", StaticFiles(
        directory=str(Path(__file__).resolve().parent / "out" / "space"), html=True, check_dir=False),
        name="design-space")
    # Clickable mocks (plain HTML, no build): /__design/mock/<file>.html — open them on the
    # tablet over the LAN like the scenario switcher.
    app.mount("/__design/mock", StaticFiles(
        directory=str(Path(__file__).resolve().parent / "mocks"), html=True, check_dir=False),
        name="design-mock")

    @app.post("/__design/scenario/{name}")
    def design_apply(name: str):
        if name not in SCENARIOS:
            raise HTTPException(status_code=404, detail="unknown scenario")
        cl = TestClient(app)
        cl.headers[_INTERNAL_HEADER.decode()] = "1"   # bypass the hold — or we self-deadlock
        app.state.design_switching = True             # tab reads answer late, with the NEW game
        try:
            return apply_scenario(cl, name)
        finally:
            app.state.design_switching = False

    def _live(fn, seat: int, darts: str):
        """One live action, held like a switch: the tab sees the visit land in ONE repaint, not
        dart by dart (the darts of a pass-the-board visit are held on this board for a moment)."""
        cl = TestClient(app)
        cl.headers[_INTERNAL_HEADER.decode()] = "1"
        app.state.design_switching = True
        try:
            return fn(cl, seat, [d.strip().upper() for d in darts.split(",") if d.strip()])
        except NotUp as e:
            raise HTTPException(status_code=409, detail=str(e))
        finally:
            app.state.design_switching = False

    @app.post("/__design/add-visit")
    def design_add_visit(seat: int, darts: str = "S5,S1,S1"):
        return _live(lambda cl, s, d: add_visit(cl, s, d or None), seat, darts)

    @app.post("/__design/add-dart")
    def design_add_dart(seat: int, darts: str = "S5"):
        return _live(lambda cl, s, d: add_dart(cl, s, (d or ["S5"])[0]), seat, darts)


DATA_ENV = "OCD_DESIGN_DATA"


def app_factory():
    """Entry point for uvicorn's reloader, which imports this in a FRESH process.

    The data dir must arrive through the environment: a `tempfile.mkdtemp()` here would
    hand every reload a new empty dir, dropping the seeded calibration (red banner) and
    roster. Re-seeding the SAME dir is safe — `roster.remember()` dedupes by name and
    `seed_calibration` writes with `exist_ok=True`.
    """
    data = os.environ.get(DATA_ENV)
    if not data:
        raise RuntimeError("%s unset — start the harness via main() / dev.sh" % DATA_ENV)
    return build_app(data)


def main() -> None:
    port = int(os.environ.get("DESIGN_PORT", "8000"))
    host = os.environ.get("DESIGN_HOST", "0.0.0.0")
    # Reuse the dir across reloads; a caller may also pin one to keep a scenario.
    data = os.environ.get(DATA_ENV) or tempfile.mkdtemp(prefix="ocd-design-")
    os.environ[DATA_ENV] = data          # inherited by the reloader's child process
    reload_on = os.environ.get("DESIGN_RELOAD", "1") != "0"

    # serve_kwargs caps graceful drain at 2s (when this uvicorn knows the kwarg).
    # Without it a reload NEVER completes while a browser tab holds the /events SSE
    # open — uvicorn waits forever on a handler parked in asyncio.to_thread(bus.wait)
    # that cancel() cannot reach (same hang trainer/tests/conftest.py documents; seen
    # live as "Waiting for connections to close" with the whole API dead).
    from trainer.__main__ import serve_kwargs
    kw = serve_kwargs(uvicorn.Config, port, host=host)

    print("design data dir:", data, flush=True)
    print("switcher: http://%s:%d/__design  (loopback + LAN)" % (host, port), flush=True)

    if not reload_on:
        uvicorn.run(build_app(data), log_level="info", **kw)
        return

    # Python edits (scenarios.py, trainer routes) reload without a manual bounce.
    # uvicorn's watcher is *.py-only, so a UI rebuild into trainer/static does NOT
    # bounce the backend.  a reload rebuilds the app: the in-memory game resets and
    # you re-pick a scenario. DESIGN_RELOAD=0 to hold a state you are studying.
    root = Path(__file__).resolve().parents[1]
    print("reload: watching design/ + trainer/ (*.py) — a reload RESETS the scenario", flush=True)
    uvicorn.run(
        "design.design_server:app_factory",
        factory=True,
        reload=True,
        reload_dirs=[str(root / "design"), str(root / "trainer")],
        log_level="info",
        **kw,
    )


if __name__ == "__main__":
    main()
