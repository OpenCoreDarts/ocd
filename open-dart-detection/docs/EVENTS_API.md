# Open Board API — events

The events half of the Open Board API (HTTP + plugins: [`BOARD_API.md`](BOARD_API.md); finding,
linking and controlling a board: [`CONTROL_API.md`](CONTROL_API.md)).
The trainer broadcasts play events over Server-Sent Events at **`GET /events`**
(default port 8788). Read-only, no auth (LAN). `GET /events` allows 8 subscribers
in total. One address other than loopback may hold at most 3 of those streams.
Addresses other than loopback together may hold at most 6, so two slots stay for
the board itself. A further non-loopback connect gets 503. Loopback sidecars on
the board itself share only the global cap.
This is the extension seam: darts-wled-style sidecars (`ocd-wled` is the packaged
LED bridge) and voice callers consume THIS — never `/poll` (**DESTRUCTIVE**) and
never trainer internals.

Debug view: `GET /events/recent` returns `{"epoch", "events": [...]}` (the ring
buffer, newest last). Watch live: `curl -N http://<rig>:8788/events`.

Code is truth: `trainer/events.py` (bus + outcome), `trainer/routes/events.py`
(SSE wire), `trainer/pipeline/events.py` (`publish`, the one choke point every pipeline
event goes through).

## Envelope

Every real SSE message:

```
id: <epoch>-<n>
data: <json>

```

where `data` is:

```json
{"id": n, "v": 1, "type": "...", "ts": <epoch_seconds>, "data": {...}}
```

| field | meaning |
|---|---|
| `id` | process-local monotonic integer (starts at 1) |
| `v` | contract version — always `1` for this document |
| `type` | event name (see below) |
| `ts` | `time.time()` when published (float seconds) |
| `data` | type-specific payload |

SSE `id:` is `"%s-%d" % (bus.epoch, ev["id"])`. `epoch` is a hex process
fingerprint (`"<ms>&0xFFFFFFFF><pid>"`); it is also returned by
`/events/recent`.

Heartbeat comment `: hb` every 15 s — treat >60 s of silence as a dead
connection.

## Reconnect (Last-Event-ID)

Send the last SSE `id:` value as the `Last-Event-ID` request header.

| You send | Server does |
|---|---|
| nothing (first connect) | live-tail only — no history |
| id still in the ring (`<this epoch>-<n>`) | replays everything after it, then live |
| anything else (restart / stale / garbage) | one synthetic `bus_reset` (`data.reason`: `"restart"` \| `"stale_id"`, no `id:` line), then live |

- Foreign epoch or missing `-` separator → `"restart"`.
- Unparseable `n`, or `n` outside the ring window → `"stale_id"`.

On `bus_reset`: drop assumptions, resync from live. Ids are process-local —
never compare them across trainer restarts. `bus_reset` uses payload
`{"id": 0, "v": 1, "type": "bus_reset", "ts": ..., "data": {"reason": ...}}`
and deliberately has **no** SSE `id:` line so the client's stored
Last-Event-ID is not advanced until a real event arrives.

Ring capacity is 256; events older than that cannot be replayed.

## Event types

Identity fields on every play event published via the pipeline `_pub` helper:
`run_id`, `mode`, `player` (the active **thrower**, pre-apply — not whose turn
it is after the dart). `game_start` / `game_abandon` set identity explicitly.
`throw` overrides `player` and `run_id` with the pre-apply thrower (match modes
use a per-player `run_id` suffix `-pN`).
Since 0.9.9 the identity fields also include `player_color` — the thrower's resolved
`#rrggbb` (their roster pick, else a deterministic slot default from a fixed 6-color
palette shared with the player presets). Never null on play events. Additive —
the contract stays `v1`.

| type | when | `data` highlights |
|---|---|---|
| `game_start` | new game | `run_id`, `mode`, `player`, `players[]`, `player_colors[]`, `config` |
| `dart_landed` | instantly at detection — **ephemeral**, see below | `score`, `sector`, `ring` (preview), `outcome` (preview), `confidence`, `held_idx`, `throw_in_visit`, pre-apply facts when the game has them; batch holds also `target`, `target_ring` and the landing verdict |
| `throw` | dart committed (final truth) | `score`, `sector`, `ring`, `x_mm`, `y_mm`, `target`, `target_ring`, `outcome`, `bounce`, `throw_in_visit`, `source`, the same pre-apply facts |
| `bust` `game_over` `leg_complete` `round_complete` `target_change` `halved` `decider` `gotcha` `life_lost` `bar_set` `half_complete` `phase_change` `step_back` | forwarded game events, **after** the `throw` that caused them | the game's own payload (+ identity defaults) — see the table below |
| `place_decided` | somebody has won or taken a place while the others play on (Party 501 with "Play for 2nd and 3rd place") | `place` (1-based), `players[]` (more than one when they share it) |
| `turn` | the oche changes hands — **before** the next dart (added 0.9.19) | identity: `player`, `player_color`; online only `remote` (bool, 0.9.153): the coming throw is on the OTHER board — this board waits |
| `takeout` | board cleared | `reason` |
| `visit_edited` | a batch-review edit stood (correct, remove, bounce, add, missed, clear) | `action`, `idx`, `held[]` (the whole card), visit verdict — see below |
| `game_abandon` | game voided | `reason` (+ identity) |
| `bus_reset` | synthetic, per-connection | `reason` |

`score_update` is **never** on the bus — it is folded into `throw.outcome`.

### Advisory events (realtime cues — added 0.9.4)

| type | when | `data` |
|---|---|---|
| `motion_start` | the motion FSM enters its moving phase (dart leaving the hand / any board activity) | `peak` |
| `impact` | the FSM emits a settled event — the dart has physically landed, **before** the decision path runs | `peak`, `settled_s` (how long the settle took) |
| `visit_full` | the visit's last dart is on the card — waiting for the pull | `n` (+ identity defaults) |
| `board_wake` | the board is about to photograph itself (added in 26.12.13): just before a new game's first picture, when a game goes on, when an online match takes the board, and for a calibration. At most one every 30 s | `for`: why, e.g. `"game_new"`, `"game_resume"`, `"online_seat"`, `"calibrating"`. No identity fields |
| `call` | the trainer chose one phrase to speak; tablet and Pi play this and do not choose their own | `cid` (increasing int), `clips` (pack stems, in order; a player's name from a Soundpack v2 voice is `players/<stem>` — its clip lives in the voice's `players/` folder, `GET /caller/clips/players/<stem>`; a player's own recording is `callouts/<clip>`, `GET /caller/callouts/<clip>`), `sinks` (`tablet` / `pi`), `volume` (0..1), `reason`, `player`, `visit`, `replaces` (an earlier `cid`, or null), `run_id` |

`board_wake` is for lights that go dark between games: turn them back on when it arrives. The
board compares its next picture with the empty board of the last game, and it looks again about
a second later when the first look was still dark. A light may only go dark by itself if
`GET /status` says `"board_wake": true` and no game is open; an older board does not announce
its pictures.

`visit_full` is **not** always the third dart: a bull-off round is two darts and one
pull (a bull-off round), so `n` is the visit's own cap. Consumers must read `n`
rather than assume 3.

`call` is decided on the trainer from the held-darts preview, not on the sensing
thread, so it carries the fields above (and no separate identity block). It never
scores. A correction emits a new `call` whose `replaces` is the `cid` of the phrase
it supersedes. Nothing is emitted when the caller is Off, the voice pack is not
installed, or — unless "call online matches" is on — a match is live; an online
call's `sinks` is `["pi"]` only.

### `turn` — whose throw is next (added 0.9.19)

Every other event describes a dart that has already landed, so a consumer could only
ever infer the thrower one dart late. Worse, under batch review the trainer's live game
does not advance until the visit is committed, so `dart_landed` for darts 2 and 3
carried dart 1's thrower — and the LED strip held one player's colour for a whole
visit. In a bull-off, where the oche changes hands on **every** dart, that meant the
colour was essentially always wrong.

`turn` fires on a CHANGE of thrower only — at a hold (derived from the batch preview
chain, the only thing that knows), at a commit, and at a pull. It carries the standard
identity fields and nothing else; `game_start` already announces the opening thrower,
so no `turn` follows it. It is a **phase** signal, not a moment: a replayed (stale)
`turn` must still be applied, or a reconnecting consumer converges to the wrong player.

`motion_start` and `impact` publish from the **sensing thread**, milliseconds
after the FSM knows — that is the point: LED/ambient consumers react in realtime
instead of after scoring. The price of that immediacy:

- They are **ADVISORY — cosmetic only.** No consumer may score, count, or
  persist off them. Motion fires for takeout pulls, hands near the board, and
  episodes that never become darts; `impact` can precede a takeout verdict just
  as well as a throw.
- They carry **no identity fields** and no ordering guarantee relative to play
  events (different thread). Correlate nothing.
- A cue with no follow-up within a few seconds means the episode was not a
  scored dart — consumers should fall back to their steady state on a timer.

### Field notes (wire)

**`dart_landed`**

| field | type | notes |
|---|---|---|
| `score` | string | e.g. `"S20"`, `"MISS"` |
| `sector` | int \| null | `null` on miss/bounce |
| `ring` | string | e.g. `"single"`, `"double"`, `"triple"`, `"bull"`, `"25"`, `"miss"` |
| `confidence` | float | detector confidence; manual paths often `1.0` |
| `held_idx` | int \| null | index into the batch-review hold list; **`null` on direct-commit** paths (non-batch `/detect`, live `/throw`) |
| `throw_in_visit` | int | 1..3 (hold path uses `len(held)` as preview of the visit slot) |
| `outcome` | string | preview — see below. **Batch holds (0.9.7):** CAN be `bust` — the preview chain knows the dart killed the visit, so the light turns red at the dart, not at the pull. Direct commits still never preview `bust` |
| `hit` | bool \| null | the game's own per-dart verdict: true when the dart hit the target. **Batch holds:** from the preview chain, judged against the target this dart actually faced. **Direct commits:** from the same `score_update.hit` after the dart is applied. `null` for games that send no hit. Checkout and Finishing 50 send no `hit` |
| `on_track` | bool | checkout family only (Checkout, Finishing 50). True when the dart finished, is the route's next dart, or still leaves a finish with the darts left; false on a bust, a miss, or a dart that leaves no finish. LED uses it so a setup dart is not judged as a missed segment. It never changes `outcome`, `hit`, or stats |
| `target` | int \| `"Bull"` \| null | **direct commits (0.9.6), batch holds too since the landing verdict:** the pre-apply target; a batch hold reads it from the preview copy, so dart 2 faces the target dart 1 left. Lets a consumer tell "scored, no target exists" (good) from "scored, missed my target" (bad) |
| `target_ring` | string \| null | **batch holds:** the ring the target asks for (as on `throw`) |
| `closes_visit` | bool | **batch holds:** this dart ends the visit (a checkout, a leg or game won). Darts held after it are refused; the next thing at the board is the pull |
| `visit_band` | `"180"` \| `"140"` \| `"100"` \| null | on the dart that closes the visit. Absent while the visit is still open. Rule below |
| `preview_success` | bool | **batch holds:** this dart is a success moment — a checkout made, a leg or game won (the same verdict the UI's success moment uses). Never on a bust |
| `preview_over` | bool | **batch holds:** the game is over once this dart counts |
| pre-apply facts | | see below. Stamped from the preview copy, so dart 2 faces the score after dart 1 |
| `run_id` `mode` `player` | | identity defaults |

**`throw`**

| field | type | notes |
|---|---|---|
| `score` `sector` `ring` | | committed label (bounce → `"MISS"` / `null` / `"miss"`) |
| `on_track` | bool | same checkout-family verdict as on `dart_landed`, when the game sent it. Never changes `outcome` |
| `x_mm` `y_mm` | float \| null | board-frame contact; `null` when no position (bounce / no_position) |
| `target` | int \| `"Bull"` \| null | pre-apply target the thrower faced; X01-style modes → `null` |
| `target_ring` | string \| null | e.g. `"double"`, `"triple"` / `"treble"`, `"segment"` |
| `outcome` | string | final — see below |
| `bounce` | bool | true when recorded as bounce-out |
| `throw_in_visit` | int | 1..3 (can exceed 3 on overflow commits) |
| `source` | string | e.g. `"model"`, `"manual"`, `"auto-bounce"`, `"manual-add"` |
| `visit_band` | `"180"` \| `"140"` \| `"100"` \| null | the same value as this dart's `dart_landed`, when the dart closes the visit. Rule below |
| pre-apply facts | | the same fields as `dart_landed`, read again at commit, still before the dart counts |
| `run_id` `mode` `player` | | thrower identity (pre-apply) |

**Pre-apply facts** (on `dart_landed` and `throw`). Additive — the contract stays
`v1`. Copied from the game's own pre-apply context, and only the keys that
context actually has. A mode with nothing to say (count-up) omits them.
Consumers ignore unknown keys. Routes, intent and opponent pressure are not
on this stream.

| field | type | notes |
|---|---|---|
| `remaining_before` | number \| null | the score this dart faced, before it was applied. X01: points still left |
| `at_double` | bool | true when that score is finishable with one double right now (50, or an even number from 2 to 40). False once the visit is already dead |
| `double_target` | string \| null | `"D16"`, `"BULL"`, or null when `at_double` is false |
| `visit_busted` | bool | the visit was already dead before this dart |
| `darts_left` | int | darts still to throw in the visit, counting this one |

Batch review stamps `dart_landed` from the preview copy, so a dart held second
faces the score the first dart left, even though the live game has not
committed yet. `throw` is stamped again at commit, still before apply. A
correction between the two can make them differ; `throw` is the committed one.

The landing verdict (`closes_visit`, `preview_success`, `preview_over`) is a preview
the same way: it lets a listener react the moment a checkout lands instead of at the pull,
and a correction can still undo it (see `visit_edited`). The `throw`, `leg_complete` and
`game_over` the pull publishes are final. Direct commits do not carry it: their `throw` and
game events follow the landing within the same moment.
A preview that does not finish omits the facts. It does not repeat an earlier
dart's. The same keys are not part of `GET /status`.

**`visit_band`** (additive — the contract stays `v1`). One value for the visit, computed
once in `trainer/visit_band.py` and copied onto every event that closes it. Type
`"180"` | `"140"` | `"100"` | null.

Present on the closing dart's `dart_landed` (batch hold and direct commit) and on its
`throw`. Also on `bust`, and on the checkout's own event: `leg_complete`, `game_over`
when that payload has `won` or `finish`, and `round_complete` when `made` is true.
Present on every `visit_edited`, recomputed from the card as it stands, including a
clear. Absent on an earlier dart of a visit that is still open: a missing field means
an older board that does not say, and null means this board says there is no band.

Only a complete three-dart visit gets a band. Exactly 180 is `"180"`, 140–179 is
`"140"`, 100–139 is `"100"`, and anything else is null. A bust is null. A checkout is
null — the checkout is its own moment and takes precedence, including when the darts
add to 180. A count-up game ending is not a checkout: its last visit can still be a 180.

The total is the face value of the darts (T20 is 60). That is meaningful in x01
(including `x01_*`, `match501` and `party501`), count-up, high score 3, Gotcha, Beat the Score,
checkout and finishing 50. It is not meaningful where the visit is marks, hits on a
target, or lives, and those modes send null so a listener does not turn three T20s
into a 180: cricket, scram, tic-tac-toe, around the clock, around the world, shanghai,
bermuda, killer, golf, Bob's 27, bull-off, and the drills (JDC, treble 20, treble 20
until, group builder, pin sniper, checkout routes). An unknown mode is null too.

Counting surfaces keep "N or more": 140+ includes a 180, and 100+ includes both. This
field is the moment, not the count. A banner says TON+; stats say 100+.

**Forwarded game events.** Each mode emits only its own; a listener ignores the ones it does not
know. In batch review they arrive at the pull, with the commit's `throw`s. The payload is the
game's own, then the identity defaults; a payload's own `player` wins.

| type | modes | payload |
|---|---|---|
| `bust` | x01 family, checkout, Gotcha | `score` (as restored); some modes add `player`, `from`, `dart`, `darts`, `made`, `checkout` |
| `round_complete` `leg_complete` | most modes | the game's own (scores, winner, made) |
| `game_over` | every mode | the game's own, plus `winner` when several players played one, and `winners[]` when players share the win |
| `target_change` | target games | `target` |
| `halved` | Bermuda | `from`, `to`, `target` |
| `decider` | legged matches | `legs[]` — the next leg decides the match |
| `gotcha` | Gotcha | `by`, `victim`, `score` (the victim's score, reset) |
| `life_lost` | Beat the Score | `player`, `total`, `bar`, `lives`, `eliminated` |
| `bar_set` | Beat the Score | `player`, `bar`; `beat: true` when it beat the old bar |
| `half_complete` | Scram | `half`, `scores[]`, `blocker` |
| `phase_change` | JDC challenge | `phase` (1-based) |
| `step_back` | Around the Clock (step-back rule) | `target`, `step_backs` |

A finished game publishes `game_over` once, always before the `takeout`. In a catch-up round it can
end without a finishing dart: the last player misses, pulls early or is skipped. The event is the
same then and names the winner, who is not the `player` that threw last. Older trainers published
nothing in that case.

In Party 501 the setup can let the others play on for 2nd and 3rd place. Then `place_decided` tells
the win and each place that somebody finishes for, right after the `throw`, the pull or the skip that
decided it. `game_over` still comes once, at the end of the game, and names the winner again. Places
nobody finished for go by the points left; they get no `place_decided`.

Older trainers kept the last six internal.

**`visit_edited`** (batch review): one event per review edit that stood — a refused edit
(409) publishes nothing. It carries the whole card as it now stands, so a listener replaces
its current visit instead of patching it (an insert shifts the darts after it; a phantom
removed takes one out). Edits do not publish `dart_landed`; the `throw` for each dart still
comes at the pull.

| field | type | notes |
|---|---|---|
| `action` | string | `correct`, `remove`, `bounce`, `add`, `missed` or `clear` |
| `idx` | int \| null | the slot the edit touched (for `remove`, where the dart was); null for `clear` |
| `held` | array | one row per held dart, in throw order: `score`, `sector`, `ring`, `bounce`, `hit`, `outcome` (as on `dart_landed`), `x_mm`/`y_mm` (null without a position), then the pre-apply facts, `target`/`target_ring`, the landing verdict of that dart, and `on_track` when the game sent it |
| `preview_busted` `preview_visit_closed` `preview_success` `preview_over` | bool | the visit as the card now stands |
| `visit_band` | `"180"` \| `"140"` \| `"100"` \| null | the card recomputed. Always present, including null for a short visit, a bust, a checkout or a clear |

**`takeout`**: `reason` (string) + identity defaults. Both pull doors publish it, after the next
visit has begun: the automatic pull with the detector's reason, and the "Darts pulled"
button (`POST /visit/new`, also Resume after a pause that asked for the pull) with
`reason: "manual"`. Older trainers published nothing for the button pull.

**`game_abandon`**: `reason`, `run_id`, `mode`, `player` (published **before** identity is cleared).

**Forwarded lifecycle events**: payload is whatever the game mode put on the
`GameEvent` (e.g. `game_over.winner`, `target_change.target`,
`halved.from`/`halved.to`). Identity fields are filled by `_pub` defaults.
Vocabulary of **types** is fixed to
`bust | game_over | leg_complete | round_complete | target_change | halved`;
payload keys inside each type can grow with game modes — ignore unknown keys.

## `outcome` (on `dart_landed` + `throw`)

`bounce | miss | bust | hit_target | scored`. Derived centrally
(`trainer.events.derive_outcome`) so no game mode carries LED logic:

1. `bounce` if the throw is a bounce-out.
2. `miss` if `ring == "miss"`.
3. Else if game events are available (post-`apply_throw` only — i.e. on
   **`throw`**): `bust` if any event is `bust`; else the game's own
   `score_update.hit` bit wins → `hit_target` or `scored`.
4. Else geometric fallback against pre-apply `target` / `target_ring`
   (inner bull only when target is Bull+double; etc.).
5. No target (X01-style / count-up) → always `scored`, never `hit_target`.

`dart_landed`'s outcome is a **preview**. Batch holds are judged by the preview
chain (the game's own verdict — including `bust`, 0.9.7); direct commits use the
pre-apply fallback (`game_events=None`): no bust branch
(the game has not applied the throw yet), geometric fallback only.

## Rules for consumers

1. **One `throw` per dart; lifecycle events are extra.** A bust dart produces
   `dart_landed` → `throw{outcome: bust}` → `bust`. Key per-dart reactions off
   `throw` alone; celebrations off lifecycle events alone — never both.
2. **`dart_landed` is ephemeral.** Batch review can correct or discard it.
   LEDs: flash on `dart_landed`, settle/correct on `throw`. Voice/stats: only
   `throw` + lifecycle. When both fire it is always `dart_landed` first;
   correlate via `(run_id, throw_in_visit)`.
3. **Late additions emit no `dart_landed`** (`/review/add`, manual bounce entry
   via `/review/bounce` — darts entered after the fact); they still emit
   `throw` at commit. A live manual `/throw` tap **does** emit `dart_landed` —
   on a manual rig the human is the detector. Auto-bounce (live detection path)
   **does** emit `dart_landed` with `outcome: "bounce"`.
4. Ignore unknown event types — the vocabulary grows within v1 (as
   `motion_start` / `impact` / `visit_full` did in 0.9.4).
5. Never drive scoring state from `/poll` while also listening here; `/poll` is
   the tablet control plane and can consume work. This stream is read-only.

## Listening from the tablet page (add-ons)

A board plugin can add a same-origin script to the tablet page: it appends
`{id, label, script, default_enabled}` to `ctx.ui_extensions`, `GET /plugins/ui` lists it, and
the page loads it when the add-on is on (Settings → Add-ons; `?ext=<id>=0|1` overrides).
Only a path under `/plugins/` is accepted. Hosted pages load no add-on. A viewer (`?viewer=1`)
loads only the add-ons its link switches on, e.g. `?viewer=1&ext=mascot=1`.

Such a script should not open its own `/events` stream: the page already holds one, and the
board allows 8 subscribers. The page hands every envelope it receives to add-ons:

```js
const off = window.__OCD_EXT__ && window.__OCD_EXT__.onEvent
  ? window.__OCD_EXT__.onEvent((env) => { /* env = {type, ts, id, data}, as on the stream */ })
  : null;   // older trainer, or a page of your own: open EventSource('/events') instead
```

The same envelopes are dispatched as a window event, `ocd:event`, with the envelope in
`detail`. Nothing is dispatched on a board with no add-on installed. A listener that throws
does not reach the page.

The worked example is [ocd-sfx](../ocd-sfx/README.md): it registers under
`ocd_core.plugins`, serves its files at `/plugins/sfx/`, appends one
`ctx.ui_extensions` entry, and listens with `__OCD_EXT__.onEvent`. It does not
open its own `/events` stream.

## Quick reference

```bash
# live tail
curl -N http://<rig>:8788/events

# ring snapshot (tests / debug)
curl -s http://<rig>:8788/events/recent | jq .

# resume after disconnect (use last SSE id: value)
curl -N -H 'Last-Event-ID: <epoch>-<n>' http://<rig>:8788/events
```
