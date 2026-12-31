# Playing on an OCD board from a signer app — the open contract

This is everything a third-party signer app needs to let its user play on an OCD board as
themselves: what the board shows, what the app signs, where it sends it, and what the board answers.
It describes the code as built (`trainer/guest_pass.py`, `trainer/guest.py`,
`trainer/routes/guest.py`, `trainer/routes/control.py`, `trainer/ocd_verify.py`,
`trainer/sign_run.py`, `trainer/pass_end.py`, `trainer/m13_send.py`). Where this page and the code
disagree, the code wins and this page is the bug.

Everything here happens between the phone and the board on the same local network, or with no
network at all. Nothing goes to the internet. The player's key never leaves the phone.

Every POST, PUT, PATCH and DELETE to the board must send Content-Type: application/json, also when there is no body (send {}). The board refuses other requests with 415. This stops a web page on the same network from pressing the board's buttons.

## 1. The idea in one paragraph

The board makes a fresh key pair of its own (the **guest key**) and a one-time **nonce**, and shows
them as a code. The player's app signs a public statement — a **pass** — saying "this board's guest
key may play and record stats as me", for a limited time (a **guest pass**) or until it is removed
(a **household pass**, for someone who lives at the board). The board checks the pass. Nothing
happens on the board until a person at the board says yes: the host for a guest, someone who lives
there for a household pass. The app can end its own pass later with a second signed event.

## 2. Keys and events

All signatures are BIP-340 Schnorr signatures over secp256k1, as in Nostr (NIP-01):

- `pubkey` is the 32-byte x-only public key, as 64 lower-case hex characters.
- `id` is the SHA-256 of the UTF-8 JSON array `[0, pubkey, created_at, kind, tags, content]`,
  written with no whitespace at all (`separators=(",", ":")`), non-ASCII characters written as
  themselves (not `\u` escapes), and the tags in the event's own order. 64 lower-case hex.
- `sig` is the 64-byte Schnorr signature of the 32-byte `id`, as 128 lower-case hex characters.
- `created_at` is an integer number of Unix seconds. A string or a float is refused.

The serialisation is where two implementations usually disagree. The test vectors (§9) pin it.

## 3. The challenge the board shows

When someone opens a slot at the board, the board makes:

| field | what it is |
|---|---|
| `nonce` | 16 random bytes, 32 lower-case hex. Names this challenge. |
| `grant_id` | 16 random bytes, 32 lower-case hex. Names the pass that will come of it. |
| `guest_pk` | the board's fresh guest public key, x-only, 64 lower-case hex. |
| `rig_id` | the board's own id (a short string such as `rig-0a1b2c3d4e5f`). |
| `household` | `true` for a slot for someone who lives here, else `false`. |
| `board_name` | the board's display name. |
| `rig_pk` | this board's public key K, 64 lower-case hex, when the board has one. Absent when it does not. |

A challenge lives **120 seconds**, or until **three** answers to it were refused, whichever comes
first. A board has **one** challenge open at a time: opening a new one cancels the old one.

### 3.1 The board's code (QR)

The QR on the board's screen is a plain URL:

```text
http://<board>:<port>/g/<nonce>#r=<rig_id>&g=<guest_pk>&d=<grant_id>&h=<0|1>&n=<board_name>&k=<rig_pk>
```

- `<board>:<port>` is the address the board is reachable at on the local network (its LAN IP when
  the screen itself was opened on `localhost`). The trainer's usual port is `8788`.
- The part after `#` is a URL fragment. A phone's camera app opens `/g/<nonce>` (a fragment never
  reaches a server), which is the board's own web page for browsers (§6). An app reads the fragment
  and has the whole challenge **without any network**:
  - `r` — the rig id, percent-encoded;
  - `g` — the guest key (hex);
  - `d` — the grant id (hex);
  - `h` — `1` for a household slot, `0` for a guest slot;
  - `n` — the board name, percent-encoded as UTF-8 (every character outside `A–Z a–z 0–9 - _ . ~`
    is encoded, a space as `%20`, `&` as `%26`);
  - `k` — this board's public key, 64 lower-case hex, when the board has one. A board without a
    key leaves `k` off.
- The nonce is the last path segment before `#`.

### 3.2 Finding the board on the network

`GET /api/control/v1/hello` answers every board on the network (no token needed):

```json
{"board_name": "...", "rig_id": "...", "ocd_version": "...", "api": 1,
 "linked": false, "controller_name": null, "linked_since": null,
 "guest_nonce": "0123…cdef", "rig_pk": "82f9…a232"}
```

`rig_pk` is this board's public key when it has one, and absent when it does not. It is not a secret.

`guest_nonce` is the nonce of the challenge that is **waiting for an answer** right now, and `null`
otherwise (no challenge, expired, or already answered). An app that lists boards on the local
network can show only those with a `guest_nonce`, then fetch the challenge (§5.1).

## 4. The pass

### 4.1 The event

```text
kind        31210
content     ""                                          play-only
            "ocd-consent:v1:" + <K>                     consent, for this board's key
created_at  the phone's clock, Unix seconds
tags, in exactly this order:
  ["d", grant_id]
  ["guest", guest_pk]
  ["venue", rig_id]
  ["expiration", "<unix seconds>"]        a guest pass
     — or —
  ["length", "permanent"]                 a household pass
  ["scope", "play"]
  ["scope", "stats:write"]
  ["name", display_name]
  ["nonce", nonce]
```

Eight tags, each exactly two strings, in this order — a different order changes the `id` and is
refused (`bad_tags`). Kind 31210 is in the addressable range (30000–39999), which needs the `d` tag;
the pass has it.

- **Content is one of two strings.** `""` is play-only: the board may play and record, and the
  seat stays off Global and Ranked. `ocd-consent:v1:` plus this board's K (64 lower-case hex, no
  space) is consent for that key. The seat in a result is always the pass's `pubkey`, never the
  `guest` tag. A pass whose `pubkey` is K is `rig_key_as_player` on every content, including an
  empty one. A consent line that names some other well-formed key is `wrong_rig_key`. Anything
  else is `bad_event`.

- **A guest pass** carries `expiration` (NIP-40): the end of the pass as a decimal integer in a
  string. The app offers two lengths: **Tonight** (the next 04:00 in the phone's own time zone;
  between 00:00 and 03:59 that is the same morning) and **24 hours** (`created_at + 86400`). The
  board does not know the phone's time zone, so it checks only the bounds below.
- **A household pass** carries `["length", "permanent"]` **instead of** `expiration` — no
  expiration tag at all. It is valid on that one board until it is ended. `permanent` is the only
  length there is; anything else is `bad_tags`. Only a household slot (`household: true`) takes one;
  a guest slot refuses it (`length_not_offered`), and a household slot refuses a pass that ends
  (`wrong_length`).
- `name` is how the player wants to appear on the scoreboard: not empty after trimming, at most 24
  characters, printable only (no control characters, line breaks, direction overrides or
  zero-width marks). The board may ask its host for a different board name if it collides with a
  name already on the board; the signed name stays as signed. **A board that knows the signer's
  npub** (it played there before: a key that was removed, an earlier pass) puts the player under the
  name it already holds for that npub, whatever `name` says — one Player ID is one name on a board.
  **The signed `name` is the player's own name for the world**: a board sends
  it (never a host-typed board name) with any result it uploads for the player, and the pass's
  `created_at` as the time that name took effect (`name_ts`).
- `["scope", "play"]`: this board may play as the player, for the pass's time.
- `["scope", "stats:write"]` means: **"this board may record my games and count them globally under
  my ID, Elo included"**. It is the player's standing permission (a delegation): a result played
  under the pass carries the pass itself, so an indexer checks that the pass is signed by the
  result's npub, names the result's board as its `venue`, and covers the time of play (a household
  pass: until its published `ended` record). **Ranked through a pass needs no co-signature.** An
  optional one-tap confirm (kind 1707) is only for official tournaments and for ranked play on
  untrusted boards. A ranked game with a pass player counts on that board only (§5.4).

### 4.2 Time rules, against the board's own clock

For a guest pass, with `now` the board's clock:

- `created_at < expiration <= created_at + 86700` (24 hours and 5 minutes);
- `created_at <= now + 300` and `expiration <= now + 86700` — a phone may run up to five minutes
  ahead, but a pass dated in the future cannot outlive a day;
- `expiration > now`.

For a household pass: `created_at <= now + 300`. It has no end time.

A game that was already running when a guest pass ends may finish as that player.

### 4.3 Check digits

Board and phone each show four digits so the person at the board can see both talk about the same
pass. The phone computes them itself from the challenge it is about to sign — never taken from the
board:

```text
msg    = "ocd-pass-check-v1:" + guest_pk + ":" + nonce + ":" + rig_id + ":" + grant_id
digits = uint32_be(sha256(utf8(msg))[0:4]) mod 10000, written as four digits with leading zeros
```

`guest_pk`, `nonce` and `grant_id` are lower-case hex; `rig_id` is used as it is. Example (from the
vectors): `guest_pk` = 64 × `a`, `nonce` = 32 × `b`, `rig_id` = `board-a`, `grant_id` = 32 × `c`
gives `8745`. A signer app should show the board's name and these digits and ask "Same number on
the board?" before signing. For a household pass this matters most: a wrong approval is permanent.

A board that has a key also shows four **v2** digits, and those are the ones in large type. v1
stays on the screen as a muted line, `v1 signer: ` plus the four v1 digits, so an older signer
that only knows v1 still has a number to read:

```text
msg    = "ocd-pass-check-v2:" + guest_pk + ":" + nonce + ":" + rig_id + ":" + grant_id + ":" + k
digits = uint32_be(sha256(utf8(msg))[0:4]) mod 10000, written as four digits with leading zeros
```

`k` is the board's public key, lower-case. The same example with K
`79c0929be9bff7a5ee15eced2998dbc64756ee6f22e927fde811d4cdb9653aef` gives v1 `8745` and v2 `5517`
(vector "digits vector 0 plus K"). A board without a key shows only v1, under `digits`, and sends
no `digits_v1` or `digits_v2`. A board with a key answers `digits` = v2, plus `digits_v1` and
`digits_v2`.

## 5. Handing the pass to the board

### 5.1 On the same network

Read the challenge (also gives the seconds left):

```text
GET /api/guest/v1/challenge/<nonce>
200 {"nonce", "grant_id", "guest_pk", "rig_id", "household", "board_name", "expires_s",
     "rig_pk", "digits", "digits_v1", "digits_v2"}
404 the challenge is unknown or has expired
```

`rig_pk`, `digits_v1` and `digits_v2` are present when the board has a key. Without a key the
body has `digits` (v1) and no `rig_pk`. The JSON name is `rig_pk`; the QR fragment's name for the
same key is `k` (§3.1).

Hand in the signed pass:

```text
POST /api/guest/v1/accept
Content-Type: application/json
{"nonce": "<nonce>", "event": { …the full signed event… }}

200 {"ok": true}                      the pass arrived — it is NOT on the board yet
400 {"detail": "<a sentence>", "code": "name_too_long" | "name_chars"}
422 {"detail": "<code>", "code": "<code>"}       any other refusal (§8)
```

The board reads only `nonce` and `event`. Nothing an app sends can approve the pass: a guest pass
waits for the host's Add at the board; a household pass waits for someone who lives there to tap
their name on the board's screen. Tell the player to look at the board. The first valid answer to
a challenge is the one that counts; a second answer is refused (`already_answered`).

### 5.2 With no network: the answer code

When the phone cannot reach the board, the app shows a QR code holding a compact JSON object, and
the board's screen reads it — live, through the board's tablet app's scanner, which hands the board
the decoded text (`POST /guest/answer-text {"nonce": "<nonce>", "text": "<the QR's text>"}`, a
board-screen route), or from a photo in a plain browser (`POST /guest/answer-scan`). Both take the
same text and refuse it with the same codes (§8). Non-ASCII letters may be written as `\uXXXX`:

```json
guest pass:      {"pubkey": "…", "created_at": 1790000000, "exp": 1790010800, "name": "…", "sig": "…"}
consent:         {"pubkey": "…", "created_at": 1790000000, "exp": 1790010800, "name": "…", "sig": "…", "c": 1}
household pass:  {"pubkey": "…", "created_at": 1790000000, "name": "…", "sig": "…"}
```

`"c"` is consent only when it is **exactly the integer 1** and the challenge carries a non-empty
string `rig_pk`. Content is then `ocd-consent:v1:` plus that key. `true` does not count. Anything
else, including a missing `"c"`, leaves content `""` (play-only). Vector "answer QR with c"
rebuilds event id `8c915ba81d153faf5c497477823ab15e0ccdbf28c4be50b22b25f95840767702`.

The board rebuilds the whole event from its own challenge (`d`, `guest`, `venue`, `nonce`, the two
scopes) plus these fields — for a household slot it inserts `["length", "permanent"]` itself, so the
household answer has **no** `exp` (an `exp` there is ignored) — computes the `id` and checks `sig`
against it. A signature over anything else fails as `bad_event`. About 200 bytes; no `id` is sent,
because the board computes it.

### 5.3 What became of the pass

The app lists a pass only once the board has it. It can ask, read-only, on the same network:

```text
GET /api/guest/v1/pass/<grant_id>
200 {"state": "waiting" | "live" | "ended" | "unknown"}
```

- `waiting` — the pass arrived at the open slot; the host's Add (a guest) or a resident's tap (a
  household pass) has not happened yet.
- `live` — on the board.
- `ended` — removed, ended by the phone (§7), or past its `exp` — or a household pass whose venue
  is not this board's rig id (a plain backup restored onto a new SD card gives the board a new id;
  an archive from another board): the board keeps the record set aside, and it counts for nothing
  there. The person scans once more on the board, which makes a new pass.
- `unknown` — never arrived, turned away at the board ("Not them", the slot closed), or not a grant
  id of this board.

The answer is that one word: no name, no npub, no time. Like every `/api/guest/v1/*` route it is
served on the local network only, never through a hosted tunnel.

### 5.4 What a board records and sends for a pass game

- **Who played is fixed when the game starts**: the board records each player's npub, the name it
  will send and the pass, and every dart and result of that game uses that record — never a name
  lookup when the upload leaves, so a pass that ends, a later key, a rename or a merge never changes
  whose a game was.
- A result the board uploads for a pass player carries `player_npub` (the signer's npub), `player`
  (the pass's signed `name`), `name_ts` (the pass's `created_at`) and `player_pass` (the signed pass
  event, unchanged; it holds no key). A dart carries `player_npub`, `player_name` and `name_ts`.
- The board signs a **1701** (and a **1706** when a result is corrected) for a finished run
  ([`RESULT_FORMAT.md`](RESULT_FORMAT.md)). It
  signs **when the commit that ends it lands** (trigger `over`): with batch review off, the winning
  dart; with batch review on, the pull that commits the held winning card. The 60 s quiet timer is
  only the fallback for a held winning card that is never pulled. End game, New game, and a
  correction keep their own triggers. A second trigger of the same finished run signs nothing new.
  An abandoned run is not signed at the next start.
- A consenting seat (content `ocd-consent:v1:` plus this K) drops `noglobal`, and a ranked game is
  posted, only when central advertises `delegation`, this board's clock was reliable at the
  start of the run, and the player said yes to the Global board on this board. The pass lets the
  board record and send; it is not that yes. Without that capability the board keeps `noglobal` and `elo_status: "local"`,
  and the new jobs (`run_result`, `delegation_end`, `rig_key_bind`) stay queued. They are not
  dropped. `tu` (this board holds K and the clock is not reliable) keeps every seat, residents
  included, off Global and Ranked.
- A play-only seat (content `""`) stays on `noglobal`, and a ranked game that includes one stays
  `elo_status: "local"`, even when central advertises `delegation`.
- A player without any ID is sent with `player_npub: ""` and their results are tagged `noglobal`:
  global lists need an ID.
- A signed result sent to a central that lists `result_scope` also carries `result_scope`: for every
  seat of that event, whether the seat may be shown (`seen`), stays off Global (`noglobal`), has
  stats off (`stats_off`), and which groups it counts for (`group:` hashes). A seat may be shown
  only where every one of its darts may be shown: one dart thrown with Global off keeps the seat off
  Global, and a group counts only if the seat was in it for every dart. The map is stored when the
  run is handed to signing. A game that is reopened and played on can be restricted further, never less.

### 5.5 Consent

Consent is the content string in §4.1, not a separate signature. A resident pass the board makes
for someone who lives here is the same string, signed by that resident's player key, with the
`guest` tag equal to K. K never signs a pass. That pass is not handed in on
`/api/guest/v1/accept` (`wrong_guest` there, because the guest tag is K).
A phone pass with content `""` is play-only on purpose when it is signed after this board first
showed the key it holds now. One signed before that, still live, is a legacy pass:
the board asks that player to update the Player ID app and scan once more.

## 6. The board's own web page (for browsers)

`http://<board>:<port>/g/<nonce>` is a page for phones without an app. It builds the unsigned pass
and hands it to a signer through NIP-55 (an Android `intent:` link with
`S.type=sign_event`, `S.returnType=event`, `S.compressionType=none` and a callback URL), or to a
NIP-07 browser extension (`window.nostr.signEvent`). The callback URL is
`http://<board>:<port>/g/<nonce>/r/`; the signer appends the signed event, URL-encoded JSON, and
opens it. The board takes the pass from that URL alone (once or twice URL-encoded is accepted, at
most 8192 characters) and answers with a short result page. A signer that supports NIP-55's web
callback works with this page without knowing anything else in this document.

## 7. Ending a pass from the phone

A pass can always be removed at the board. The phone can also end it itself while it reaches the
board on the local network. Two event shapes are accepted on the same route. A kind **1703** is
the one a current signer sends (§7.1). Kind **27235** is still accepted.

### 7.1 A player ends with kind 1703

```text
POST /api/guest/v1/end
Content-Type: application/json
{"event": { …a signed kind-1703 event… }}
```

```text
kind        1703
content     ""
created_at  within 120 seconds of the board's clock, either way
tags:
  ["e", <pass event id, 64 lower-case hex>]
  ["venue", <the pass's venue>]
  ["purge", "1"]              optional, accepted, not read
signed by the same key that signed the pass
```

- The signer must be the pass's own signer. A board-signed 1703 posted here is `wrong_signer`.
  The board does not add a second 1703 beside the player's.
- `created_at` earlier than the pass's `created_at` is `end_before_pass`. Equal to the pass is
  allowed.
- The event is accepted once. A second post, or any later 1703 for a pass that already has one,
  is `replayed`.
- The board signs its own 1703 (same shape, signer = K, and only for a consent pass that names
  this K) when the board itself ends that pass: the host removes it, Replace board key, Free this
  name, or a newer pass replaces it. A play-only pass is not board-signed. Those events are not
  sent to this route by the board.

```text
200 {"ok": true}
403 {"code": "wrong_signer"}
404 {"code": "unknown_pass"}
409 {"code": "replayed"}
422 {"code": "bad_event" | "bad_tags" | "wrong_venue" | "end_before_pass" | "stale"}
```

### 7.2 The 27235 form, still accepted

```text
POST /api/guest/v1/end
Content-Type: application/json
{"event": { …a signed event… }}
```

The event is NIP-98 shaped:

```text
kind        27235
content     ""
created_at  within 120 seconds of the board's clock, either way
tags (each exactly once; any order; other tags are ignored):
  ["u", "http://<board>:<port>/api/guest/v1/end"]
  ["method", "POST"]
  ["d", grant_id]                 the pass to end
  ["venue", rig_id]
signed by the same key that signed the pass
```

- `u` must be this board's own end address: `http://` plus the host and port the request was sent
  to, or the board's LAN IP, host name or `<host name>.local` on that same port, plus the exact
  path `/api/guest/v1/end` — no query, no fragment, no trailing slash.
- The signer must be the pass's own signer (its parent). Anyone else is `wrong_signer`.
- Each event works once: the board remembers a used event id for 10 minutes, and an event older
  than 120 seconds is refused anyway (`stale`).
- Ending a pass that already ended answers `200` again.
- A household pass set aside on this board because its venue is another rig id (§5.3): the phone
  signs `venue` = the pass's own venue, as it always does. The board checks the event in full
  against THAT venue (signature, `u`, signer, once, `created_at`), records the end, and answers
  `404 {"code": "unknown_pass"}` — the pass was not live on this board, and an app clears its entry
  on `unknown_pass` as on `ok`. Any other venue stays `wrong_venue`.

```text
200 {"ok": true}
403 {"code": "wrong_signer"}
404 {"code": "unknown_pass"}
409 {"code": "replayed"}
422 {"code": "bad_event" | "wrong_kind" | "bad_tags" | "wrong_url" | "wrong_venue" | "stale"}
```

A board that cannot be reached keeps the pass until it ends by time (a guest pass) or is removed at
the board. Say so to the player.

## 8. Refusal codes

Codes are stable words; the `detail` is for people and may change. The board never echoes what it
was sent.

| code | where | meaning |
|---|---|---|
| `unknown_challenge` | accept, answer code | no such challenge, or it expired (120 s, or three refused answers) |
| `already_answered` | accept | a valid pass for this challenge already arrived |
| `bad_event` | accept, end | not a well-formed event, or its `id` or `sig` does not check out; also a 1703 whose content is not `""`, or whose signer is neither the pass nor the K that pass consents to |
| `wrong_kind` | accept, 27235 end | the kind is not 31210 (pass). On the 27235 end path, the kind is not 27235. A 1703 is not this code (§7.1) |
| `bad_tags` | accept, end | tags missing, extra, out of order (pass), or malformed |
| `length_not_offered` | accept | a household pass on a guest slot |
| `wrong_length` | accept | a pass that ends, on a household slot |
| `empty_name` | accept | the `name` is empty |
| `name_too_long` | accept (400) | the `name` is over 24 characters |
| `name_chars` | accept (400) | the `name` has a character the board cannot show |
| `wrong_venue` | accept, end | `venue` is another board's id |
| `wrong_guest` | accept | `guest` is not this challenge's guest key. A resident pass (guest tag = K) is this code on the LAN route |
| `wrong_rig_key` | accept | content is `ocd-consent:v1:` plus a key that is not this board's K |
| `rig_key_as_player` | accept | the pass is signed by K. K is not a player |
| `wrong_nonce` | accept | `nonce` is not this challenge's |
| `wrong_grant` | accept | `d` is not this challenge's grant id |
| `wrong_person` | accept, answer code | a **Renew** code: the board opened it for one player's row and takes that row's own npub only; the pass is signed by another one. `detail` names the row ("This code is for Ada — ask for a new code.") — an app shows it as it is. A plain guest code is open to any npub and never answers this |
| `bad_expiry` | accept | a guest pass's times are outside §4.2 (often a phone clock that is wrong) |
| `expired` | accept | a guest pass that already ended |
| `bad_created` | accept | a household pass dated more than five minutes ahead of the board |
| `bad_answer` | answer code | the answer code's JSON is not the shape in §5.2 |
| `no_code` | answer code | no QR code found in the photo |
| `wrong_url` | end | `u` is not this board's end address |
| `stale` | end | `created_at` is more than 120 s from the board's clock |
| `unknown_pass` | end | no pass with that `d` on this board, or one kept aside as another board's (§7) |
| `wrong_signer` | end | signed by someone other than the pass's signer |
| `replayed` | end | this event was already used. A 1703 for a pass that already has an end is `replayed` too, even when the event id is new |
| `end_before_pass` | 1703 end | `created_at` is earlier than the pass's |
| `too_large` | answer photo (413) | the photo is over the size the board will read |
| `nothing_arrived` | board confirm | the slot has no pass yet |
| `needs_resident` | board confirm | a household slot, and nobody who lives here can approve it |
| `no_resident` | open household (409) | the same, at the moment the slot is opened |
| `already_here` | confirm, answer (409) | this Player ID already has a name on this board |
| `already_resident` | household approve (409) | this Player ID already lives here |
| `bad_name` | confirm | the board name is empty or not a name the board can show |
| `name_in_use` | confirm | that board name is already taken |
| `local_name` | household approve | the name is a plain local name and cannot become a Home pass |
| `not_household` | household approve | the pass that arrived is not a Home pass |
| `not_a_resident` | household approve, board end (403) | the tap is not someone who lives here |
| `restart_first` | open (409) | a keys restore changed this board's id; passes wait until the next start |

`no_consent` is the resident-path check inside `check_board_resident`. No phone or board-screen
route answers it. Indexer codes (`not_canonical`, `bad_legs`, `bad_mp`, `seat_mismatch`,
`replay_mismatch`, `metric_mismatch`, `winner_mismatch`, `time_unknown`, and the rest of the
result checker) are not answers of these routes. `time_unknown` is the `tu` tag on a result, not
a refusal.

Refused answers count toward the challenge's three tries.

## 9. Test vectors

`trainer/tests/fixtures/pass_vectors.json` holds the vectors every implementation (the board, its web
page, any app) must agree with. It is append-only: existing entries never change.

- `passes`: each entry has a full signed `event`, the challenge it answers (`rig_id`, `guest_pk`,
  `nonce`), the board's clock (`now`) and what the board says (`expect`: `ok` or a refusal code).
  An entry with `"household": true` is checked the way a household slot checks it. The vector
  "a household pass, on the household route" is the very same signed event as "a household pass is
  not offered yet": refused on a guest slot, accepted on a household slot.
- An entry with `"for_npub"` is checked on a Renew slot opened for that npub: the same
  signed event (the three-hour pass) is `ok` when its signer is that npub, `wrong_person` otherwise.
- `digits`: `guest_pk`, `nonce`, `rig_id`, `grant_id` and the four digits they give.
- `consent_passes`: the same shape, checked with this board's `rig_pk`. "A lan"
  is a consent pass (`ocd-consent:v1:` plus K) and `expect` is `ok`. "answer QR with c" is rebuilt
  from `challenge` plus `answer`; `"c"` is the integer 1.
- `check_digits_v2`: the same inputs plus `rig_pk`, and both `v1` and `v2`. "digits vector 0 plus K"
  is v1 `8745` and v2 `5517`.

An app should reproduce every `ok` event's `id` from its tags and fields (the serialisation in §2),
build the same tag list from the challenge, and compute every `digits` entry. The signing keys in
the file are derived from the BIP-39 test mnemonic below; the board ids in the signed events are
`board-a` and `board-b`.

`trainer/tests/fixtures/nip06_vectors.json` is for an app that keeps the player's key. It holds 20
vectors. Each vector has a `passphrase` (empty on the first). Derive the key from the BIP-39
English test mnemonic (`abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about`)
with that passphrase, on path `m/44'/1237'/0'/0/0`. Compare `npub`, the x-only public key, and the
event `id`. The file stores no words and no `nsec`. The event content and tags hold non-ASCII
text, quotes, a backslash and a line break — the characters where event serialisations part ways.
The signature must verify. `gen_nip06_vectors.py` beside the file writes it.

## 10. What a pass does and does not prove

A pass proves the player allowed **that board** to play as them for that time. It does not protect
the player from a dishonest board: the guest key sits on the board, so the board can act as the
player until the pass ends. Only approve a pass for a board you trust — for a household pass, your
own.
