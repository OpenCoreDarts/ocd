// Layout VARIANTS for the design harness — dev-serve only (injected by design/vite.config.ts),
// never part of a build. A variant is CSS under html[data-variant="…"] plus, for the scorer's
// chalkboard, one inserted element. Pick one with the "layout" chooser at the top of the board
// or with ?variant=<name>; `python3 -m design.space_report --variant <name>` measures it.
//
// LANDSCAPE ONLY for now (the stretched layout feels wrong in landscape);
// every rule sits in an orientation:landscape query, so portrait is the
// shipped layout whatever is chosen.
//
// The rows are set to their FLOORS from design/space_report.py instead of stretching: status
// box 108 px (its longest message in full), main buttons 92, small rows 46. What is left over
// goes to ONE element, the chalkboard, instead of being spread through every box.
//
// ⚠ The chalkboard's visit rows are SAMPLE DATA: the game state carries no visit history yet.
// They are generated to add up to the real remaining score, so the board looks true, but they
// are not what was thrown. The real feature needs the visits from the game.
(() => {
  const VARIANTS = {
    'current':       'as shipped (stretched)',
    'chalk-mid':     'chalkboard between status and buttons',
    'chalk-top':     'chalkboard on top',
    'chalk-max':     'chalkboard, dart slots at their minimum',
    'cards-oneline': 'player cards: score and Ø on one line',
    'cards-half':    'player cards half width, chalkboard beside',
    'review':        'after the design review (score on top, one menu row)',
    'review-top':    'design review + chalkboard on top (landscape)',
  };
  const q = new URLSearchParams(location.search).get('variant');
  let name = 'current';
  try { name = q || localStorage.getItem('design_variant') || 'current'; } catch (e) { name = q || 'current'; }
  if (!VARIANTS[name]) name = 'current';
  // RETIRED. These mock-ups were written against the old nested panel (#visit-status,
  // #action-cluster, #action-aux). The shipped panel is now one flat grid of named areas and
  // button rows, so they no longer apply; the picked arrangement (chalkboard on top) is being built
  // for real in trainer/ui. The CSS below is kept as the reference for that work, the pictures
  // are on the layout page. Every choice renders the shipped layout.
  const RETIRED = true;
  if (RETIRED) name = 'current';
  // The top-chalkboard arrangement is the chosen panel layout with the chalkboard moved to the top in landscape
  // (chalkboard on top for landscape)
  const picked = name;
  if (name === 'review-top') { name = 'review'; document.documentElement.dataset.chalk = 'top'; }
  document.documentElement.dataset.variant = name;

  const css = `
  /* COMPAT — the shipped panel became ONE grid (custom.css "THE PANEL GRID") and
     lost the #visit-status / #visit-row wrappers. The mock-ups below were written against the
     old nested flex panel, so for every variant but 'current' mount() rebuilds the wrappers and
     these rules restore the old container behaviour. FIRST in the sheet: every variant rule
     further down has the same specificity and must win. */
  html:not([data-variant="current"]) #controls{display:flex;flex-direction:column;gap:.5rem;padding-top:.5rem}
  html:not([data-variant="current"]) #controls>*{margin-top:0}
  html:not([data-variant="current"]) #match-board,html:not([data-variant="current"]) #online-banner,html:not([data-variant="current"]) #action-cluster,html:not([data-variant="current"]) #drift{grid-area:auto}
  html:not([data-variant="current"]) #controls #darts{grid-area:auto;grid-column:span 3/span 3}
  html:not([data-variant="current"]) #controls #objective,html:not([data-variant="current"]) #controls #status-bar{grid-area:auto;height:100%}
  html:not([data-variant="current"]) #visit-row:has(#objective.hidden) #darts{grid-column:1/-1}
  html:not([data-variant="current"]) #visit-status{flex:5 1 0;min-height:0;grid-auto-rows:minmax(var(--ctrl-h),1fr)}
  html:not([data-variant="current"]) #action-cluster{flex:6 1 0;margin-top:auto}
  #design-chalk{display:none}
  #design-pick{position:fixed;top:4px;left:50%;transform:translateX(-50%);z-index:99998;opacity:.55;
    font:12px system-ui,sans-serif;background:#16213e;color:#eee;border:1px solid #3a4a7a;border-radius:6px;padding:2px 4px}
  @media (orientation:landscape){
    html:not([data-variant="current"]):not([data-variant="review"]) #visit-status{flex:0 0 auto;grid-auto-rows:auto}
    html:not([data-variant="current"]):not([data-variant="review"]) #controls #visit-row{height:var(--v-slot,114px)}
    html:not([data-variant="current"]):not([data-variant="review"]) #controls #status-bar{height:108px}
    html:not([data-variant="current"]):not([data-variant="review"]) #controls #msg:not(.hidden){max-height:none;-webkit-line-clamp:5}
    html:not([data-variant="current"]):not([data-variant="review"]) #action-cluster{flex:0 0 auto;margin-top:0}
    html:not([data-variant="current"]):not([data-variant="review"]) #action-main{flex:0 0 auto;grid-auto-rows:92px}
    html:not([data-variant="current"]):not([data-variant="review"]) #action-aux{flex:0 0 auto;grid-auto-rows:46px}
    html:not([data-variant="current"]):not([data-variant="review"]) #design-chalk{display:flex;flex:1 1 0;min-height:0}
    html[data-variant="chalk-top"] #design-chalk{order:-1}
    html[data-variant="chalk-max"] #controls{--v-slot:88px}
    html[data-variant="cards-oneline"] #controls,html[data-variant="cards-half"] #controls{--v-slot:96px}

    /* score and Ø on one line: the name keeps its own line, the two numbers share the next */
    html[data-variant="cards-oneline"] #match-board .grid>div{display:flex;flex-wrap:wrap;
      align-items:baseline;justify-content:center;column-gap:.4rem;padding:.2rem .4rem}
    html[data-variant="cards-oneline"] #match-board .grid>div>:first-child{flex:0 0 100%}
    html[data-variant="cards-oneline"] #match-board .mp-avg{margin:0}

    /* half width: the players become a list on the left, the chalkboard takes the right */
    html[data-variant="cards-half"] #design-top{display:flex;gap:.5rem;flex:1 1 0;min-height:0}
    html[data-variant="cards-half"] #design-top>#match-board{flex:0 0 50%;min-width:0;align-self:flex-start}
    html[data-variant="cards-half"] #match-board .grid{grid-template-columns:1fr !important;gap:.25rem}
    html[data-variant="cards-half"] #match-board .grid>div{display:flex;align-items:baseline;gap:.4rem;
      padding:.15rem .5rem;text-align:left}
    html[data-variant="cards-half"] #match-board .grid>div>:first-child{flex:1 1 0;min-width:0}
    html[data-variant="cards-half"] #match-board .mp-avg{margin:0}
  }
  /* ── the arrangement chosen for the panel. Score leads; the remaining
     is the biggest thing on the panel; the status verb reads from the oche; rare actions fold
     into ONE neutral row; Clear is demoted; the chalkboard exists only with room for 3 rows. ── */
  @media all{
    html[data-variant="review"] #controls #objective:not(.hidden){order:-2;height:var(--v-hero,150px);flex:none;display:grid;
      grid-template-columns:1fr auto;grid-template-rows:auto 1fr 1fr;column-gap:.75rem;padding:.4rem .9rem;
      text-align:left;align-items:center;container-type:normal}
    html[data-variant="review"] #design-name{grid-column:1/-1;font-size:20px;font-weight:700;opacity:.85;line-height:1.1}
    html[data-variant="review"] #objective #gscore{grid-row:2/4;font-size:var(--v-score,96px) !important;line-height:1;text-align:left}
    html[data-variant="review"] #objective #dart-score{font-size:36px !important;text-align:right;align-self:end}
    html[data-variant="review"] #objective #ginfo{font-size:24px !important;text-align:right;align-self:start;opacity:.85}
    html[data-variant="review"] #match-board{order:-2}
    html[data-variant="review"] #visit-status{flex:0 0 auto;grid-auto-rows:auto;grid-template-columns:1fr}
    html[data-variant="review"] #visit-row{height:var(--v-slot,96px);grid-template-columns:1fr}
    html[data-variant="review"] #visit-row #darts{grid-column:1/-1}
    html[data-variant="review"].no-chalk #visit-status{flex:1 1 0;grid-template-rows:minmax(96px,1fr) 84px}
    html[data-variant="review"].no-chalk #visit-row{height:auto}
    html[data-variant="review"] #controls #status-bar{height:84px;grid-template-columns:11fr 14fr}
    html[data-variant="review"] #controls #msg{grid-column:auto}
    html[data-variant="review"] #controls #ready{font-size:36px;line-height:1}
    html[data-variant="review"] #controls #ready .ready-txt{-webkit-line-clamp:1;white-space:nowrap}
    html[data-variant="review"] #controls #msg:not(.hidden){max-height:none;-webkit-line-clamp:4;font-size:15px;line-height:1.25}
    html[data-variant="review"] #design-chalk{display:flex;flex:1 1 0;min-height:0}
    html[data-variant="review"].no-chalk #design-chalk{display:none}
    /* the button rows stay attached to the
       bottom in portrait, and bottom right on landscape. margin-top:auto pins the cluster even
       when nothing above it grows; in portrait the grid's only flexible row is the top one. */
    html[data-variant="review"] #action-cluster{flex:0 0 auto;margin-top:auto}
    html[data-variant="review"] #action-main{flex:0 0 auto;grid-template-columns:1fr;grid-auto-rows:var(--v-confirm,88px)}
    html[data-variant="review"] #controls #action-main button{font-size:22px !important}
    html[data-variant="review"] #action-aux{flex:0 0 auto;grid-auto-rows:auto;display:flex;flex-direction:column;gap:.5rem}
    html[data-variant="review"] #dart-count-family,html[data-variant="review"] #design-row2{height:var(--v-row,56px);display:grid;gap:.5rem;flex:none}
    html[data-variant="review"] #design-row2{grid-template-columns:1fr 1fr}
    html[data-variant="review"] #action-aux button{font-size:15px}
    html[data-variant="review"] #action-aux button>span{display:inline;margin-left:.35em}
    html[data-variant="review"] #controls #visit,html[data-variant="review"] #controls #detect{font-size:15px !important;white-space:nowrap}
    html[data-variant="review"] #controls #visit{background:transparent;border:2px solid #7a4a44;color:#e6b8b0;font-weight:600}
    html[data-variant="review"] #design-menu{height:var(--v-menu,48px);display:grid;grid-auto-flow:column;grid-auto-columns:1fr;grid-template-rows:100%;gap:.5rem;flex:none}
    html[data-variant="review"] #design-menu>*,html[data-variant="review"] #design-menu #share-fb>*{grid-column:auto !important;grid-row:1}
    html[data-variant="review"] #design-menu #newgame{grid-column:span 2 !important}
    html[data-variant="review"] #design-menu button{background:#2a3350;color:#d5dbea;font-size:16px}
    html[data-variant="review"] #design-menu button>span{display:none}
    html[data-variant="review"] #design-menu #share-fb{display:contents !important}
    /* multi-player: the thrower's card is the wide, loud one */
    html[data-variant="review"] #match-board .grid:has(>div.ring-4:first-child):not(:has(>div:nth-child(3))){grid-template-columns:3fr 2fr !important}
    html[data-variant="review"] #match-board .grid:has(>div.ring-4:last-child):not(:has(>div:nth-child(3))){grid-template-columns:2fr 3fr !important}
    html[data-variant="review"] #match-board .grid>div .text-3xl,html[data-variant="review"] #match-board .grid>div .text-2xl{font-size:44px;line-height:1}
    html[data-variant="review"] #match-board .grid>div.ring-4 .text-3xl,html[data-variant="review"] #match-board .grid>div.ring-4 .text-2xl{font-size:72px}
    html[data-variant="review"] #match-board .grid>div.ring-4 .mp-avg{font-size:22px}
    html[data-variant="review"] #match-board .grid>div{display:flex;flex-direction:column;justify-content:center}
    /* three or more: full-width rows, name left, score right */
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3)){grid-template-columns:1fr !important;gap:.3rem}
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3))>div{flex-direction:row;align-items:center;gap:.6rem;height:44px;padding:0 .8rem;text-align:left}
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3))>div.ring-4{height:72px}
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3))>div>:first-child{flex:1 1 0;min-width:0;font-size:18px}
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3))>div .text-2xl{font-size:32px}
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3))>div.ring-4 .text-2xl{font-size:56px}
    html[data-variant="review"] #design-chalk .ch-head{display:none}
    html[data-variant="review"] #design-chalk{background:#161c19;border-color:#3d453f}
    html[data-variant="review"] #design-chalk .ch-cols{display:grid;gap:0 1.2rem;flex:1 1 0;min-height:0;padding:0 .9rem}
    html[data-variant="review"] #design-chalk .ch-col{display:flex;flex-direction:column;min-height:0;overflow:hidden}
    html[data-variant="review"] #design-chalk .ch-col>b{font-size:12px;letter-spacing:.06em;text-transform:uppercase;opacity:.6;font-weight:600;
      display:flex;justify-content:space-between;padding:.25rem 0 .1rem;border-bottom:1px solid #3d453f;flex:none}
    html[data-variant="review"] #design-chalk .ch-rows{padding:0}
    html[data-variant="review"] #design-chalk .ch-row{font-size:24px;line-height:30px}
  }
  /* The browser on the tablet shows 632 px, not 800: same order, every block one size down. */
  @media (orientation:landscape) and (max-height:700px){
    html[data-variant="review"] #controls{--v-hero:104px;--v-score:72px;--v-slot:76px;--v-confirm:64px;--v-row:48px;--v-menu:40px;gap:.375rem}
    html[data-variant="review"] #controls #status-bar{height:72px}
    html[data-variant="review"] #controls #ready{font-size:30px}
    html[data-variant="review"] #controls #msg:not(.hidden){font-size:13.5px;line-height:1.2}
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3))>div{height:36px}
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3))>div.ring-4{height:56px}
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3))>div.ring-4 .text-2xl{font-size:44px}
    html[data-variant="review"] #match-board .grid>div.ring-4 .text-3xl{font-size:56px}
    html[data-variant="review"] #match-board .grid>div .text-3xl{font-size:36px}
  }
  @media (orientation:landscape){
    html[data-variant="review"][data-chalk="top"] #design-chalk{order:-3}
  }
  /* The chosen arrangement in PORTRAIT: the same blocks and sizes, laid out two across because the panel is
     776 px wide and only ~460 tall. Score beside the darts; the chalkboard takes the right half
     next to status + Confirm; without it Confirm moves up beside the status. */
  @media (orientation:portrait){
    html[data-variant="review"] #controls{display:grid;grid-template-columns:1fr 1fr;gap:.5rem;align-content:stretch;
      grid-template-areas:"cards cards" "hero slots" "note note" "status chalk" "confirm chalk" "fam row2" "menu menu";
      grid-template-rows:auto minmax(var(--p-top,120px),1fr) auto var(--p-status,84px) var(--v-confirm,88px) var(--v-row,56px) var(--v-menu,48px)}
    html[data-variant="review"].no-chalk #controls{grid-template-areas:"cards cards" "hero slots" "note note" "status confirm" "fam row2" "menu menu";
      grid-template-rows:auto minmax(var(--p-top,120px),1fr) auto var(--v-confirm,88px) var(--v-row,56px) var(--v-menu,48px)}
    html[data-variant="review"] #controls:has(#objective.hidden){grid-template-areas:"cards cards" "slots slots" "note note" "status chalk" "confirm chalk" "fam row2" "menu menu"}
    html[data-variant="review"].no-chalk #controls:has(#objective.hidden){grid-template-areas:"cards cards" "slots slots" "note note" "status confirm" "fam row2" "menu menu"}
    html[data-variant="review"] #visit-status,html[data-variant="review"] #action-cluster,html[data-variant="review"] #action-main,html[data-variant="review"] #action-aux{display:contents}
    html[data-variant="review"] #match-board{grid-area:cards} html[data-variant="review"] #online-banner{grid-column:1/-1}
    html[data-variant="review"] #controls #objective:not(.hidden){grid-area:hero;height:auto}
    html[data-variant="review"] #visit-row{grid-area:slots;height:auto}
    html[data-variant="review"] #controls #status-bar{grid-area:status;height:auto}
    html[data-variant="review"] #drift{grid-area:note}
    html[data-variant="review"] #design-chalk{grid-area:chalk}
    html[data-variant="review"] #controls #save,html[data-variant="review"] #controls #results{grid-area:confirm}
    html[data-variant="review"] #dart-count-family{grid-area:fam;height:auto} html[data-variant="review"] #design-row2{grid-area:row2;height:auto} html[data-variant="review"] #design-menu{grid-area:menu;height:auto}
    html[data-variant="review"] #controls:has(#objective.hidden){--p-top:84px}
    html[data-variant="review"] #controls #status-bar{grid-template-columns:9fr 16fr}
    html[data-variant="review"] #controls #ready{font-size:30px}
    html[data-variant="review"] #controls #msg:not(.hidden){font-size:14px;line-height:1.22;-webkit-line-clamp:5}
    html[data-variant="review"] #match-board .grid>div.ring-4 .text-3xl,html[data-variant="review"] #match-board .grid>div.ring-4 .text-2xl{font-size:56px}
    html[data-variant="review"] #match-board .grid>div .text-3xl,html[data-variant="review"] #match-board .grid>div .text-2xl{font-size:38px}
    /* width is plentiful here: three players stay three across */
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3)){grid-template-columns:repeat(3,1fr) !important;gap:.5rem}
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3))>div,html[data-variant="review"] #match-board .grid:has(>div:nth-child(3))>div.ring-4{flex-direction:column;height:auto;gap:0;padding:.3rem .5rem;text-align:center}
    html[data-variant="review"] #match-board .grid:has(>div:nth-child(3))>div>:first-child{flex:none;font-size:15px}
  }
  /* portrait in the browser (800 x 1112): the panel is only ~310 px tall */
  @media (orientation:portrait) and (max-height:1150px){
    html[data-variant="review"] #controls:has(#objective.hidden){--p-top:50px}
    html[data-variant="review"] #controls{--p-top:76px;--v-score:60px;--v-confirm:60px;--v-row:42px;--v-menu:36px;gap:.375rem}
    html[data-variant="review"] #controls #ready{font-size:28px}
    html[data-variant="review"] #controls #msg:not(.hidden){font-size:13px;line-height:1.2}
    html[data-variant="review"] #design-name{font-size:15px} html[data-variant="review"] #objective #dart-score{font-size:26px !important} html[data-variant="review"] #objective #ginfo{font-size:18px !important}
    html[data-variant="review"] #controls #action-main button{font-size:18px !important}
    html[data-variant="review"] #match-board .grid>div .text-3xl,html[data-variant="review"] #match-board .grid>div .text-2xl{font-size:30px}
    html[data-variant="review"] #match-board .grid>div.ring-4 .text-3xl,html[data-variant="review"] #match-board .grid>div.ring-4 .text-2xl{font-size:40px}
    html[data-variant="review"] #match-board .grid>div.ring-4 .mp-avg{font-size:14px}
  }
  #design-chalk{flex-direction:column;border-radius:.75rem;border:2px solid #4a4f45;background:#1d2420;
    color:#eef0e6;overflow:hidden;font-variant-numeric:tabular-nums}
  #design-chalk .ch-head{display:flex;justify-content:space-between;align-items:baseline;gap:.5rem;
    padding:.2rem .6rem;border-bottom:1px solid #4a4f45;font-weight:700;font-size:.85rem;flex:none}
  #design-chalk .ch-head small{font-weight:400;opacity:.6;font-size:.7rem}
  #design-chalk .ch-rows{flex:1 1 0;min-height:0;display:flex;flex-direction:column;justify-content:flex-end;
    overflow:hidden;padding:0 .6rem .15rem}
  #design-chalk .ch-row{display:grid;grid-template-columns:1fr 1fr;font-size:1.15rem;line-height:1.45rem;flex:none}
  #design-chalk .ch-row>:first-child{opacity:.8}
  #design-chalk .ch-row>:last-child{text-align:right;font-weight:700}
  #design-chalk .ch-row.old>:last-child{text-decoration:line-through;text-decoration-thickness:1px;opacity:.55;font-weight:400}
  #design-chalk .ch-note{margin:auto;opacity:.5;font-size:.8rem;text-align:center;padding:.25rem}
  `;
  const style = document.createElement('style'); style.dataset.designVariant = ''; style.textContent = css;
  document.head.appendChild(style);

  const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  // SAMPLE visits that add up to what was really scored (see the warning at the top).
  const sampleVisits = (scored, visits) => {
    const out = []; let left = scored;
    for (let i = 0; i < visits; i++) {
      const rest = visits - i;
      const v = i === visits - 1 ? left : Math.max(0, Math.min(180, Math.round(left / rest + ((i % 2) ? -17 : 23))));
      out.push(Math.min(v, left)); left -= Math.min(v, left);
    }
    return out;
  };
  // The chosen arrangement's chalkboard: columns "scored | left", one column per player in a 2-player game,
  // none for three or more, and none at all without room for three rows (130 px).
  const paintReview = (el, status) => {
    const s = status && status.state; if (!s) return;
    const root = document.documentElement, nameEl = document.getElementById('design-name');
    if (nameEl) nameEl.textContent = status.player || '';
    let cols = [];
    if (s.per_player) cols = s.per_player.map((p, i) => ({who: s.players[i], start: p.start, left: p.score, darts: p.darts || 0}));
    else if (Array.isArray(s.remaining)) cols = s.remaining.map((r, i) => ({who: s.players[i], start: s.start || 501, left: r, darts: (s.darts || [])[i] || 0}));
    else if (s.game === 'x01') cols = [{who: status.player, start: s.start, left: s.score, darts: s.darts || s.darts_thrown || 0}];
    cols = cols.filter(c => c.start != null && c.left != null);
    const want = cols.length >= 1 && cols.length <= 2;
    const html = !want ? '' : '<div class="ch-cols" style="grid-template-columns:repeat(' + cols.length + ',1fr)">' + cols.map(c => {
      const vs = sampleVisits(c.start - c.left, Math.floor(c.darts / 3)); let left = c.start;
      const rows = ['<div class="ch-row old"><span></span><span>' + c.start + '</span></div>'];
      vs.forEach((v, i) => { left -= v; rows.push('<div class="ch-row' + (i < vs.length - 1 ? ' old' : '') + '"><span>' + v + '</span><span>' + left + '</span></div>'); });
      return '<div class="ch-col"><b><span>' + (cols.length > 1 ? esc(c.who) : 'scored') + '</span><span>left</span></b><div class="ch-rows">' + rows.join('') + '</div></div>';
    }).join('') + '</div>';
    if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
    // room check with the board shown: hide it (and hand the height to the dart slots) below 130 px
    root.classList.remove('no-chalk');
    const tight = matchMedia('(orientation:portrait) and (max-height:1150px)').matches;   // no rows to span there
    const panel = document.getElementById('controls');           // …and never at the price of an overflowing panel
    if (!want || tight || el.getBoundingClientRect().height < 130 || panel.scrollHeight > panel.clientHeight + 1) root.classList.add('no-chalk');
  };
  const mountReview = (controls, vs, chalk) => {
    const obj = document.getElementById('objective');
    controls.insertBefore(obj, vs);                       // the score leads the panel
    const nm = document.createElement('div'); nm.id = 'design-name'; obj.insertBefore(nm, obj.firstChild);
    vs.insertAdjacentElement('afterend', chalk);
    // the notice line (no model yet / recalibrate / uploads waiting) ships BELOW the buttons;
    // the buttons own the bottom edge, so it moves above them
    const drift = document.getElementById('drift'), cluster = document.getElementById('action-cluster');
    if (drift && cluster) controls.insertBefore(drift, cluster);
    const aux = document.getElementById('action-aux'), q = id => document.getElementById(id);
    const row2 = document.createElement('div'); row2.id = 'design-row2';
    row2.appendChild(q('visit')); row2.appendChild(q('detect'));     // Clear, demoted, beside Detect
    const menu = document.createElement('div'); menu.id = 'design-menu';
    for (const id of ['lb', 'calib', 'share-fb', 'rules', 'settings', 'repeatgame', 'newgame']) menu.appendChild(q(id));
    const fam = q('dart-count-family');
    for (const c of [...aux.children]) if (c !== fam) c.remove();
    aux.appendChild(row2); aux.appendChild(menu);
  };

  const paint = (el, status) => {
    const s = status && status.state;
    if (!s) return;
    let who = status.player || '', start = null, remaining = null, darts = 0;
    if (s.per_player) { const i = s.current || 0, p = s.per_player[i] || {};
      who = (s.players || [])[i] || who; start = p.start; remaining = p.score; darts = p.darts || 0; }
    else if (Array.isArray(s.remaining)) { const i = s.display_current != null ? s.display_current : (s.current || 0);
      who = (s.players || [])[i] || who; start = s.start || 501; remaining = s.remaining[i]; darts = (s.darts || [])[i] || 0; }
    else if (s.game === 'x01') { start = s.start; remaining = s.score; darts = s.darts || s.darts_thrown || 0; }
    let body;
    if (start == null || remaining == null) {
      body = '<div class="ch-note">free space · ' + Math.round(el.getBoundingClientRect().height) + ' px<br>(a chalkboard is an x01 thing)</div>';
    } else {
      const visits = Math.floor(darts / 3), vs = sampleVisits(start - remaining, visits);
      let left = start; const rows = ['<div class="ch-row old"><span></span><span>' + start + '</span></div>'];
      vs.forEach((v, i) => { left -= v;
        rows.push('<div class="ch-row' + (i < vs.length - 1 ? ' old' : '') + '"><span>' + v + '</span><span>' + left + '</span></div>'); });
      body = '<div class="ch-rows">' + rows.join('') + '</div>';
    }
    const html = '<div class="ch-head"><span>' + esc(who) + '</span><small>scored · left — sample rows</small></div>' + body;
    if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
  };

  const mount = () => {
    const controls = document.getElementById('controls'), dartsEl = document.getElementById('darts');
    if (!controls || !dartsEl || document.getElementById('design-pick')) return;
    const pick = document.createElement('select'); pick.id = 'design-pick'; pick.title = 'design harness: layout variant';
    for (const [k, label] of Object.entries(VARIANTS)) { const o = document.createElement('option');
      o.value = k; o.textContent = 'layout: ' + label + (RETIRED && k !== 'current' ? ' (retired mock-up)' : ''); o.disabled = RETIRED && k !== 'current'; o.selected = k === picked; pick.appendChild(o); }
    pick.onchange = () => { try { localStorage.setItem('design_variant', pick.value); } catch (e) { /* storage blocked */ }
      const u = new URL(location.href); u.searchParams.set('variant', pick.value); location.href = u.toString(); };
    document.body.appendChild(pick);
    if (name === 'current') return;
    // rebuild the two wrappers the mock-ups were written against (see COMPAT in the css)
    const vs = document.createElement('div'); vs.id = 'visit-status'; vs.className = 'grid grid-cols-1 portrait:grid-cols-2 gap-2';
    const vr = document.createElement('div'); vr.id = 'visit-row'; vr.className = 'grid grid-cols-4 gap-2';
    controls.insertBefore(vs, dartsEl);
    vr.appendChild(dartsEl); vr.appendChild(document.getElementById('objective'));
    vs.appendChild(vr); vs.appendChild(document.getElementById('status-bar'));
    const chalk = document.createElement('div'); chalk.id = 'design-chalk';
    if (name === 'review') mountReview(controls, vs, chalk);
    else if (name === 'cards-half') {
      const top = document.createElement('div'); top.id = 'design-top';
      const mb = document.getElementById('match-board');
      controls.insertBefore(top, mb); top.appendChild(mb); top.appendChild(chalk);
    } else vs.insertAdjacentElement('afterend', chalk);
    const tick = async () => { try { (name === 'review' ? paintReview : paint)(chalk, await (await fetch('/status')).json()); } catch (e) { /* backend mid-reload */ } };
    tick(); setInterval(tick, 1000);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount); else mount();
})();
