# Security

The board serves on the local network. The board trusts that network. A PIN protects admin actions. It does not hide the board from a device that is already on the network.

## Without a PIN

Any device on the network can do what the board screen can. That includes:

- showing the 12 words
- showing the archive key
- exporting an archive with a passphrase
- recording from the microphone
- unlinking a controller
- enabling the speaker for a login on the Pi
- switching board mode or power on `:8090`

Where someone lives here, those identity calls ask for a resident's npub as a confirmation step.

The board compares that npub as a string. It is not an authenticated check: without a PIN the network is trusted.

When the last PIN admin leaves, the board returns to open. An admin whose ID leaves the board loses the PIN too. This also holds when a board-made ID gives its name to the player's own ID. A board that has been handed on must not stay locked by a PIN nobody can enter.

## With a PIN

A request marked as coming from the hosted page is refused on every admin action.

On a board with no PIN, joining a group and choosing the model still answer that page, as they did before. Every other admin action is refused there too.

On a board with a PIN, the hosted page is refused on every admin action, groups and the model included. The board's own screen and a phone on the LAN are not marked that way.

Every admin action needs an admin's PIN. That covers board settings, calibration, keys and backups, reading the backup folder and archive list, admins and PINs, models, power and mode, feedback and the microphone, and controller unlink.

Claiming an owner on a board that already has a PIN is an admin action too.

The complete list of what stays open is [What a PIN leaves open](#what-a-pin-leaves-open). The pin-board route test keeps that list in step with the code.

Five wrong PIN tries from one device wait one minute, then 5, 15, and 60 minutes on further failed batches. The device is the address the request came from.

Another device is not locked by those tries. A device that changes its address gets a fresh set of tries; the per-admin hourly ceiling is the real bound.

Fifty wrong tries for one admin in an hour, from every device together, lock that admin for every device for an hour (`CEILING_WRONG_MAX`). The count is kept across restarts in `admins.fails.json`.

A right PIN clears that device's count. A guess while locked out is refused without checking the PIN.

An admin can reset another admin's PIN, the owner's included, and then act with it. Choose admins you trust. The decision log records who reset whose PIN. Resetting an admin's PIN revokes their live tokens. Enabling PIN protection invalidates any outstanding pre-PIN 12-word display tokens.

Copying admins and settings from another board (`POST /api/admin/v1/copy/from`) works like this:

- it fetches only from the specified private-network board address via `POST`
- it does not follow HTTP redirects
- it looks up the transfer by a one-way scrypt hash of the 12-character code and a per-transfer random salt
- it transfers the payload encrypted with AES-256-GCM keyed from that code and the same salt

The salt is sent with the request.

Only one copy code is live at a time: making a new code ends the one before it. A board on the older copy protocol is refused with "Update both boards."

A wrong lookup counts against the device that asked. Five wrong lookups from one device in a minute are refused, and fifty wrong lookups from every device together in a minute are refused for every device (`COPY_WRONG_CEILING`).

## Host

HTTP requests on both `:8788` and `:8090` must carry a `Host` header. A request without `Host` is refused. The header must name one of:

- a loopback, private, link-local, or `100.64.0.0/10` address
- a single-label name
- a name ending in `.local`, `.lan`, `.home`, `.home.arpa`, `.internal`, or `.localdomain`
- an entry in `DT_ALLOWED_HOSTS`

Any other host is refused. This blocks DNS-rebinding pages on the network.

Mutating requests must also send `Content-Type: application/json` (or `X-OCD-Player` on archive import). An `Origin` header on a mutating request (POST, PUT, PATCH, DELETE), if present, must match `Host`. A websocket handshake gets the same Host check, and the Origin check when an Origin header is present.

Every request body is capped. The default limit is 1 MiB. A `Content-Length` over the route's limit is refused at once, and a streamed body is cut off at the limit. Photo scan, guest answer-scan, archive import, and feedback have larger named limits. Archive import keeps its own 32 MiB cap.

## LED shim

The LED shim listens on HTTP `:80` and DDP UDP `4048`. The default bind is `127.0.0.1` (`WLED_BIND`). Set `WLED_BIND=0.0.0.0` in `/etc/ocd-wled-shim.conf` to open it to the LAN for a real WLED app.

Every HTTP request and websocket handshake must carry a local `Host` header. An `Origin` header on a mutating request or a websocket handshake, if present, must match `Host`. Request bodies are capped at 256 KiB.

`GET /win` changes state, as WLED does, and the Host check still applies. A `GET /win` whose `Sec-Fetch-Site` is `cross-site`, or whose `Origin` does not match `Host`, is refused.

## What a PIN leaves open

A PIN closes admin actions. These stay open on the network, including on a board with a PIN.

- **playing**: games, tournaments, throws, corrections, review, and pausing detection. A person at the board, or a device the board already trusts on the network, has to be able to play.
- **a player's own things**: roster settings, a player's groups, and both answers about sending: whether a player's games may leave the board, and whether they appear on Global.
  - A device on the network can give or change those answers for any player, as anyone standing at the board can.
  - A player can download their own archive sealed with their key. A passphrase export of that archive asks for a resident's npub where someone lives, and the PIN on a PIN board.
  - That npub is a confirmation the caller supplies, not an authenticated check.
  - The sealed file opens only with their 12 words or archive key, and those are shown only with the PIN.
  - A player can fetch their own record from the stats server.
  - Any device on the network can record, play and delete a player's callout. While that screen is open, the board also serves one small page over https on port 8789; it takes no data.
- **guest passes**: any device on the network can add a guest for up to 24 hours and end a guest's pass.
  - A household pass needs the slot's host key, or an admin with the PIN.
  - A household pass whose slot key is no longer on the board needs the PIN on a PIN board, and stays open on a board with no PIN.
  - On a board with no PIN, a household pass whose slot key is held can be ended from the screen that added it, from the member's phone, after a PIN is set, or by replacing the board's key (`POST /settings/replace-key`).
  - On a board without a PIN, any device on the network can replace that key, and that ends the pass.
  - The same tablet opened by IP instead of the board name, a second tablet, or cleared site data cannot end it.
- **camera pictures**, including the calibration views. The board screen and the camera view load them as plain images, which cannot carry the PIN.
- **camera standby**: the cameras can be sent to standby and woken.
- **caller playback**: voice and clip settings, without changing who runs the speaker.
- **the first controller link**: an unlinked board accepts the first controller.
- **one-time hints**: dismissing a one-time line, unlocking or locking an admin session, showing the 12 words for a live one-time display token, asking for the salt of a live copy, and fetching a copy with a one-time code.
- **the viewer page** (`?viewer=1`): it only shows the game and sends no changes. It is a way to show the page, not a restriction: the same device can open the board without it.
- **reads that show more than the board screen**: `GET /api/admin/v1/state` shows the owner's and admins' names, their Player IDs, who has a PIN, and the Player IDs of people who may be added as an admin.
  - The Admins pane shows the names and whether each admin has a PIN.
  - `GET /identity/status` returns a named player's full Player ID, grant id, and whether this board still holds their 12 words; the Player ID screen shows the short form.
  - `GET /guest/list` returns every pass with its full Player ID and grant id.
  - `GET /guest/pending` returns the arrived player's full Player ID and, when approval is waiting, the residents' Player IDs or the admins who have a PIN.
  - `GET /events/recent` returns the recent event ring.
  - `GET /debug` is the motion debug page.
  - `GET /perf` returns stage timings when recording is on.

The list above, and the pin-board route test, cover the changing routes. A read is named here when its answer shows more than the board screen does.

A plain backup, without the player keys, also stays open. Exporting the keys needs the PIN.

Reading `GET /backup` needs the PIN: that answer names the backup folder and the archives. `POST /backup/nudge` stays open and answers only whether the one-time line is still shown.

A device on the network can still fill the board's own history with play and corrections. A manual export does not delete a daily restore point. Plain manual archives are pruned among themselves, newest `KEEP_MANUAL_ARCHIVES` kept.

Key archives are never pruned. A new manual key export is refused when 20 key archives are already in the folder.

A manual export within a minute of the previous one of the same kind is refused: a plain export does not hold off a key export, and a key export does not hold off a plain one. Only the scheduled daily backup prunes daily archives.

## The limit of a PIN

The board speaks plain HTTP, so someone who can watch the network's traffic can read a PIN or an admin session. A board belongs on a network whose users you trust.

A PIN does not stop a device on the network from keeping the board busy. That device can still ask for pictures or send photos to scan.

A LAN device cannot make the board decode an oversized photo: a scan photo is refused from its header when it is over 50,000,000 pixels or either side is over 12,000.

The trainer and the mode switch run as the same user, `opendarts`. That user may shut the Pi down or restart it, and may enable the speaker for a login on the Pi. A bug that runs code in the trainer can use those same grants.

On a shared Pi every login account is added to the `opendarts` group, so every login account can read play data: stats with player names, feedback screenshots, and decision logs. Keys and secrets stay mode 0600.

`GET /api/control/v1/hello` is open on the network. The first call on a board that has no key yet creates the board key and writes the resident passes for people who live here.

`GET /events` allows 8 subscribers in total. One address other than loopback may hold at most 3 of those streams.

Addresses other than loopback together may hold at most 6, so two slots stay for the board itself: ocd-wled, the Pi speaker, and the board's own page. Loopback sidecars on the board itself still share the global cap.

A new player ID or import that waits for approval is parked in memory. One address may hold 2 parked requests; a further request from that address drops that address's oldest park. When 8 parks are already waiting, a new park is refused.

## A damaged admins file

If `admins.json` is there and cannot be read as an admins store, the board treats itself as protected.

A row whose PIN field is present and is not a verifier the board can check is the same damage: dropping that PIN would open a board whose only PIN cannot be read.

A row the cleaner would drop is damage too, including a row that is not an object, a missing or malformed npub, and a repeated npub. An `owner` field that is present and malformed is damage, because dropping it can change who may act. A non-list `admins` is damage.

Admin actions are refused until the reset on the Pi:

```
sudo ocd-core admin-reset --clear
```

The board still starts and plays. The damaged file is left as it is until that reset.

## 180 photos

The board fetches a 180 photo from the stats server. It follows one `https` redirect, and nothing else.

The redirect host is normalised with IDNA (UTS-46), lowercased, and one trailing dot is stripped, the same way the HTTP client will see it. A host that does not normalise cleanly to ASCII is refused.

After that, a host is refused when it is:

- a local name
- an IPv4 literal in any form `inet_aton` accepts whose reading is loopback, private, link-local, shared address space (`100.64.0.0/10`), or unspecified
- a name for which any DNS answer is a loopback, private, link-local, shared, unspecified, or IPv6 local address

A name that does not resolve is refused. The second request does not carry the board's token. The remaining limit is that a DNS answer can change between this check and the connect.

## Reporting a vulnerability

To report a vulnerability, do not open a public issue. Use a [private security advisory](https://github.com/opencoredarts/ocd/security/advisories/new) on GitHub, or write to hello@z3nlabs.net.
