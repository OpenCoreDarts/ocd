import pathlib
import re

import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app

_INDEX = pathlib.Path(__file__).resolve().parent.parent / "static" / "index.html"
pytestmark = pytest.mark.skipif(
    not _INDEX.exists(),
    reason="trainer/static/index.html is generated — run `npm run build` in trainer/ui",
)


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


def test_claim_ceremony_ships(tmp_path, mk_app):
    """Pane + user-manager entry points still ship in the HTML.

    The privacy behaviour (feedback refuses while claim is open) is covered by
    trainer/tests/ui/test_invariants.py::test_feedback_does_not_capture_while_claim_pane_is_open
    — that replaces the old openFb-body string-order grep.
    """
    html = TestClient(mk_app(_frames)).get("/").text
    assert 'id="claim-pane"' in html and 'id="user-chip"' in html
    assert 'id="claim-copy"' in html  # words ceremony still present


def test_qr_share_scan_forget_controls_ship(tmp_path, mk_app):
    """The QR share/scan-login/forget affordances and the identity-aware stats header ship in the
    served page (0.3.88)."""
    html = TestClient(mk_app(_frames)).get("/").text
    # share affordances on the words pane
    assert 'id="claim-copy"' in html and "paper is safer" in html and "qr_png" in html
    # scan-to-import
    assert 'id="claim-scan"' in html and 'id="claim-scan-file"' in html
    # no forced rear camera: a wall-mounted tablet's rear camera faces the wall
    assert 'capture="environment"' not in html and "/identity/scan" in html
    # forget this rig
    assert 'id="claim-forget"' in html and "/identity/forget" in html
    # identity-aware stats header (both literal branches)
    assert "stats from all your boards" in html and "no central stats yet" in html
    # claimHide must also wipe the picked photo (bundler may re-quote $() strings)
    assert "claim-scan-file" in html and (".value=''" in html or '.value=""' in html
                                          or ".value = ''" in html or '.value = ""' in html)


def test_index_and_games(tmp_path, mk_app):
    app = mk_app(_frames)
    cl = TestClient(app)
    r = cl.get("/")
    assert r.status_code == 200 and "board-svg" in r.text and "OCD" in r.text
    low = r.text.lower()
    assert 'href="/modes"' in r.text and "all game modes" in low
    assert 'href="/changelog"' in r.text and "what's new" in low
    g = cl.get("/games").json()
    assert set(g["modes"]) == {"count_up", "around_the_clock", "bobs_27", "shanghai", "x01",
                               "hs3", "treble20", "group_builder", "jdc", "checkout", "match501",
                               "around_the_world", "checkout_routes", "bermuda", "cricket",
                               "treble20_until", "finishing50",
                               "party501", "gotcha", "killer", "tictactoe", "golf",     # Play party
                               "pin_sniper", "beat_score", "scram"}


def test_modes_overview_page(tmp_path, mk_app):
    """Static overview of every playable mode — linked from the start screen."""
    app = mk_app(_frames)
    r = TestClient(app).get("/modes")
    assert r.status_code == 200
    html = r.text
    assert "Game modes" in html and "Back to trainer" in html
    # every registered playable family should appear by name (match501 is folded into X01)
    for needle in ("X01", "Cricket", "Around the Clock", "Around the World", "Count-Up",
                   "Shanghai", "High Score 3", "Treble 20", "JDC Challenge", "Bob's 27",
                   "Checkout 121", "Checkout Routes", "Bermuda Triangle", "Group Builder",
                   "Treble 20 · until", "Finishing 50"):
        assert needle in html, needle


def test_changelog_page(tmp_path, mk_app):
    """Player-facing point-release notes — linked from the start screen and /modes."""
    app = mk_app(_frames)
    r = TestClient(app).get("/changelog")
    assert r.status_code == 200
    html = r.text
    assert "What's new" in html and "Back to trainer" in html
    # point releases present (newest + foundational)
    for needle in ("0.7.17", "0.6.0", "0.5.0", "0.4.14", "0.3.82", "0.3.0"):
        assert needle in html, needle


def test_setup_pane_ships(tmp_path, mk_app):
    html = TestClient(mk_app(_frames)).get("/").text
    assert 'id="setup-pane"' in html and 'id="setup-slots"' in html
    assert "setup-n" not in html and 'id="setup-game"' in html
    assert "Playing with others?" in html and "Open Play" in html
    # no roster datalist any more: it filtered itself by the name in the box, and the chips
    # (#setup-roster) are the picker that always shows everyone — two pickers for one job
    assert 'id="setup-roster"' in html and 'id="roster-dl"' not in html
    assert "showSetup" in html and "scanLive" in html


def test_repeat_game_button_ships(tmp_path, mk_app):
    """New game (0.7.48) shares its row cell with a 🔁 repeat button that replays the last
    game's mode/players/config in one tap — no layout change to the row it lives in."""
    html = TestClient(mk_app(_frames)).get("/").text
    assert 'id="repeatgame"' in html
    assert '<i data-icon="repeat"></i></button>' in html     # the repeat icon (lib/icons), not 🔁
    assert "dt_last_game" in html   # persisted payload the button replays


# Guide open/close + policy text: trainer/tests/ui/test_invariants.py and test_panes.py.
# Fixed #guide-x CSS still asserted below as a build property.


def test_guide_styles_are_not_purgeable_tailwind(tmp_path, mk_app):
    """KEEP AFTER THE SPLIT: this asserts a BUILD property (no class in markup is
    missing from the emitted sheet), not a source string. Phase 2 repoints it at
    the built artifact.

    The guide is styled in PLAIN CSS on purpose: the inlined Tailwind sheet is pre-compiled
    and purged, so a utility class added to markup after the last compile is silently dead
    (that trap cost six releases). Guard the property that made it safe."""
    html = TestClient(mk_app(_frames)).get("/").text
    # After Vite singlefile, CSS may land in any <style> block — scan the whole document.
    sheet = html
    for sel in ("#guide .g-wrap", "#guide .g-rule", "#guide .g-chip"):
        assert sel in sheet, "guide CSS missing from the inlined sheet: " + sel
    guide = html[html.index('<div id="guide"'):html.index('id="settings-pane"')]
    guide = guide[guide.index('class="g-wrap"'):]      # the head row is the shared page shell
    used = set()
    for m in re.findall(r'class="([^"]+)"', guide):
        used.update(m.split())
    for c in used:
        if c.startswith("g-"):
            continue                       # custom CSS above
        esc = "." + c.replace("[", "\\[").replace("]", "\\]").replace("#", "\\#").replace("/", "\\/")
        assert esc in sheet, "dead Tailwind class in the guide (not in the compiled sheet): " + c


def test_multiplayer_rail_renders(tmp_path, mk_app):
    html = TestClient(mk_app(_frames)).get("/").text
    assert "to throw" in html and "s.multiplayer" in html


def _served(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1")).get("/").text


def test_leaderboard_bolds_current_players_no_you(tmp_path):
    html = _served(tmp_path)
    assert "CURRENT_PLAYERS" in html
    assert "(you)" not in html                 # the personal marker is gone entirely


def test_when_treats_naive_iso_as_utc(tmp_path):
    """Central used to emit bare ISO (no Z). Date.parse treats that as local, so a CEST tablet
    showed a just-set highscore as '2h ago'. when() must stamp Z on naive ISO strings."""
    html = _served(tmp_path)
    assert "function when(ts)" in html
    # the guard that appends Z when the string has no timezone offset
    # (bundler may re-quote and insert spaces: s+='Z' → s += "Z")
    assert re.search(r"s\s*\+=\s*['\"]Z['\"]", html), "when() must append Z to naive ISO"
    assert "Z|[+-]" in html or r"Z|[+-]" in html


def test_user_manager_ships(tmp_path):
    html = _served(tmp_path)
    assert 'id="user-chip"' in html and 'id="user-pane"' in html
    assert "openUserManager" in html and 'id="name" type="hidden"' in html


def test_post_game_summary_ships(tmp_path):
    html = _served(tmp_path)
    assert 'id="summary-pane"' in html and "summaryStats" in html and "showSummary" in html


def test_post_game_summary_spinner_and_fallback(tmp_path):
    """Spinner then fill; fetch failure must not leave spinner (dispute-UI T5 class of bug)."""
    html = _served(tmp_path)
    assert 'id="summary-spinner"' in html
    assert "loading stats" in html.lower()
    assert "showSummaryFallback" in html
    assert 'id="summary-fallback"' in html
    assert 'id="summary-recap"' in html
    assert 'id="recap-board-host"' in html
    assert "function paintRecapDots" in html
    assert "function ensureRecapBoard" in html
    assert "RECAP_BOARD_READY" in html
    #: the card is about the board, not a model
    assert "right first time" in html and "changed by the second look" in html
    assert " · your last " in html and "the board missed" in html
    assert "your usual on this board" not in html          # never a second "usual"
    assert "corrected by you" in html and "to another field" in html
    assert "your acceptance with this model" not in html and "median fix" not in html


def test_bounce_and_miss_sector_display(tmp_path):
    """A held bounce shows as BO (a real dart that left, not a bad aim); a held miss keeps
    its sector as M11 so the player sees WHERE it went. The Bounce button must go through
    /review/bounce, not fabricate a {200,0} point via /review/correct."""
    html = _served(tmp_path)
    assert "function fmtScore" in html
    assert "/review/bounce" in html
    assert "'BO'" in html or '"BO"' in html
    assert "MISS·" not in html
    assert '"M" + h.sector' in html or "'M'+" in html or '"M"+' in html
    # inner bull displays as 50, never the word Bull
    assert "h.score === \"BULL\") return \"50\"" in html or "h.score==='BULL') return '50'" in html
    # the fabricated bounce point must be GONE from the page
    assert "x:200,y:0" not in html


def test_frontend_build_stamp_matches_deb_version(tmp_path):
    """FE_BUILD is the on-screen answer to "which frontend is this device running?" — three rounds
    of perf fixes were judged through a possibly-stale tab because nothing on screen said. It must
    NEVER drift from the deb version; this pin makes a version bump without the matching FE_BUILD
    bump (or vice versa) a test failure. The stamp lives in the gear pane (#ver-info) since the
    corner badge was retired for screen estate."""
    import pathlib
    ver = (pathlib.Path(__file__).resolve().parents[2] / "packaging" / "ocd-core"
           / "VERSION").read_text().strip()
    html = _served(tmp_path)
    # Source has const FE_BUILD='…'; the bundler may constant-fold it into the
    # ver-info string "fe <ver> · server …". Either form pins the stamp to VERSION.
    assert (
        "const FE_BUILD='%s'" % ver in html
        or 'const FE_BUILD="%s"' % ver in html
        or ("fe %s" % ver) in html
    ), "FE_BUILD stamp %r missing from served HTML" % ver
    assert "ver-info" in html


def test_stale_tab_reload_banner_compares_fe_build_to_status_version():
    """v9: daily beta restart under an open mid-match tab froze the UI. The
    existing reloadIfStale only auto-reloads on the start screen and never
    even polls while a game is live. Mid-game: show a tap-to-reload banner
    when FE_BUILD !== /status.version; start screen still auto-reloads.
    """
    root = pathlib.Path(__file__).resolve().parents[1]
    html = (root / "ui" / "index.html").read_text()
    assert 'id="stale-tab-banner"' in html
    assert "updated — tap to reload" in html.lower()
    assert "tap to reload" in html.lower()
    watch = (root / "ui" / "src" / "lib" / "stale_tab.ts").read_text()
    assert "__FE_BUILD__" in watch
    assert "stale-tab-banner" in watch
    # telemetry.deb_version() is "dev" off-box; treating that as a mismatch
    # infinite-reloads the start screen (every Playwright test).
    assert "v === 'dev'" in watch or 'v === "dev"' in watch
    poll = (root / "ui" / "src" / "app" / "poll.ts").read_text()
    assert "reloadIfStale" in poll


def test_layout_pass_side_column_width_is_what_the_board_leaves():
    """The BOARD is sized first — max height, square —
    and the side column takes the leftover width. That lives in custom.css
    (#board-col / #side-col, purge-proof), so index.html must carry those ids and
    must NOT reintroduce a fixed/clamped landscape width on the column.
    """
    root = pathlib.Path(__file__).resolve().parents[1]
    html = (root / "ui" / "index.html").read_text()
    assert 'id="board-col"' in html
    side = re.search(r'<div id="side-col" class="([^"]+)"', html)
    assert side
    assert "landscape:w-80" not in side.group(1)
    assert "clamp(" not in side.group(1)
    css = (root / "ui" / "styles" / "custom.css").read_text()
    assert "#board-col{" in css.replace(" ", "") or "#board-col" in css
    assert "orientation:landscape" in css


def test_online_banner_shrinks_the_board_like_local_501_cards():
    """Hosted / LAN-bound online cards sit above #controls (unlike #match-board,
    which lives inside it). Without the same 22rem board shrink, the session row
    is clipped under the Android nav on ocdarts.com/board. Hosted also sizes
    the shell in svh so persistent browser chrome is not painted over."""
    root = pathlib.Path(__file__).resolve().parents[1]
    css = (root / "ui" / "styles" / "custom.css").read_text()
    flat = css.replace(" ", "").replace("\n", "")
    # The allowance is ONE formula (it was written out per case, and again
    # for the hosted page): viewport height minus --board-chrome, each case setting its own.
    assert "calc(var(--board-vh,100dvh)-var(--board-chrome))" in flat
    # keyed on data-board (render.ts states the mode on #game-shell) instead of :has(.hidden)
    # Tic-Tac-Toe's grid joined the card boards in Play v2 (0.11.78).
    assert ('#game-shell:is([data-board="cards"],[data-board="cricket"],[data-board="tictactoe"],'
            '[data-board="bulloff"])#board-col{--board-chrome:23.5rem;') in flat
    # 29.5rem: the online turn line ("Your turn" / "Bob is throwing") sits
    # above the cards — the board gives up its height so the session row stays tappable.
    # The route moved into the dart fields, so the card row is gone.
    assert "#game-shell:has(#online-banner:not(.hidden))#board-col{--board-chrome:29.5rem;" in flat
    assert "#online-banner:not(.hidden)" in css.replace(" ", "") or \
        "#online-banner:not(.hidden)" in css
    assert "html[data-hosted]{--board-vh:100svh}" in flat
    html = (root / "ui" / "index.html").read_text()
    assert 'id="online-banner-meta"' in html


def test_layout_pass_preserves_load_bearing_ids_and_status_bar_contract():
    """Classes-only: ids Playwright and render.ts address must stay."""
    root = pathlib.Path(__file__).resolve().parents[1]
    html = (root / "ui" / "index.html").read_text()
    for i in ("controls", "darts", "status-bar", "match-ui-root", "match-board",
              "stale-tab-banner", "online-banner", "online-banner-line",
              "save", "visit", "newgame"):
        assert 'id="%s"' % i in html, i
    bar = re.search(
        r'<div id="status-bar" class="([^"]+)"[^>]*>(.*?)</div>\s*</div>',
        html, re.S)
    assert bar, "status-bar block missing"
    # two cells, verb | sentence; their widths are the stylesheet's (11fr 14fr, 9fr 16fr in
    # portrait) — the markup only has to keep it a grid of exactly these two children
    assert "grid" in bar.group(1).split()
    kids = re.findall(r'<div id="(ready|msg)"', bar.group(2))
    assert kids == ["ready", "msg"], kids


def test_two_correction_styles_two_renderers_and_the_error_canary(tmp_path):
    """The gear offers exactly two correction styles and two renderers — independent axes.

    Was: three styles including glide. Glide is no longer offered (0.7.14): its native-scroll
    panning came with Chrome's directional scroll lock, and raster does the same job without
    surrendering the gesture. What this still pins is the runtime error canary — an undefined
    identifier passes `node --check` and killed detection for four spike rounds; the canary is the
    console of last resort on a hot-swapped tablet.
    """
    html = _served(tmp_path)
    assert 'value="glide"' not in html, "glide must not be offered any more"
    assert 'value="tap"' in html and 'value="crosshair"' in html
    assert 'id="set-render"' in html, "the renderer is its own setting"
    assert 'value="svg"' in html and 'value="raster"' in html
    assert 'id="board-baked"' in html, "raster needs the baked <image> node"
    assert "unhandledrejection" in html
    # the classic default stays touch-action:none — we own every gesture now
    assert "#board-svg{touch-action:none}" in html

def test_no_tailwind_play_cdn(tmp_path):
    """The Play CDN's MutationObserver recompiled styles on DOM mutations — measured ~100ms
    main-thread stalls per mutation on the tablet (the whole 'crosshair is laggy' saga) — and made
    the UI need internet just to style itself. The CSS is compiled statically and inlined; the CDN
    must never come back."""
    html = _served(tmp_path)
    assert '<script src="https://cdn.tailwindcss.com"' not in html   # (a comment may NAME it)
    assert "--tw-ring-offset-shadow" in html      # the compiled sheet is actually inlined


def test_runtime_smoke_top_level_executes(tmp_path):
    """Execute the page's top-level JS under DOM stubs (node). Catches what node --check cannot:
    TDZ/undefined-identifier crashes at load — the class that shipped a DEAD page as 0.4.14
    (startup call before its declarations; every static pin passed) and killed detection for four
    spike rounds (deleted meter variable). Skips when node is unavailable."""
    import pathlib
    import re
    import shutil
    import subprocess
    import pytest
    if not shutil.which("node"):
        pytest.skip("node not available")
    html = _served(tmp_path)
    js = "\n".join(re.findall(r"<script>(.*?)</script>", html, re.S))
    jsf = tmp_path / "ui.js"
    jsf.write_text(js)
    harness = pathlib.Path(__file__).with_name("runtime_smoke.js")
    r = subprocess.run(["node", str(harness), str(jsf)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, "runtime smoke failed:\n" + r.stdout + r.stderr

def test_pwa_manifest_data_uri_parses(tmp_path, mk_app):
    """The manifest is an inline data: URI, and a raw '#' in it starts a FRAGMENT —
    everything after the first one is discarded by the browser, so the JSON is
    truncated mid-string and never parses. Chrome on the rig reported
    "Manifest: Line: 1, column: 95, Syntax error", which is exactly the '#' in
    "background_color":"#0b0f14". Colours must be %23-encoded, like the inner SVG
    icon URI already is. Symptom when broken: iOS Add-to-Home-Screen silently falls
    back to default name/icon/theme."""
    import json
    from urllib.parse import unquote

    html = TestClient(mk_app(_frames)).get("/").text
    # the href is single-quoted and the JSON inside it is full of double quotes, so
    # match the opening quote and capture up to the SAME character
    m = re.search(r"""rel=["']manifest["']\s+href=(['"])data:application/manifest\+json,(.*?)\1""",
                  html, re.S)
    assert m, "no inline manifest found"
    raw = m.group(2)
    assert "#" not in raw, (
        "raw '#' in the manifest data URI truncates it at the fragment: %r"
        % raw[max(0, raw.index("#") - 40):raw.index("#") + 10])
    doc = json.loads(unquote(raw))
    assert doc["name"] and doc["icons"], "manifest parsed but is missing name/icons"


def test_model_picker_ships_in_the_settings_pane(tmp_path, mk_app):
    """The UI is a BUILT artifact — these greps are the only thing that catches a change made in
    trainer/ui/src that was never rebuilt into trainer/static/index.html."""
    html = TestClient(mk_app(_frames)).get("/").text
    assert 'id="model-section"' in html
    assert 'id="set-model-src"' in html and 'id="set-model-ver"' in html
    assert 'id="model-note"' in html
    assert "Follow stable" in html and "Manual — pin a version" in html
    assert "/models/select" in html          # the handler made it through the bundle


def test_backup_section_ships_in_the_settings_pane(tmp_path, mk_app):
    """Same rule as the model picker: the tablet serves the built HTML, so a Backup
    section that exists only in trainer/ui/src is not on the board."""
    html = TestClient(mk_app(_frames)).get("/").text
    for element_id in ("backup-section", "backup-dir", "backup-daily",
                       "backup-save", "backup-export", "backup-msg", "backup-list",
                       "backup-keys", "backup-keys-box", "backup-pass"):
        assert 'id="%s"' % element_id in html
    assert "Export now" in html
    assert "/backup/import" in html
    assert "The current copies are kept on the board." in html


def test_settings_is_reachable_before_a_game_starts(tmp_path, mk_app):
    """The original ⚙ is on the IN-GAME screen — unreachable until you are already playing, which
    is the wrong moment to pick a correction style or a model. Every pre-game screen needs one:
    #start (the mode menu you land on and return to via "New game"), #setup-pane (player setup) and
    #play-opts-pane (Play's options). The first attempt only added it to #setup-pane, one screen too deep to be found."""
    html = TestClient(mk_app(_frames)).get("/").text

    # the start screen's keys live in its floating bottom bar, shown on the three home views
    # from the bar's tag to the end of the bar
    bar = html[html.index('id="home-bar"'):html.index('<!-- Hosted-only wait/error surface')]
    assert 'id="start-settings"' in bar, "no ⚙ in the start screen's bottom bar"

    setup = html[html.index('id="setup-pane"'):]
    assert 'id="setup-settings"' in setup[:1200], "no ⚙ on the player-setup pane"

    options = html[html.index('id="play-opts-pane"'):]
    assert 'id="play-opts-settings"' in options[:900], "no ⚙ on Play's options screen"


def test_recap_has_a_feedback_button(tmp_path, mk_app):
    """A player looking at a wrong stat on the game-over screen needs to report it from THERE —
    openFb() screenshots the current screen, so the recap (and its stats) rides along."""
    html = TestClient(mk_app(_frames)).get("/").text
    summary = html[html.index('id="summary-pane"'):]
    assert 'id="summary-fb"' in summary and "Feedback" in summary


def test_recap_names_the_mode_and_has_a_share_button(tmp_path, mk_app):
    """Game-over used to say only 'Game over' — the variant (301 SO, cricket cut-throat, …)
    was already in state and must be on the recap. Share sits next to Feedback."""
    html = TestClient(mk_app(_frames)).get("/").text
    start = html.index('id="summary-pane"')
    summary = html[start:start + 8000]
    assert 'id="summary-mode"' in summary
    assert 'id="summary-share"' in summary and "Share" in summary
    # 💬 is a head icon beside ✕; Share is a quiet key in the bar under the work.
    head = summary[:summary.index('class="pg-body')]
    assert 'id="summary-fb"' in head and 'id="summary-share"' not in head


def test_game_over_status_has_share_next_to_feedback(tmp_path, mk_app):
    """The OVER screen keeps the live full board, and Share is reachable there, not only on
    the recap overlay (a player asked for the full board). It
    sits beside See results in the primary row — a ninth cell made the menu row's buttons
    narrower than 46 px."""
    html = TestClient(mk_app(_frames)).get("/").text
    controls = html[html.index('id="controls"'):html.index('id="summary-pane"')]
    main = controls[controls.index('id="action-main"'):controls.index('id="dart-count-family"')]
    assert '<button id="results"' in main and '<button id="share"' in main
    assert '<button id="fb"' in controls


def test_fieldab_mask_copy_is_served(tmp_path, mk_app):
    """Blind field A/B must hide which model is serving — corrections are the gold, not the name."""
    html = TestClient(mk_app(_frames)).get("/").text
    assert "blind A/B running — model hidden" in html


def test_dispute_prompt_names_a_button_that_exists(tmp_path, mk_app):
    """On a scoring miss, the dispute prompt said 'tap Pull darts' but batch mode HAS no such
    button — the player tapped ✓ Confirm visit, which commits darts and can never rewrite a
    stale anchor. The prompt copy, the escalated anchor-suspect copy, and the save-slot label
    they both point at must ship together."""
    html = TestClient(mk_app(_frames)).get("/").text
    # Short instructions at the title size; the prompts
    # name the key by its first word, the key itself still says "🖐 Pulled — re-sync"
    assert "Pull your darts, then tap 🖐 Pulled" in html
    assert "⚠ Board not empty — pull ALL darts, then tap 🖐 Pulled (stuck? 📷 Cameras)" in html
    # once the board's 60 s re-read went unanswered, the way out said outright
    assert "The board still sees darts — pull ALL, then tap 🖐 Pulled" in html
    assert "🖐 Pulled — re-sync" in html                 # the slot label literal
    assert html.count("tap 🖐 Pulled") >= 4               # four prompts name it


def test_game_over_see_results_button_is_served(tmp_path):
    """The post-game recap is reached via #results ('See results'). Lean polls never
    carry game_over events, so renderView must unhide this from is_over — the button
    itself still has to ship in the built page."""
    html = _served(tmp_path)
    assert 'id="results"' in html
    assert "See results" in html
    assert "showSummary" in html or "summary-pane" in html


def test_low_global_banner_ships(tmp_path):
    """Observe-only all-cameras-slow banner — DOM id + copy, no restart language."""
    html = _served(tmp_path)
    assert 'id="low-global-banner"' in html
    assert "all cameras running slow" in html
    assert "restarting" not in html.lower()


def test_utility_row_offers_cameras_not_calibrate(tmp_path):
    """Look first, then decide. Calibration moves inside
    the viewer; the start-screen button is look-first when a calibration already exists
    and only launches the wizard on a never-calibrated rig."""
    html = _served(tmp_path)
    assert "📷 Cameras" in html
    assert 'id="cameras-pane"' in html
    # #calib-start lives on the start screen (first-time / after-a-bump), not inside #setup-pane
    assert 'id="calib-start"' in html, "start screen keeps the calibrate entry point"
    assert "looks at the cameras first" in html, (
        "start-screen calibrate must advertise look-first, not imply an immediate re-solve"
    )


def test_the_drift_warning_is_tappable_and_leads_to_the_cameras(tmp_path):
    """'⚠ recalibrate (board is 1.2° off)' was plain text — the one question it raises
    ('did it move?') had no answer behind it. Since 0.11.45 the status line's camera warning is the
    moved-camera notice, and it still leads to the Cameras pane, at that camera."""
    html = _served(tmp_path)
    i = html.index("dismissCameraNotice('")      # the status line's ✕ on the notice
    assert "openCameras(" in html[max(0, i - 400):i], html[max(0, i - 400):i]


def test_fullscreen_surfaces_are_dvh_sized_like_the_game_shell():
    """(Android 15, Brave/Chromium 135+): on the New-game page, a
    swipe up at the bottom pulled the in-game button strip into view under the
    Android nav bar.

    Chromium's edge-to-edge "chin" is a browser control that scrolls away, and
    #start (viewport-filling + scrollable) is promoted to the root scroller, so
    scrolling it hides the chin and the viewport grows by the nav-bar height.
    #game-shell is h-[100dvh] and grows at once; a `fixed inset-0` surface is
    sized by the layout viewport and did not — the shell's bottom rows peeked
    out beneath it. Every full-screen surface must therefore be sized in the
    SAME unit as the shell (height:100dvh), never by inset-0 alone.

    The rule lives in custom.css (purge-proof); this test keeps it covering
    every `fixed inset-0` element in index.html so a new pane cannot regress it.
    """
    root = pathlib.Path(__file__).resolve().parents[1]
    html = (root / "ui" / "index.html").read_text()
    surfaces = re.findall(
        r'<div id="([^"]+)" class="[^"]*\bfixed inset-0\b[^"]*"', html)
    assert "start" in surfaces and "setup-pane" in surfaces, surfaces
    css = (root / "ui" / "styles" / "custom.css").read_text()
    rule = re.search(r"^((?:#[\w-]+,?)+)\{height:100dvh;bottom:auto\}", css, re.M)
    assert rule, "custom.css lacks the 100dvh full-screen-surface rule"
    covered = set(rule.group(1).replace("#", "").split(","))
    missing = [s for s in surfaces if s not in covered]
    assert not missing, "fixed inset-0 surfaces not sized 100dvh: %s" % missing
    # #glow is nested in #game-shell (absolute inset 0), so it inherits the
    # shell's 100dvh box instead of being a second fixed overlay.
    glow = re.search(r"#glow\{[^}]*\}", css)
    assert glow, "missing #glow rule"
    assert "position:absolute" in glow.group(0).replace(" ", "")
    assert "pointer-events:none" in glow.group(0).replace(" ", "")


def test_recap_keeps_last_visit_board_still():
    """Hosted recap attaches the last 178 mm warp; LAN has no src so it stays hidden."""
    root = pathlib.Path(__file__).resolve().parents[1]
    html = (root / "ui" / "index.html").read_text()
    assert 'id="recap-warp"' in html
    assert 'id="recap-warp-img"' in html
    assert "the board, never the room" in html
    boot = (root / "ui" / "src" / "app" / "relay_boot.ts").read_text()
    assert "recap-warp" in boot
    assert "board.still/visit.warp" in boot


def test_hosted_error_controls_exist_in_the_built_page():
    """main.ts::hostedEls() looks these up by id; a dropped element makes the
    hosted overlay silently inert (the claim link shipped that way once)."""
    html = _INDEX.read_text(encoding="utf-8")
    for el in ("relay-error", "relay-error-msg", "relay-error-retry",
               "relay-error-back", "relay-error-void", "relay-error-claim"):
        assert 'id="%s"' % el in html, "missing #%s in the built page" % el


def test_stats_has_a_feedback_button_in_its_head_row():
    """A confusing figure is reported from where it is, as on
    the leaderboards, the recap and the cameras."""
    html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text()
    head = html[html.index('<h2 id="stats-title"'):html.index('id="stats-close"')]
    assert 'id="stats-fb"' in head and 'aria-label="Feedback"' in head
    assert html.count("stats-fb") >= 2                     # drawn in the head row and wired in the bundle


def test_on_a_phone_the_shown_quick_card_spans_the_row():
    """The home's quick card on a phone: whichever of Resume, Play again and the
    first-run card is shown spans both columns. `:first-child` used to hit the hidden Resume card,
    so Play again sat half wide beside an empty cell."""
    root = pathlib.Path(__file__).resolve().parents[1]
    css = (root / "ui" / "styles" / "custom.css").read_text().replace(" ", "")
    block = css[css.index("@media(max-width:620px){#home.home-quick"):]
    block = block[:block.index("}}") + 2]
    for card in ("#home#resume-card", "#home#home-again", "#home#home-firstrun"):
        assert card in block
    assert ":first-child" not in block
