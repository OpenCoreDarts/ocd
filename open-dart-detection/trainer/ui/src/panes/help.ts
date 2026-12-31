/**
 * Per-mode rules pane — the "?" button on every mode tile, and the "rules" button
 * in-game. Pure content plus a two-line show/hide; it reads no app state except
 * st.MODE (which mode's rules the in-game button should open) and whether the page is hosted
 * (the checkout chart link points elsewhere there, lib/chart_link.ts).
 *
 * Moved out of main.ts; showHelp() has since learned the in-game extra (lib/online/visit_help.ts).
*/

import { $ } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { st } from '../lib/state'
import { isHostedSession } from '../lib/online/hosted_player.ts'
import { chartLinks } from '../lib/chart_link.ts'
import { inGameRulesHtml } from '../lib/online/visit_help.ts'

const RULES: Record<string, {title: string, html: string}> = {
  count_up:{title:"Count-Up (High Score)",html:`
    <p><b>Goal:</b> the highest total score.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Format:</b> 8 rounds × 3 darts = 24 darts.</li>
      <li><b>Scoring:</b> every dart adds its value. Single = face value, <b>Double = ×2</b>, <b>Triple = ×3</b>. Bull = 50, outer bull = 25, miss = 0. Best dart: T20 = 60.</li>
      <li><b>No target, no bust</b> — just hit the biggest numbers (go for T20, or BULL).</li>
    </ul>`},
  around_the_clock:{title:"Around the Clock",html:`
    <p><b>Goal:</b> clear <b>1 → 20 → Bull</b> in order, fewest darts.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Advance on hit only</b> — miss and you stay on the same number.</li>
      <li>Setup: <b>Any ring</b> (S/D/T of the number) or <b>Doubles only</b> (must hit the double; finish on the red bull).</li>
      <li><b>Fewer darts is better.</b></li>
      <li><b>Pressure</b> (one player, optional): a full visit with no hit steps you back one number. A Pressure run is kept in your stats, not on the leaderboard.</li>
    </ul>`},
  bobs_27:{title:"Bob's 27 — doubles trainer",html:`
    <p><b>Goal:</b> get as far as you can; a brutal doubles workout. You start at <b>27</b>.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Targets in order:</b> D1 → D2 → … → D20 → <b>Bull</b> (the orange double ring), 3 darts each.</li>
      <li>Each dart on the target double: <b>+2×N</b>. Hit it with <b>none</b> of the 3 darts: <b>−2×N</b>.</li>
      <li><b>Bust = game over</b> if your score drops below 0. Survive to the bull for a top score.</li>
      <li><b>Leaderboard:</b> the furthest double counts first (<b>F</b> = played out), then your score.</li>
      <li><b>Pressure</b> (one player, optional): beat your best played-out Bob's 27 on this board (100 if you have none). Fall short and the result offers a forfeit: 30 darts at your weakest double.</li>
    </ul>`},

  around_the_world:{title:"Around the World",html:`
    <p><b>Goal:</b> highest score walking <b>1 → 20 → Bull</b> — not a speed race.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>3 darts per number</b>, then you <b>always</b> move on (hit or miss).</li>
      <li>On target: <b>single = 1 · double = 2 · triple = 3</b>. Off target = 0. Bull: outer 1, inner 2.</li>
      <li>Not Clock (that stays until you hit) — here you always move on after 3 darts.</li>
      <li><b>Higher total wins.</b> Max without bull: 20×9 = 180 if every dart is a treble.</li>
    </ul>`},
  checkout_routes:{title:"Checkout Routes — doubles finishing",html:`
    <p><b>Goal:</b> drill the finishing doubles on three fixed checkout routes — highest total.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Routes:</b> D20·D10·D5, then D16·D8·D4, then D16·D12·D6.</li>
      <li>Each route is one visit: <b>3 darts, one at each double in order</b> — the highlight walks down the route. 3 rounds (27 darts) by default.</li>
      <li><b>Rounds:</b> pick 1–20 before you start. Only 3-round games with the fixed routes go on the leaderboard.</li>
      <li><b>Scoring:</b> each double you hit adds its value (D20 = 40, D10 = 20, D5 = 10 …). Only the <b>double</b> of the highlighted number counts.</li>
      <li><b>Higher is better</b> — fixed routes, so scores compare directly on the leaderboard.</li>
      <li><b>Your own routes:</b> type them in the setup (<code>D16,D8,D4; D20,D10,D5</code>, 1–3 doubles each). A custom set has a different maximum, so it keeps its own board and never mixes with the fixed-route leaderboard.</li>
    </ul>`},
  bermuda:{title:"Bermuda Triangle — Halve-It",html:`
    <p><b>Goal:</b> 13 rounds, one target each. Hit it — or <b>half your total is gone.</b></p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>The rounds:</b> 12 · 13 · 14 · <b>any double</b> · 15 · 16 · 17 · <b>any triple</b> · 18 · 19 · 20 · <b>bull (25)</b> · <b>inner bull (50)</b>.</li>
      <li><b>Scoring:</b> only darts on that round's target count.</li>
      <li>On a number, S/D/T all score (1×/2×/3× the number).</li>
      <li>On the <b>any-double</b> round only doubles count (D16 = 32); on <b>any-triple</b> only trebles (T17 = 51).</li>
      <li>Bull round: outer <b>and</b> inner both score <b>25</b>.</li>
      <li>Final round: <b>inner bull only = 50</b>.</li>
      <li><b>The halving:</b> miss with <b>all three darts</b> and your running total is <b>cut in half</b>, rounded down (137 → 68). One dart on target is enough to be safe.</li>
      <li>So a big score is a <b>liability</b> until you've banked the next round. Highest total after 13 rounds wins.</li>
    </ul>`},
  cricket:{title:"Cricket",html:`
    <p><b>Goal:</b> close <b>20 · 19 · 18 · 17 · 16 · 15 · Bull</b> — or a <b>Random</b> / <b>Hidden</b> set of six numbers + Bull. Pick scoring and numbers at setup.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Marks:</b> single = 1, double = 2, triple = 3. Outer bull = 1, inner bull = 2. <b>3 marks</b> closes a number. On the score table <b>/</b> is one mark, <b>✕</b> two and <b>⊗</b> a closed number.</li>
      <li><b>Score:</b> after you close a number, further hits score <b>for you</b> while an opponent still has it open. Win by closing everything with score ≥ everyone else.</li>
      <li><b>No score:</b> marks only — first to close all seven wins. Extra hits after closing do nothing.</li>
      <li><b>Cut-throat:</b> after you close a number, further hits dump points <b>onto each opponent</b> still open on that number. <b>Lowest</b> score wins (once you’ve closed everything).</li>
      <li><b>Numbers:</b> <b>Standard (20–15)</b>, <b>Random</b> (six secret sectors + Bull, shown from the start), or <b>Hidden</b> (headers stay <b>?</b> until someone hits that number).</li>
      <li>Works with 2–4 players and 2v2 Teams.</li>
      <li>Random/Hidden stay off the competitive boards.</li>
      <li>3 darts per turn, then pull. Leaderboards for the three scoring variants are separate (tag <code>variant:…</code>).</li>
    </ul>`},
  match501:{title:"501 Head-to-Head",html:`
    <p><b>Goal:</b> beat your mate in a 501 match — first to N legs. Updates your <b>Elo</b>.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li>Two players take turns on the same board (3 darts each), standard 501 with a double finish.</li>
      <li>Win a leg → the other player starts the next. First to the chosen number of legs wins.</li>
      <li>The result updates both players' <b>Elo rating</b> (everyone starts at 1500). See the H2H board on the leaderboard.</li>
    </ul>`},
  checkout:{title:"Checkout 121",html:`
    <p><b>Goal:</b> finishing practice — complete as many checkouts as you can.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li>You're given a checkout (starts at <b>41</b>) and 3 darts to take it out <b>on a double</b>.</li>
      <li>Finish it → the next checkout goes <b>+1</b> (progressively harder). Miss → it holds.</li>
      <li>The <b>big number counts down like 501</b>: what is left of the checkout you're on. The line under it is your score (checkouts made). The shaded slots show the route out.</li>
      <li><b>Pressure</b> (one player, optional): a missed checkout sends you back to 41. A Pressure run is kept in your stats, not on the leaderboard.</li>
    </ul>`},
  finishing50:{title:"Finishing 50 — checkout ladder",html:`
    <p><b>Goal:</b> climb as high as you can. You start on <b>50</b> with 3 darts to take it out on a double.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li>Check it → the next number is <b>+10</b>. Miss (or bust, or pull early) → <b>−1</b>.</li>
      <li>The game ends after <b>25 rounds</b>, when you go <b>above 170</b>, or when the next number is a <b>bogey</b> (159 · 162 · 163 · 165 · 166 · 168 · 169).</li>
      <li><b>Mind the ladder:</b> checking <b>149, 152, 153, 155, 156 or 158</b> lands you on a bogey and ends the game there. That is by design — and a strong score, not a fail. Miss those and you can still climb to 170.</li>
      <li><b>Score = the number you end on</b> — higher is better. The big number counts down like 501; the line under it is your ladder number (your score). The slots show the route out. A perfect game ends on 180 (170 out).</li>
      <li>Fixed rules (50 · 25 rounds · +10 / −1), so every score compares on one board.</li>
    </ul>`},
  jdc:{title:"JDC Challenge",html:`
    <p><b>Goal:</b> highest total over a 3-part skill test — earns a colour tier.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Part 1 — Shanghai 10→15:</b> 3 darts per number, S/D/T = 1/2/3× the number, <b>+100</b> for a true Shanghai (S+D+T of one number).</li>
      <li><b>Part 2 — Doubles round-the-clock:</b> 1 dart at each D1→D20 then Bull. <b>+50</b> per double (Bull +100).</li>
      <li><b>Part 3 — Shanghai 15→20.</b></li>
      <li>Total maps to a tier: White → Yellow → Orange → Green → Blue → <b>Red</b>.</li>
    </ul>`},
  hs3:{title:"High Score 3",html:`
    <p><b>Goal:</b> the biggest single 3-dart visit.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li>9 visits of 3 darts at the scoring zone. Go for T20 (or BULL).</li>
      <li>Your <b>best single visit</b> is your score (max 180). A quick scoring-power test.</li>
    </ul>`},
  treble20:{title:"Treble 20",html:`
    <p><b>Goal:</b> hit as many <b>T20s</b> as you can — a repeatable accuracy benchmark.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li>30 darts, all at the treble 20.</li>
      <li>Score = number of trebles hit. Re-run it weekly to track your accuracy.</li>
    </ul>`},
  treble20_until:{title:"Treble 20 · until N hits",html:`
    <p><b>Goal:</b> throw at <b>T20</b> until you have hit it <b>N times</b> (default 3) — in as few darts as possible.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li>Pick N in the setup (1 · 3 · 5 · 10). The game ends on the N-th treble.</li>
      <li><b>Fewer darts is better.</b> Own leaderboard per N — it never mixes with the 30-dart Treble 20 test.</li>
    </ul>`},
  group_builder:{title:"Group Builder",html:`
    <p><b>Goal:</b> the <b>tightest grouping</b> — pure consistency. Lower is better.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li>5 rounds of 3 darts at the 20. Each round we measure the <b>spread</b> (the distance between your two furthest darts).</li>
      <li>Your score is your <b>best (smallest) spread</b>. Aim for ≤50mm, then ≤30mm.</li>
      <li>Only a camera can measure this — no manual app can.</li>
    </ul>`},
  x01:{title:"501",html:`
    <p><b>Goal:</b> race from 501 to exactly 0 in the fewest darts.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li>Every dart subtracts its value from your remaining score.</li>
      <li><b>Finish on a double</b> (or the bull) to win — land exactly on 0.</li>
      <li><b>Bust</b> (going below 0, leaving 1, or hitting 0 without a double) cancels the whole turn — your score snaps back to where the turn started.</li>
      <li>Your <b>3-dart average</b> is tracked; the leaderboard ranks by fewest darts.</li>
    </ul>`},
  shanghai:{title:"Shanghai",html:`
    <p><b>Goal:</b> highest total over <b>7 rounds</b>.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Round R targets the number R</b> (round 1→1, round 2→2 …). 3 darts per round.</li>
      <li><b>Scoring:</b> single / double / triple of that number = <b>1× / 2× / 3× R</b>. Other numbers score 0.</li>
      <li><b>“Shanghai” = instant win:</b> hit a <b>single, double AND triple</b> of the number in the same round. It ends the game on the spot and you win <b>even if you are behind on points</b>.</li>
      <li><b>Two leaderboards.</b> Play the full 7 rounds and your <b>points</b> rank (a perfect game is 252). Win by Shanghai and it ranks on its own board by <b>darts thrown</b> — the fastest possible is 3.</li>
      <li>Not a doubles drill — for that play <b>Bob's 27</b>.</li>
    </ul>`},
  party501:{title:"Party 501",html:`
    <p><b>Goal:</b> bring your score to exactly <b>0</b> with the fewest darts, on one board with as many players as you like.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Players:</b> 2 or more — no player limit.</li>
      <li><b>Pairs:</b> with 4, 6, 8 or 10 players, <b>2v2 Teams</b> or <b>Pairs</b> on the Play page makes teams of two. A pair shares <b>one score</b>, and its partners take turns: one throws in this round, the other in the next.</li>
      <li><b>Own rules:</b> at setup, each player picks <b>170</b>, <b>301</b>, <b>501</b> or <b>701</b>, <b>Double in</b> and <b>Double out</b>.</li>
      <li><b>Handicap</b> off sets them once for everybody. Pairs all play by the same rules.</li>
      <li><b>The winner starts higher:</b> with <b>Handicap</b> on, a key on the result lets the winner start one step higher next time.</li>
      <li><b>Double in:</b> your score starts to count with your first double or inner bull. <b>Double out:</b> your last dart has to be one.</li>
      <li><b>Turn:</b> each player throws 3 darts, then pull the darts to pass the turn.</li>
      <li><b>Catch-up round</b> (at setup, on by default): when somebody finishes, everyone who has not thrown in that round still gets their turn. The <b>fewest darts</b> win, and the same number shares the win.</li>
      <li>A turn that was skipped, bust or pulled early counts as <b>three darts</b>, so nobody gets ahead by leaving darts out.</li>
      <li>The round ends early when nobody left can finish any more. With the switch off, the first player to finish <b>wins</b> at once.</li>
      <li><b>Play for 2nd and 3rd place</b> (at setup, off by default, from 3 players or pairs): after the win the others play on. They have at most <b>3 rounds</b> for 2nd place and, if somebody takes it, 3 more for 3rd.</li>
      <li>If nobody finishes in those rounds, the open places go by the <b>points left</b>, fewest first. Enough played? <b>Players</b>, then <b>End and see results</b>: the win counts.</li>
      <li><b>Skip player</b> (optional at setup, on by default): before a player has thrown a dart in their turn, <b>Skip player</b> passes the turn straight to the next player.</li>
      <li>The skipped player stays in the game and comes up again on their next turn. <b>Undo skip</b> gives the turn back, until the next dart.</li>
      <li><b>Sit out:</b> tap <b>Players</b> or a player's card, then <b>Sit out</b>. Their turns pass by and count as skipped, until somebody taps <b>Back in</b> there. Whoever still sits out at the end ranks last and isn't in the next game.</li>
      <li><b>Add a player:</b> until somebody has finished, somebody new can come in. Tap <b>Players</b> or a player's card, then <b>Add a player</b>.</li>
      <li><b>Whoever joins</b> starts on the most points anybody still has and throws last in the round. Missed rounds count as skipped, and the game doesn't count for their statistics.</li>
      <li><b>Statistics:</b> your darts count like in a normal 170, 301, 501 or 701 with the same rules, and so does your score if you finish. A score a pair shares is nobody's own record.</li>
    </ul>`},
  party_tournament:{title:"Party Tournament",html:`
    <p><b>Goal:</b> play a whole evening on one board, with as many short matches as you like, and one winner at the end.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Players:</b> 4 to 16. Check them in Play, then tap the tile.</li>
      <li><b>Open pool:</b> everybody meets everybody at most once, in any order. The board suggests who should play next, and you can start any other match.</li>
      <li><b>Tap who is ready:</b> one name shows that player's open matches, two or more show the matches between them.</li>
      <li><b>Come and go:</b> add a player at any time with <b>+ Add player</b>.</li>
      <li><b>Table:</b> the share of matches won decides, then wins, then legs. With only a game or two your share counts for less.</li>
      <li><b>Level players:</b> the matches between them decide, then the better average. With a handicap it's who beat the better players, then the average measured against the own start.</li>
      <li><b>Away or gone:</b> tap a name in the table. With <b>Away for a bit</b> the matches pass that player by until <b>Back in</b>. With <b>Leaves for good</b> only the results stay.</li>
      <li><b>Follow on a phone</b> shows a code. Whoever scans it sees the running match, the next one and the table on their own phone, as long as it is on the same Wi-Fi as the board.</li>
      <li><b>At the end</b> the winner stands on top, with the highest checkout, the biggest visit and, except in doubles, the biggest surprise: a win against somebody who finished at least two places higher.</li>
      <li><b>Start playoffs</b> when you like: a final, the top 4, 6 or 8, or crown the leader at once. With 3, 5 or 7 players everybody can play on.</li>
      <li><b>Still level at the cut?</b> The playoffs page says who. Play it out, or tap who plays on.</li>
      <li><b>Open doubles:</b> two against two, with another partner every match. The pairs take turns, and each pair shares one score. Everybody has their own row in the table, and a win counts for both.</li>
      <li><b>The end of open doubles</b> is one final: 1st and 4th against 2nd and 3rd. The pair that wins it wins together.</li>
      <li><b>Handicap</b> (off by default, not in doubles) gives each player their own start and finish.</li>
      <li>A single leg opens with a bull-off, nearest dart. Change it under <b>Who throws first</b>.</li>
    </ul>
    <p class="mt-3"><b>The other formats:</b></p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Groups and finals</b> (6 to 10 players): two groups, everybody plays everybody in theirs. Then every place is played for, with or without semi-finals, so nobody is out early.</li>
      <li><b>Round robin:</b> everybody plays everybody once, and the table decides.</li>
      <li><b>Single elimination:</b> one lost match and you are out. <b>Double elimination:</b> two lost matches.</li>
      <li>In these, somebody who leaves goes to ⋯ and <b>Retire player</b>: their other matches are given to the opponents.</li>
      <li>With <b>+ New</b> in Tournaments you can set one up before the players are there.</li>
    </ul>`},
  gotcha:{title:"Gotcha",html:`
    <p><b>Goal:</b> count up from <b>0</b> to exactly <b>301</b> or <b>501</b> — and reset anyone whose score you match.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Players:</b> 2–4 free-for-all, 3 darts per turn.</li>
      <li><b>Count up:</b> every dart adds its face value (single / double / triple, 25, 50).</li>
      <li><b>Gotcha!</b> If a dart lands your score on the <b>exact</b> (non-zero) score of another player, that opponent is <b>reset back to 0</b>.</li>
      <li><b>Exact finish:</b> hit the target score on the nose to win. Going over the target <b>busts</b> the visit — your score snaps back to where the turn started.</li>
    </ul>`},
  killer:{title:"Killer",html:`
    <p><b>Goal:</b> knock out every opponent’s lives — <b>last player standing wins</b>.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Players:</b> 3–4 free-for-all. Each player gets a unique number (<b>1–20</b>) — assigned <b>randomly</b>, claimed with a <b>weak-hand throw</b>, or <b>picked by hand</b> in setup — and starts with <b>3 or 5 lives</b>.</li>
      <li><b>Weak-hand claim:</b> throw 1 dart with your non-dominant hand; any open 1–20 slice (S/D/T) becomes yours. Miss, Bull/25, or an already-claimed number re-throws.</li>
      <li><b>Become a Killer:</b> hit the <b>double of your own number</b> first. Until you are a Killer, your darts cannot take lives.</li>
      <li><b>Eliminate rivals:</b> once you are a Killer, every hit on an <b>opponent’s double</b> takes <b>1 life</b> from them. At 0 lives they are eliminated and skipped.</li>
      <li><b>Don’t hit yourself:</b> once armed as a Killer, hitting <b>your own double</b> costs <b>you</b> 1 life.</li>
    </ul>`},
  tictactoe:{title:"Tic-Tac-Toe",html:`
    <p><b>Goal:</b> claim <b>3 squares in a row</b> (row, column, or diagonal) on a 3×3 grid of board numbers.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Players:</b> 2 players head-to-head, or <b>2v2 Teams</b> (alternating turns).</li>
      <li><b>Marks:</b> single = <b>1 mark</b>, double = <b>2</b>, triple = <b>3</b> on any open square’s number.</li>
      <li><b>Claiming:</b> the first side to reach <b>3 marks</b> on an open square owns it (marks are shared per team in 2v2). On the grid <b>/</b> is one mark, <b>✕</b> two and <b>⊗</b> a claimed square.</li>
      <li><b>Setup:</b> play the fixed top-of-board grid (20·1·18 / 4·13·6 / 10·15·2) or a <b>random 9-number grid</b>. If all 9 squares fill with no line, the game is a draw.</li>
    </ul>`},
  golf:{title:"Golf",html:`
    <p><b>Goal:</b> finish <b>9 or 18 holes</b> with the <b>lowest total strokes</b>.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Players:</b> 1–4 free-for-all (not 2v2 Teams). Hole <b>h</b> targets sector <b>h</b>.</li>
      <li><b>Last dart counts:</b> each dart on a hole replaces that hole’s tentative score. Up to 3 darts; an early pull <b>banks</b> what you have and moves on.</li>
      <li><b>Scoring on the target sector:</b> Double = <b>1</b> (hole-in-one) · Triple = <b>2</b> · inner single = <b>3</b> · outer single = <b>4</b> · anything else = <b>5</b>.</li>
      <li>Hit a 1 or 2 early and pull to bank it — gamble another dart and miss, and you take a 5. Par for the course is <b>3 × holes</b>.</li>
      <li>Party game — recorded in local stats, never on competitive boards.</li>
    </ul>`},
  pin_sniper:{title:"Closest to the Pin",html:`
    <p><b>Goal:</b> win the most rounds by throwing <b>closest</b> to a random pin on the board.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Players:</b> 2–4 free-for-all (not 2v2 Teams). Setup: <b>5 or 9 rounds</b>.</li>
      <li>Each round picks a pin (Bull, trebles, doubles, …). Everyone throws <b>1 dart</b>; seats share the board in batches of up to 3, then pull.</li>
      <li><b>+1 point</b> to the closest dart (ties within 0.5 mm both score). Highest points wins; the mean distance is the tiebreak.</li>
      <li>A bounce rethrows. Camera-only distances — the pin marker shows on the board SVG.</li>
      <li>Party game — recorded in local stats, never on competitive boards.</li>
    </ul>`},
  beat_score:{title:"Beat the Score",html:`
    <p><b>Goal:</b> beat the last visit’s total, or lose a life — <b>last player standing wins</b>.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Players:</b> 2–4 free-for-all (not 2v2 Teams). Everyone starts with <b>3 or 5 lives</b>.</li>
      <li><b>The bar:</b> the first visit sets it. Every visit after must score <b>more</b> than the bar — beat it and your total is the new bar.</li>
      <li><b>Equal or under:</b> you lose a life and the bar resets to 0, so the next player sets a fresh one and cannot lose a life on that visit.</li>
      <li><b>Throw all three:</b> passing the bar early does not end your visit — every extra point is a higher bar for the next player. Pull after one or two darts and the visit counts what it scored.</li>
      <li>At 0 lives you are out and skipped. Party game — recorded in local stats, never on competitive boards.</li>
    </ul>`},
  scram:{title:"Scram",html:`
    <p><b>Goal:</b> score more points than the other side across two halves.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>Players:</b> 2 head-to-head, or <b>2v2 Teams</b> (A1 → B1 → A2 → B2). Numbers: <b>15–20 + Bull</b> or <b>1–20</b>.</li>
      <li><b>Half 1:</b> the first side is the <b>Blocker</b> — one hit (any ring) on an open number <b>closes</b> it.</li>
      <li>The other side is the <b>Scorer</b> — a hit on an open number scores its points (the number × single/double/triple; 25 / 50 on the bull).</li>
      <li>A closed number scores nothing.</li>
      <li><b>Half 2:</b> when the Blocker closes the last number, the roles swap and every number opens again.</li>
      <li><b>The end:</b> half 2 ends when every number is closed again — the higher score wins, equal is a draw. Pass the other side’s score as the half-2 Scorer and you win on the spot.</li>
      <li>Party game — recorded in local stats, never on competitive boards.</li>
    </ul>`},
  checkout_style:{title:"Checkout style",html:`
    <p>The shaded dart slots are <b>advice</b> — your finishing path. Scoring does not change.</p>
    <p class="mt-2">Every player has their own style: pick it on the Trainer's player card, or on their Player ID screen under My settings. A 2-player 501 can mix them.</p>
    <ul class="list-disc pl-5 space-y-1 mt-2">
      <li><b>D20</b> — the common chart. Prefer the D20 family (D20 · D10 · D5). Never set up on a double unless that's the only legal out.</li>
      <li><b>D16</b> — cascade. Prefer D16 · D8 · D4 · D2. Same "no double as setup" rule.</li>
      <li><b>Aggressive</b> — two doubles / power path. Will suggest D11·D20 for 62 and D20·D20 for 80.</li>
    </ul>
    <p class="mt-3"><b>Already on a double → throw it.</b></p>
    <p class="mt-3">40 is always D20, 32 always D16.</p>
    <p class="mt-3">A 2-dart out beats a 3-dart cover (100 is T20·D20 in every style) — but with three darts in hand on 73, 76, 77, 79 and 88 (D16 also 80) the board starts on T20 or T19 instead of a small treble, so a dart into the single still leaves you a finish.</p>
    <p class="mt-3">A miss <b>recomputes</b> — that is the fallback tree.</p>
    <p class="mt-3">If this visit can no longer finish (a bogey number taking more than 3 darts, or after a miss), the slots turn <b>yellow</b> and read <b>setup</b> — a leave for the next visit.</p>
    <p class="mt-3 text-sm text-ink-muted">Even 2–40 is that double in every style (40 = D20, 32 = D16). 50 = BULL, 60 = S20·D20, 81 = T19·D12, 100 = T20·D20, 170 = T20·T20·BULL.</p>
    <div class="overflow-x-auto mt-3">
    <table class="w-full text-xs leading-snug">
      <thead><tr><th class="text-left pr-2">Left</th><th class="text-left pr-2">D20</th><th class="text-left pr-2">D16</th><th class="text-left">Aggressive</th></tr></thead>
      <tbody>
        <tr><td>41–49</td><td>S1…S9 · D20</td><td>S9…S17 · D16</td><td>same as D20</td></tr>
        <tr><td>52</td><td>S12·D20</td><td>S20·D16</td><td>S12·D20</td></tr>
        <tr><td>53–59</td><td>S13…S19 · D20</td><td>same as D20 (no treble just to stay on 16)</td><td>same as D20</td></tr>
        <tr><td>61</td><td>T7·D20</td><td>T15·D8</td><td>T7·D20</td></tr>
        <tr><td><b>62</b></td><td><b>T10·D16</b></td><td><b>T10·D16</b></td><td><b>D11·D20</b></td></tr>
        <tr><td>64</td><td>T8·D20</td><td>T16·D8</td><td>T8·D20</td></tr>
        <tr><td>65</td><td>25·D20</td><td>T11·D16</td><td>25·D20</td></tr>
        <tr><td>66</td><td>T14·D12</td><td>T14·D12</td><td>D13·D20</td></tr>
        <tr><td>68</td><td>T12·D16</td><td>T12·D16</td><td>D14·D20</td></tr>
        <tr><td>70</td><td>T20·D5</td><td>T18·D8</td><td>T10·D20</td></tr>
        <tr><td>72</td><td>T16·D12</td><td>T16·D12</td><td>D16·D20</td></tr>
        <tr><td><b>74</b></td><td><b>T14·D16</b></td><td><b>T14·D16</b></td><td><b>D17·D20</b></td></tr>
        <tr><td>76</td><td>T20·D8</td><td>T20·D8</td><td>T20·D8</td></tr>
        <tr><td>78</td><td>T18·D12</td><td>T18·D12</td><td>D19·D20</td></tr>
        <tr><td>79</td><td>T19·D11</td><td>T19·D11</td><td>T19·D11</td></tr>
        <tr><td><b>80</b></td><td><b>T20·D10</b></td><td><b>T20·D10</b></td><td><b>D20·D20</b></td></tr>
        <tr><td>108</td><td>T20·S8·D20</td><td>T20·S16·D16</td><td>T20·S8·D20</td></tr>
        <tr><td><b>119</b></td><td><b>T19·T10·D16</b></td><td><b>T19·T10·D16</b></td><td><b>T19·D11·D20</b></td></tr>
        <tr><td>120</td><td>T20·S20·D20</td><td>T20·S20·D20</td><td>T20·S20·D20</td></tr>
        <tr><td>122</td><td>T18·T12·D16</td><td>T18·T12·D16</td><td>T18·D14·D20</td></tr>
        <tr><td>132</td><td>BULL·T14·D20</td><td>BULL·T14·D20</td><td>BULL·T14·D20</td></tr>
        <tr><td>140</td><td>T20·T20·D10</td><td>T20·T16·D16</td><td>T20·D20·D20</td></tr>
      </tbody>
    </table>
    </div>
    <p class="mt-2 text-xs text-ink-faint">Above 100 the first dart avoids single-miss traps when a safe opening exists (119 starts T19 because S20 leaves 99, unfinishable in two; S19 leaves 100). Bold rows are the ones people argue about.</p>
    <p class="mt-3"><a href="/checkout-chart" class="text-accent-text underline">Every checkout and setup, generated from the board's rules</a> — every score from 170 down to 2, with three, two or one dart left, in all three styles.</p>`},
};
/** `inGame`: the game's own ? button — on the hosted page it adds how the other player's visit
 *  pictures work (the viewer over the board carries no hint line).*/
export function showHelp(mode, inGame = false){
  const r=RULES[mode]; if(!r) return;
  const on = st.VIEW && st.VIEW.online && st.VIEW.online.bound ? st.VIEW.online : null
  const html = inGame ? inGameRulesHtml(r.html, isHostedSession(), (on && on.play_url) || '') : r.html
  $('help-title').textContent=r.title; $('help-body').innerHTML=chartLinks(html, isHostedSession());
  showScreen('help-pane');
}

/** Wire the two close/open controls once, at the same point in script order as before.*/
export function init(): void {
$('help-close').onclick=()=>{ hideScreen('help-pane'); };
$('rules').onclick=()=>{ if(st.MODE) showHelp(st.MODE, true); };
}
