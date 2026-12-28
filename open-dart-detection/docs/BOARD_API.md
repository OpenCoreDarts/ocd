# Open Board API

The HTTP and plugin contract the board exposes. A core-only install plays
locally: games, `/events`, the light sidecar, calibration, review and stats.
An optional add-on can link the board for online play. The core does not
require that add-on.

Events (SSE) are the other half of this API: **[`EVENTS_API.md`](EVENTS_API.md)**.
Licence split: [`LICENSING.md`](../../LICENSING.md).

Code is truth: `trainer/routes/`, `trainer/plugins.py`, `trainer/online_match_port.py`.
Default port **8788**.

## Network trust

Any device that can reach port 8788 can call the play routes. On a board with no PIN,
`POST /identity/backup`, `POST /identity/archive/key`, and passphrase
`POST /identity/archive/export` need a resident's tap where someone lives, and stay open
where nobody does. `POST /identity/backup/show` still answers a live one-time display token
from the ask. Those calls return the words, the archive key, or a passphrase-sealed archive.
`approver`, where a route asks for one, is an npub compared as a string. A refusal that the
caller is not a resident includes the resident list. A board PIN applies only after one is set.
It is 4 to 6 digits. Five wrong tries wait one minute, escalating to
5, 15, and 60 minutes on repeated failed batches, persisted across restarts in `admins.fails.json`
(a right PIN clears the count). Setting a board PIN closes `POST /identity/backup`,
`POST /identity/archive/key`, passphrase `POST /identity/archive/export`, and `GET /backup`:
they then need a live admin token. `POST /identity/backup/show`
still answers a live one-time display token from the ask; a token minted before the PIN was
set is refused. The concern is a casual tap from a device already on the home network.

`GET /events` allows 8 subscribers. One address other than loopback may hold at most 3 streams.
A parked identity request is capped at 2 per address; a full table of 8 refuses a new park.

Every HTTP request must send a `Host` header. A request without `Host` is refused. The header
must name a loopback, private, link-local, or `100.64.0.0/10` address, a single-label name, a
name ending in `.local`, `.lan`, `.home`, `.home.arpa`, `.internal`, or `.localdomain`, or an
entry in `DT_ALLOWED_HOSTS`. Any other host is refused. This blocks DNS rebinding. Every POST, PUT, PATCH and DELETE to the board must send
Content-Type: application/json, also when there is no body (send {}), and any `Origin` header on
those mutating requests, or on a websocket handshake, must match `Host` (403 otherwise). The board
refuses non-JSON mutating requests with 415. This stops a
web page on the same network from pressing the board's buttons. `POST /identity/archive/import` is
the one exception: the body is the raw file, and `X-OCD-Player` stands in for that content type.

---

## 1. HTTP routes by stability tier

Stability is the promise a plugin / sidecar can take: **stable** routes keep
their path, method, and documented behaviour across ocd-core point
releases. **Internal** routes exist for the tablet UI and may change without
notice.

### Stable

| route | notes |
|---|---|
| `GET /status` | Snapshot of the session / game. Safe to poll. Same envelope the tablet renders. |
| `GET /poll` | **DESTRUCTIVE.** See below. Sidecars must not call this. |
| `POST /throw` | Commit a dart at a confirmed board-mm contact. |
| `POST /detect` | Force a detection now (manual fallback). |
| `POST /visit/*` | Visit lifecycle: `/visit/new`, `/visit/resume`, `/visit/commit`. |
| `GET\|POST /game/*` | Game lifecycle: `/game/new`, `/game/resumable`, `/game/resume`, `/game/abandon`. |
| `POST /correct` | Revise the last committed throw. |
| `POST /review/*` | Batch-review: `/review/correct`, `/review/remove`, `/review/bounce`, `/review/add`, `/review/clear`. |
| `GET /board-geometry` | Board geometry the UI / relay draws. |
| `GET /games` | Pickable mode identifiers. |

**`GET /poll` is a DESTRUCTIVE read on the LAN.** It is the tablet's 400 ms tick: it
stamps `client_contact_ts` (and `?dirty` for an unsaved crosshair edit) and —
when no DecisionWorker is running — **drives** `decide_once()` (it can score).
`st.ui_events` are **not** consumed here (they ride `/status`). Sidecars
consume **`GET /status`** (snapshot) and **`GET /events`** (stream). Never
`/poll`.

**Hosted exception:** `GET /poll` through the hosted relay returns the full status view with
`event: false` and stamps dirty — it must **not** dispatch `decide_once`. A second hosted
`/poll` must not score.

### Internal

Everything else: `/calibrate/*`, `/camera/*`, `/identity/*`, `/roster`,
`/settings/groups`, `/settings/photos`, `/models`, `/tournament/*`, `/tournaments`, `/leaderboard`,
`/stats/*`, `/perf`, `/debug`, `/feedback`, `/undo`, `/client/resume`,
the static pages (`/`, `/modes`, `/changelog`). Plugin-mounted routes
(e.g. `/online/*` from an online-play plugin) are that plugin's contract, not the
core's.

`POST /roster/sharing` stores a player's answer to whether their games may leave the board. A
`POST /game/new` or a tournament match start that says `can_ask` gets a 409 with `code: "needs_answer"`
and the players who have not answered yet: `players` about sending, `global` about the Global board.
A caller that does not say it starts as before, and no answer counts as no.

`POST /roster/global` with `{"player": …, "show": true|false}` stores whether a player's scores may be
on the Global board. It is off until the player says yes, and a ranked match needs both players' yes.
`GET /roster` and `GET /identity/status` carry both answers as `sharing` and `global`: `yes`, `no`,
`ask`, or `pass` in `global` when the player's phone pass can not reach the Global board.

`GET /settings/photos` tells whether this board sends dart photos:

- `send_dart_photos`: the choice in effect
- `fixed`: `DT_SEND_PHOTOS` in the config decides it
- `offered`: the page shows the switch
- `stats_server`: a stats server is set
- `global_without_photos`: scores of this board count on Global without photos. `false` until the server says so
- `note`: a short line for the page, or empty

`POST /settings/photos` with `{"send_dart_photos": true|false}` stores the choice. Both routes answer only on
the board's own screen; the hosted page is refused.

The switch is offered when the stats server can list a score without the pictures, and also when the owner
has already turned sending off while that answer is unknown. Without a stats server it is not offered.

`DT_SEND_PHOTOS` uses the same spellings as the other `DT_*` flags: `1`/`true`/`yes`/`on` and
`0`/`false`/`no`/`off`. A set value that cannot be read stops sending, and a POST is then refused.

A dart picture leaves only when sending was on for the whole visit, up to the pull. Pictures already queued
when it is turned off are still sent.

`/events` and `/events/recent` are stable; they live in section 2.

---

## 2. `/events`

Read-only Server-Sent Events at **`GET /events`**. This is the extension seam
for darts-wled-style sidecars and voice callers.

Full contract (envelope, reconnect, event types, payloads): **[`EVENTS_API.md`](EVENTS_API.md)**.

---

## 3. Plugins

Optional plugin code reaches the core **only** through `trainer/plugins.py`.
A plugin that crashes at register time logs one line and is skipped — it must
never stop the board from starting.

### Discovery

Entry-point group **`ocd_core.plugins`**. Each entry point is a callable
`register(app, ctx, pipe)`. The ocdarts.com add-on, which is not part of this repository,
registers under the name `dart_room`.

Dev / tests override: **`DT_PLUGINS`**, comma-separated specs of the form
`name=module:fn` or `module:fn` (`fn` defaults to `register`). Example:

```
DT_PLUGINS=mine=my_addon:register
```

`load(app, ctx, pipe)` returns `{name: True|False}` and is stored on
`ctx.plugins`. `True` = loaded; `False` = kill-switched, self-disabled, or
failed.

### `register(app, ctx, pipe)` contract

A plugin may:

- set `ctx.match_port` (a `MatchPort`)
- set additional `ctx.<name>` objects it owns (`board_pair`, `board_channel`, …)
- mount routes on `app`
- start threads

A plugin may **not** import `trainer.pipeline*` internals. The core modules a
plugin is written against are `trainer.online_match_port`, `trainer.plugins`,
`trainer.review_ops`, `trainer.games.registry`, `trainer.tournament.replay`,
and `calibration.board_geometry`.

Return values:

| return | meaning |
|---|---|
| `False` | self-disabled (gate off). `ctx.plugins[name] = False`. |
| `None` / anything else | loaded. `ctx.plugins[name] = True`. |

Every exception is caught, printed as one line, recorded as not-loaded.

### `MatchPort` (`trainer.online_match_port.MatchPort`)

The one hook an external-match plugin implements. Off state is
**`ctx.match_port is None`** — no Null object. Every core call site already
guards `mp is not None and mp.live()`. `ctx.online_match` is a deprecated
alias of `ctx.match_port` for one release.

| method | when |
|---|---|
| `live() -> bool` | bound to a match |
| `allows_scoring() -> bool` | detection / hold / auto-bounce may run |
| `is_my_turn() -> bool \| None` | `None` if unknown |
| `public_status() -> dict` | `/status.online` (never the slot token) |
| `join(match_id, token, name=None) -> dict` | bind |
| `leave() -> dict` | unbind |
| `void() -> dict` | void the bound match |
| `on_hold_dart(label, confirmed)` | a dart was held (batch review) |
| `on_throw(label, confirmed, events)` | a dart was committed |
| `on_visit_pull()` | visit pulled |
| `on_correct(label, confirmed, idx=None)` | a held/last dart was corrected (`idx` is visit order) |
| `on_remove(idx)` | a held dart was discarded (phantom) |
| `on_turn_signal(kind)` | `"out_of_turn"` \| `"in_turn"` |
| `on_state_changed()` | after every `ctx.touch()` rev bump (core calls this; the plugin decides whether to publish) |

Optional: `status_extra() -> dict`. Merged into the `/status` envelope
(`board_pair`, `board_channel`). Missing / raising → core defaults
(`paired: False`, `enabled: False`).

The core also emits `plugins` (the load map) and, for one release, the alias
`integrations.dart_room` derived from `plugins["dart_room"]`.

### `ctx` attributes a plugin may use

| attr | what |
|---|---|
| `st` | `SessionState` — all mutable game state |
| `out_dir` | data directory (pairings, hub-match outbox stay here) |
| `rig_id` | enrolled rig id |
| `app_version` | installed ocd-core version |
| `default_player` | fallback player name |
| `touch()` | bump `st.rev` and notify a live `match_port` |
| `elog(type, **kw)` | decision log (best-effort, never raises) |
| `status_view()` | the `/status` envelope, callable off-route |
| `tournaments` | `TournamentRunner` or `None` |
| `plugins` | `{name: bool}` from the loader |

`pipe` methods a plugin may call: `resume_board`, `abandon_game`, `preview`.

A plugin may attach its own attributes (`ctx.board_pair`, `ctx.board_channel`)
and must not rely on any other `ctx.*` as a published contract.

### Kill switch

**`DT_PLUGIN_<NAME>=0`** (also `false` / `off` / `no`) skips that plugin.
`NAME` is the entry-point name, the explicit `name=` prefix, or the module's
top-level name, upper-cased, `.` / `-` → `_`. Example:
`DT_PLUGIN_DART_ROOM=0` skips the add-on that registers as `dart_room`, even
when that package is installed.

---

## 4. What a fork gets without any plugin

Install ocd-core and nothing else:

- local games (every mode), tablet UI on the LAN, calibration, review, stats
- `GET /status`, `GET /events`, the wled sidecar seam
- `ctx.match_port is None`, `ctx.plugins == {}`
- `/status.online == {"bound": false}`, `integrations.dart_room == false`
- no `/online/*` routes and no socket to a match service
- nothing under `trainer/` to delete

Online play is a separate package. If the board shows "offline only" after an
update, that package is not installed.

---

## 5. Online match fields

`GET /status` carries `online`. Without a match plugin, or when this board is not in a match,
that object is `{"bound": false}`. After a match ends it may also carry `last_match`
(`match_id`, `status`, `ended_by`, `winner`, `reason`). A client may read these fields of a
live `online` object. The seat token is not among them.

- `bound`, `match_id`, `hub_url`, `play_url`, `name`, `slot`, `run_id`, `last_seq`, `hub_status`
- `is_my_turn`, `player_colors`, `last_error`, `divergence`, `disputed`, `seat_lost`
- `resumed_darts`, `pending_early`, `rewind_open`, `insert_before_win`, `taken_back`, `outbox`
- `headless_game_ui`, `open_visit`, `last_visit`
- `waiting_on`: null when this board may throw, otherwise `opponent_joining`, `syncing`,
  `opponent_throwing`, `opponent_not_pulled`, `seat_lost`, `match_over`, or `bull_waiting`
- `waiting_for`: the name the wait is on, or null
- `out_of_turn`: null, or `{outcome, n, at}` while that notice is still current
- `resync`
- two seats: `opponent_board` `{seated, online, last_seen}`. More than two: `other_boards`,
  one row per other seat (`seat`, `name`, `seated`, `online`, `last_seen`)
- `bull`: the bull-off view, or null
- `your_way`: `{seat, route, kind}` while the other seat of a two-seat match is throwing, else null
- `local_slots` and `local_handover` when this board holds more than one local seat

---

## 6. Personal archive

`POST /identity/archive/export` and `POST /identity/archive/import` are **internal**, same tier as
the rest of `/identity/*` (§1). The file they move is specified in
[`ARCHIVE_FORMAT.md`](ARCHIVE_FORMAT.md). Code: `identity_archive_export` and
`identity_archive_import` in `trainer/routes/identity.py`.

Both routes answer 501 `player_ids_unavailable` when `identity.AVAILABLE` is false. Both then run
`_archive_guard` before they read a body: 409 `game_in_progress` when `ctx.idle_boundary()` is
false, and 409 `resumable_game_pending` when `resume_probe.has_resumable_family` is true. Neither
route finishes a game.

The hosted relay does not forward `/identity`. That also covers `POST /identity/archive/key` below.

### Show the archive key

`POST /identity/archive/key`. JSON body.

| field | required | meaning |
|---|---|---|
| `player` | yes | local name, normalised. Missing, not a string, or empty after that is 400 `invalid_archive`. |
| `approver` | when someone lives here | that resident's `npub`. |

The string is `archive_envelope.encode_ocdak` of `archive_sk_from_nsec` on the key file
`identity.load` already holds. There is no second derivation. Success is 200
`{"key", "qr_png", "qr_svg"}`. `key` starts with `ocdak1`. The QR is the same `_qr` helper as the
guest pass and **Show my 12 words** (`segno`, PNG data URI, SVG only if the PNG writer fails).

`identity.AVAILABLE` false is 501 `player_ids_unavailable` before anything else. Otherwise the
hosted page is refused even on an open board and even with an admin token: 403 `at_board`,
detail `Change this at the board.` The lazy crypto import failing is the same 501 (logged as
the exception type name only). No key file is 409 `no_key_here`, detail `This board does not
keep an archive key for this player.` That check is before approval, same as **Show my 12
words** answering `no_words_here` before the PIN.

Approval then matches **Show my 12 words**. On a board with no PIN, any device that can reach
port 8788 can make this call (see Network trust). A PIN board is 409 `admin_pin` (`action`
`identity_archive_key`) until a live admin token. An open board where someone lives is 403
`not_a_resident` until `approver` is one of them. An open board whose only keys were made here
(those players are not residents) returns the key with no approver.

The route does not call `_archive_guard`. A game in progress still returns the key. Every
response, including 200, sends `Cache-Control: no-store`. The success path writes no log line.
A derivation error is 500 `archive_failed`; the log has the exception type name only, never the
key. A closed name, a household pass, and a guest have no key file, so the route answers
`no_key_here` and the screen does not offer the control.

The words, the archive key, and the passphrase on export and import are derived in memory and
deleted before the response. Those routes do not write them. An error log records the exception
type name only (`_archive_failed`).

### Export

`POST /identity/archive/export` with a JSON body.

| field | required | meaning |
|---|---|---|
| `player` | yes | local name, normalised. Empty after that is 400 `invalid_archive`. |
| `passphrase` | no | a non-empty string selects `kdf_mode` 2. Absent selects mode 1. |
| `holder_pk` | mode 2, if this board has no key file | 64 lowercase hex. |
| `npub` | mode 2, if there is no key file and no `holder_pk` | bech32 `npub`. |
| `approver` | mode 2, when someone lives here and the board has no PIN | that resident's `npub`. |

Mode 1 uses the key file `identity.load` for that player. No key file is 400 `invalid_archive`.
A mode 1 export with only `player` stays open on a PIN board: the file is sealed with that
player's key and opens only with their 12 words or archive key, and those are shown only with
the PIN. Mode 2 uses the same approval as `POST /identity/archive/key`: a PIN board is 409
`admin_pin` until a live admin token; an open board where someone lives is 403 `not_a_resident`
until `approver` is one of them; an open board whose only keys were made here returns the file
with no approver.
The holder is the key file's public key when the file exists, otherwise `holder_pk`, otherwise
`npub`. No holder is 400 `invalid_archive`.

Success is 200 `application/octet-stream`. `Content-Disposition` is
`attachment; filename="<name>.ocd-archive"`, where `<name>` is `player` reduced to
`[a-z0-9_-]`, or `player` when that is empty. Headers:

| header | value |
|---|---|
| `X-OCD-Archive-Events` | signed events in the file |
| `X-OCD-Archive-Legacy` | older games in the file |
| `X-OCD-Archive-Legacy-Unowned` | older games left out because this board has no binding to this player |

There is no `mm` header. The temp file under the data directory is removed before the response,
including the `.partial` beside it.

### Import

`POST /identity/archive/import`. The body is the raw file, up to 32 MiB (`MAX_ARCHIVE_BYTES`).
A `Content-Length` over that cap is refused before a byte is read. A stream that would pass the
cap stops and answers 413 (`_archive_body`).

`X-OCD-Player` is required. Send **one** credential:

| credential | headers | admin gate |
|---|---|---|
| key already on this board | none of the three below | `require_admin(..., "backup_restore")` |
| 12 recovery words | `X-OCD-Words` | `require_admin(..., "identity_import")` |
| archive key | `X-OCD-Archive-Key` and `X-OCD-Npub` | `require_admin(..., "backup_restore")` |
| passphrase | `X-OCD-Passphrase`, and `X-OCD-Npub` or a key file for the player | `require_admin(..., "backup_restore")` |

More than one of `X-OCD-Words`, `X-OCD-Archive-Key`, and `X-OCD-Passphrase` is 400
`invalid_archive`. Zero of them with no key file is the same code. An archive key without
`X-OCD-Npub` is the same code. A passphrase uses `X-OCD-Npub` when that header decodes, and
otherwise the key file. Neither holder is 400 `invalid_archive`.

The route opens the file and calls `restore_events.restore_archive` with that holder and
`local_player_name` set to the player. Success is 200 and the JSON of `RestoreReport`
(`events_stored`, `games_written`, `throws_written`, `throws_voided`, the `skipped_*` counts,
`retired_rig_key`, `unknown_types`, `legacy_inserted`, `legacy_skipped`, `kept_live`,
`kept_untracked`, `kept_zero`, `refused`). A game that was skipped is still HTTP 200. The skip
is a count in that JSON. `open_archive` drops unknown record types before restore sees them, so
`unknown_types` in this JSON stays 0 for those lines. The count is
`OpenedArchive.skipped_unknown`, and the route does not return it.

After a successful import the route rebuilds bindings and local high scores. A failure there is
logged as the exception type name. The stats commit stands.

### Refusals

Archive errors use `{"code": "<code>", "detail": "<code>"}`. Admin refusals are the
`require_admin` response and are not rewritten. The route does not emit `admin_required`.

| status | code | when |
|---|---|---|
| 501 | `player_ids_unavailable` | identity crypto is not available |
| 409 | `game_in_progress` | a game is on the board |
| 409 | `resumable_game_pending` | a game is waiting to be resumed |
| 409 | `admin_pin` | any import credential, the board has a PIN, and no live admin token. Detail is the PIN sentence, plus `action` and `admins`. |
| 403 | `at_board` | any import credential from the hosted page, with or without a PIN. Detail: `Change this at the board.` |
| 400 | `invalid_key_or_corrupt_archive` | the key does not open the file |
| 400 | `invalid_archive` | a bad request, a file this board will not parse, `unsupported_archive`, or `passphrase_too_short` |
| 413 | `archive_too_large` | the body or the sealed file is over 32 MiB |
| 500 | `archive_failed` | any other exception. The log has the type name only. |
| 200 | — | export: the file. import: `RestoreReport` JSON, including when games were skipped. |
