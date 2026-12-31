/**
 * Entry point: wiring only. Module init order below is load-bearing (it is the order
 * the old inline script ran in); every behaviour lives in app/, panes/ and lib/.
*/
import { st } from './lib/state'
import { initPress } from './lib/press'
import { initLongPressTip } from './lib/long_press_tip'
import { hydrateIcons } from './lib/icons'
import {
  zoomReset,
  wireCrosshairHooks,
  wirePanHooks, initBoardInput,
  wireDrawHooks,
} from './lib/board'
import { startPolling } from './app/poll'
import { cancelOppZoom, oppZoomHolding } from './app/visit'
import { boardFetch } from './lib/transport'
import { isHostedSession } from './lib/online/hosted_player'
import { withCountedPrefix, visitForSlots } from './lib/visit_slots'
import { startContactWatchdog, startResumeResync } from './app/contact'
import { bindRenderHooks, renderView, announce } from './app/render'
import { init as initActions, place, reviewAdd, reviewCorrect, correctLast } from './app/actions'
import { setVisitTotal, renderSlots, renderHeld, renderReviewHint } from './app/visit'
import { init as initGuide } from './panes/guide'
import { init as initHelp } from './panes/help'
import { initGlow } from './lib/glow'
import { init as initStart, boot, renderStartMsg, refreshResumable, canStartFromHere, confirmAbandonIfPlaying, gameOwner } from './panes/start'
import { init as initStats } from './panes/stats'
import { init as initSettings } from './panes/settings'
import { initUiExtensions } from './lib/ui_extensions'
import { init as initUsers } from './panes/users'
import { init as initFeedback } from './panes/feedback'
import { init as initReports } from './panes/reports'
import { init as initLeaderboard } from './panes/leaderboard'
import { init as initSummary } from './panes/summary'
import { init as initCalibrate } from './panes/calibrate'
import { init as initCameras } from './panes/cameras'
import { init as initOrient } from './panes/orient'
import { init as initSetup, bindSetupHooks } from './panes/setup'
import { init as initGuest } from './panes/guest'
import { init as initCallouts } from './panes/callouts'
import { init as initPin } from './panes/pin'
import { initSharing } from './panes/sharing'
import { init as initJoin } from './panes/join'
import { init as initGamePlayers } from './app/game_players'
import { init as initTournaments, onGameView as tournamentView } from './panes/tournaments'
import { init as initPlay, returnToPlayHome } from './panes/play'
import { initViews, setView } from './app/views'
import { initPaneNav, setViewNav, viewNavChanged } from './app/pane_nav'
import { setHostedSession } from './lib/online/hosted_player'
import { pendingTransport, setBoardTransport } from './lib/transport'
import { startHosted } from './app/hosted_boot'
import { enterViewer, startViewer } from './app/viewer'
import { viewerAsked } from './lib/viewer'
import { followAsked } from './lib/follow'
import { startFollow } from './app/follow'
import { init as initFollowCode } from './panes/follow_code'
import '../styles/match-ui.css'

if (__DT_RELAY__) {
  document.documentElement.dataset.hosted = '1'
  setHostedSession(true)
  // No board until relay_boot seats this tab: board calls fail here instead of 404ing
  // against the hub origin every few seconds. Before any init() below.
  setBoardTransport(pendingTransport())
}
// Before any init() below: from here on the page takes no input and only reads.
const viewer = !__DT_RELAY__ && viewerAsked(location.search)
const follow = viewer ? followAsked(location.search) : null
if (!__DT_RELAY__ && viewer) enterViewer(!!follow)

// Board hooks. Lookups are made at call time so settings prefs stay live.
wireCrosshairHooks({
  // The crosshair hands back LOCAL held; keep the visit's counted hub darts in front.
  renderSlots: (held, plan) => renderSlots(withCountedPrefix(st.VIEW, held), plan),
  renderHeld: (held) => renderHeld(withCountedPrefix(st.VIEW, held)),
  renderReviewHint: (held) => renderReviewHint(withCountedPrefix(st.VIEW, held)),
  reviewAdd: (c) => reviewAdd(c),
  reviewCorrect: (idx, c) => reviewCorrect(idx, c),
  correctLast: (c, expectMm) => correctLast(c, expectMm),
})
// renderView's pane callbacks (panes import app/render; app never imports panes).
bindRenderHooks({ tournamentView, refreshResumable, gameOwner })
// placeMarker()'s live score preview (🎯 T20 in the visit total).
wireDrawHooks({ setVisitTotal: (s) => setVisitTotal(s) })
wirePanHooks({
  place: (ev) => place(ev),
  onUserBoardTouch: () => cancelOppZoom(),
})

// RUNTIME ERROR CANARY. An undefined identifier passes node --check and dies only in the browser —
// exactly that (a deleted meter variable) silently killed detection for four spike rounds, and
// remote hot-swap iteration has no console. Any uncaught error turns the corner badge red.
let _jsErrs=0;
function _jsErrMark(){ _jsErrs++;
  const g=document.getElementById('settings');            // the gear turns red — the console of
  if(g){ g.style.color='#f87171'; g.style.borderColor='#f87171'; } }   // last resort on a hot-swapped tablet
window.addEventListener('error', _jsErrMark);
window.addEventListener('unhandledrejection', _jsErrMark);

// Board pointer + scroll listeners (lib/board/pan.ts); captures #board-svg into bd.svg.
hydrateIcons();              // <i data-icon> placeholders -> the interface's SVG icons (lib/icons)
initLongPressTip();          // hold a [data-tip] control: quick info, no press
initPress();                 // one listener: every button shows that its press registered (v60)
initBoardInput();

// A viewer starts none of the screens a tap would open, only the result.
if (viewer) initSummary()
else initScreens()

function initScreens(): void {
  // The startup applyPanMode() lives in initSettings() and must fire HERE, at this
  // point in script order (its TDZ history is documented in that module).
  initSettings({ jsErrs: () => _jsErrs });

  initGuide();
  initHelp();
  initStats();
  initUsers();
  initFeedback();
  initReports();
  initLeaderboard();
  initSummary();
  initCalibrate();
  initCameras();
  initOrient();
  // panes/start and panes/play import setup, so setup reaches them through hooks.
  bindSetupHooks({
    renderStartMsg,
    canStartFromHere,
    // Setup opened from a result: that finished game leaves the board first, as with New game.
    openPlay: () => st.MODE ? confirmAbandonIfPlaying(returnToPlayHome) : setView('play'),
  });
  initSetup();
  initGuest();
  initCallouts();
  initPin();                   // Guest PIN pad presenter (no-op on hosted)
  initSharing();
  initJoin();
  initGamePlayers();
  initFollowCode();
  initPaneNav();          // after every pane's init: it presses their own way-out buttons
  initStart();
  initGlow();                  // watches #start / #play-root / #tournaments-root; one #glow node
  initViews({ setViewNav, viewNavChanged });  // Trainer | Play | Tournaments; single ViewNav
  initPlay();                  // registers Play depth/back/onEnter (opts sheet = depth 2)
  initTournaments();           // registers tournaments depth/back/onEnter with views
  initActions();
}

// The ordinary core loop: /poll + /status + resume-resync all go through boardFetch,
// so on the hub build these must not start until relayBoot has swapped the transport
// (app/hosted_boot calls this once the tab is seated).
function startMicBanner(): void {
  // The hosted page cannot open the board's microphone, and /feedback is LAN-only.
  if (isHostedSession()) return
  const banner = document.getElementById('mic-recording')
  if (!banner) return
  const tick = (): void => {
    boardFetch('/feedback/mic').then(r => r.ok ? r.json() : null).then(body => {
      const recording = !!(body && body.recording)
      banner.classList.toggle('hidden', !recording)
    }).catch(() => { banner.classList.add('hidden') })
  }
  tick()
  setInterval(tick, 2000)
}

function startCore(): void {
  startMicBanner();
  startPolling();
  startContactWatchdog();
  startResumeResync((s) => {
    // Same stash-generation gate as poll.ts's rev-gap resync: resume announces the
    // stash once, and marks it seen so the next rev gap cannot replay it.
    if (s.events && s.events.length
        && (s.events_rev === undefined || s.events_rev !== st.EVENTS_REV_SEEN)) {
      if (s.events_rev !== undefined) st.EVENTS_REV_SEEN = s.events_rev;
      announce(s.events);
    }
    renderView(s);
    if(!oppZoomHolding()) zoomReset();
    // The visit as /poll's resync reads it: an online board's counted hub darts lead it.
    renderReviewHint(visitForSlots(s));
  });
  boot();                    // geometry, user chip, mode picker, resume (panes/start)
}

// __DT_RELAY__ is a build-time constant: the LAN build drops the hosted branch and, with
// it, every byte of app/hosted_boot (relay_boot stays a dynamic chunk of the hub build).
if (__DT_RELAY__) startHosted(startCore)
else if (follow) startFollow(follow)
else if (viewer) startViewer()       // the build's constant drops this from the hosted bundle too
else startCore()

// After the board is up. A relay build returns immediately and loads nothing.
void initUiExtensions(__DT_RELAY__, viewer)
