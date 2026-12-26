# Build on your board

A short path for a hobby project on an Open Core Darts board: a scoreboard, a
sound, a light, a phone drill, a heatmap, or a small add-on on the board's own
screen. You need some programming. You do not need to know how the board scores.

Two ways:

- An app anywhere on your home network that listens to the board.
- An add-on installed on the board itself.

The board scores with no account and no internet. The full contracts, if this
page and the code ever disagree, are [EVENTS_API.md](EVENTS_API.md),
[BOARD_API.md](BOARD_API.md), and [CONTROL_API.md](CONTROL_API.md). The worked
add-on in the repository is `open-dart-detection/ocd-sfx`. The LED bridge is
`open-dart-detection/ocd-wled`.

## What you can build

Anything that can open a connection on your home network can follow the board.
The board sends each committed dart, with the segment, the ring, and the
position in millimetres. A few things people actually build:

- A scoreboard on a TV in another room.
- Sounds on a computer that is not the board.
- Your own lights that flash when a visit is a 180.
- A training app on your phone, for example a counter of darts in segment 20.
- A stats tool or a heatmap from the millimetre positions.
- An add-on inside the board's own screen: one checkbox under Settings, then
  your script.

There is no store and no account to apply for. A program you run yourself is
enough.

## Your first 10 minutes

The board's address is the one already in the tablet's address bar:
`http://BOARD:8788`. `BOARD` is that computer's address on your home network.
The port is 8788 unless `/etc/ocd-core/config.env` sets `DT_PORT`. The tablet app expects port 8788, so a board on another port is for browsers only.

While the board is scoring it also announces itself on the network as
`_opendarts._tcp`, port 8788, with a TXT record `api=1`. If nothing answers on
8788, the board is not in its scoring mode. Ask the person at the board to
switch it. Do not switch it yourself.

Start a game on the board first. Then open this address in a browser:

`http://BOARD:8788/events`

Throw a dart. The page is a live stream. Each dart arrives as a block of text.

A line `: hb` about every 15 seconds means the connection is still up. That
line is not a dart.

Leave the tab only while you are using it: the board accepts 8 listeners in
total, addresses other than loopback together may hold at most 6, one such
address may hold at most 3, and a forgotten tab holds one.

Or save one of the scripts below and run it. Both print one line per committed
dart. `segment` in the printout is the stream field `sector`.

The board does not send a visit total, so the script adds the face values
itself: `S` is the number, `D` is twice, `T` is three times, `25` is 25,
`BULL` is 50, `MISS` is 0. It starts that sum again when `throw_in_visit` is
1.

`visit_band` prints `absent` when the field is missing (this dart did not
close the visit, or the board does not send it), and `null` when the board
says there is no band.

Python. Save this as `listen.py`, then run it:

```bash
python3 listen.py http://BOARD:8788
```

```python
import json, sys, urllib.request

def points(score):
    if score == "BULL":
        return 50
    if score == "25":
        return 25
    if score and score[:1] in "SDT" and score[1:].isdigit():
        n = int(score[1:])
        if score[:1] == "T":
            return n * 3
        if score[:1] == "D":
            return n * 2
        return n
    return 0

def main():
    if len(sys.argv) == 1:
        sys.stderr.write("usage: python3 listen.py http://BOARD:8788\n")
        return 2
    base = sys.argv[1]
    while base.endswith("/"):
        base = base[:-1]
    visit = 0
    req = urllib.request.Request(base + "/events", headers={"Accept": "text/event-stream"})
    with urllib.request.urlopen(req) as resp:
        data = ""
        for raw in resp:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("data:"):
                data = line[5:].lstrip()
                continue
            if line != "" or data == "":
                continue
            env = json.loads(data)
            data = ""
            if env.get("type") != "throw":
                continue
            body = env.get("data") or {}
            if body.get("throw_in_visit") == 1:
                visit = 0
            visit += points(str(body.get("score") or ""))
            if "visit_band" not in body:
                band = "absent"
            elif body.get("visit_band") is None:
                band = "null"
            else:
                band = body.get("visit_band")
            print(
                "score=%s segment=%s ring=%s x_mm=%s y_mm=%s visit_total=%s visit_band=%s"
                % (
                    body.get("score"),
                    body.get("sector"),
                    body.get("ring"),
                    body.get("x_mm"),
                    body.get("y_mm"),
                    visit,
                    band,
                ),
                flush=True,
            )
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
```

JavaScript. Save as `listen.mjs`. Needs Node 18 or newer. Run
`node listen.mjs http://BOARD:8788`.

```javascript
function points(score) {
  if (score === "BULL") return 50;
  if (score === "25") return 25;
  if (score && "SDT".includes(score.slice(0, 1)) && /^\d+$/.test(score.slice(1))) {
    var n = Number(score.slice(1));
    if (score.slice(0, 1) === "T") return n * 3;
    if (score.slice(0, 1) === "D") return n * 2;
    return n;
  }
  return 0;
}

if (!process.argv[2]) {
  process.stderr.write("usage: node listen.mjs http://BOARD:8788\n");
  process.exit(2);
}
var base = process.argv[2];
while (base.endsWith("/")) base = base.slice(0, -1);
var visit = 0;
var res = await fetch(base + "/events", { headers: { Accept: "text/event-stream" } });
if (!res.ok || !res.body) {
  process.stderr.write("events " + res.status + "\n");
  process.exit(1);
}
var reader = res.body.getReader();
var dec = new TextDecoder();
var buf = "";
for (;;) {
  var chunk = await reader.read();
  if (chunk.done) break;
  buf += dec.decode(chunk.value, { stream: true });
  var cut = buf.indexOf("\n\n");
  while (cut !== -1) {
    var frame = buf.slice(0, cut);
    buf = buf.slice(cut + 2);
    var data = "";
    for (var line of frame.split("\n")) {
      line = line.replace(/\r$/, "");
      if (line.startsWith("data:")) data = line.slice(5).replace(/^\s+/, "");
    }
    if (data) {
      var env = JSON.parse(data);
      if (env.type === "throw") {
        var body = env.data || {};
        if (body.throw_in_visit === 1) visit = 0;
        visit += points(body.score);
        var band = "absent";
        if (Object.prototype.hasOwnProperty.call(body, "visit_band")) {
          band = body.visit_band === null ? "null" : String(body.visit_band);
        }
        process.stdout.write(
          "score=" + body.score
          + " segment=" + body.sector
          + " ring=" + body.ring
          + " x_mm=" + body.x_mm
          + " y_mm=" + body.y_mm
          + " visit_total=" + visit
          + " visit_band=" + band
          + "\n"
        );
      }
    }
    cut = buf.indexOf("\n\n");
  }
}
```

Throw one dart. A triple 20 as the first dart of a visit looks like this
(the two millimetre numbers are wherever it landed):

`score=T20 segment=20 ring=triple x_mm=... y_mm=... visit_total=60 visit_band=absent`

## The events you get

`GET /events` is Server-Sent Events. It is read-only and needs no token. Each
event is one frame:

```text
id: EPOCH-N
data: {"id": N, "v": 1, "type": "throw", "ts": 0, "data": {}}
```

`v` stays 1. New fields may appear; ignore a type or a field you do not know.

The first connection is live only: you do not get history. Send the header
`Last-Event-ID` with the last id you applied to resume. The board keeps the
last 256 events for that.

If that id is not one this run can resume from, you get one `bus_reset` and no
`id:` line. `data.reason` is `restart` when the id has no hyphen or the part
before the last hyphen is not this run, and `stale_id` when the number after
it cannot be read or is outside the last 256.

A listener past the cap gets HTTP 503 and `{"detail": "subscriber cap
reached"}`. The board allows 8 listeners in total. Addresses other than
loopback together may hold at most 6, and one such address may hold at most 3.

More than 60 seconds of silence means the connection is dead: reconnect.

`GET /events/recent` returns `{"epoch", "events"}`. `GET /status` is a safe
snapshot. Do not call `GET /poll`. That route is the board screen's own tick.
When the board is not running its decision worker, the tick runs a scoring
step.

Count `throw`. That is one committed dart. Do not also add `dart_landed`: it
is an early preview, a correction can drop it, and it has no `x_mm` or `y_mm`.
A dart typed in after the fact can have a `throw` and no `dart_landed`.

| type | when | fields worth reading |
| --- | --- | --- |
| `throw` | the dart is committed | `score`, `sector`, `ring`, `x_mm`, `y_mm`, `throw_in_visit`, `outcome`, `player`, `player_color`. `visit_band` only when this dart closes the visit |
| `dart_landed` | a preview, which can still change | `score`, `sector`, `ring`, `outcome`. No position |
| `game_start` | a new game | `mode`, `player`, `players`, `player_color`. The opening thrower is here. No `turn` follows |
| `turn` | the next thrower changed | `player`, `player_color`. `remote` true means the next dart is on the other board |
| `bust` | the visit bust | the game's own payload. `visit_band` is null |
| `leg_complete` | a leg ended | the game's own payload. A checkout's `visit_band` is null |
| `game_over` | the game ended | the game's own payload |
| `takeout` | the board was cleared | `reason` |
| `visit_edited` | the player changed the darts on the card | `action`, `held`. Replace your copy of this visit with `held` |
| `motion_start`, `impact` | something moved, or an impact settled | cosmetic. No player. Do not score from these |

- `score` is a string such as `T20`, `D16`, `S5`, `25`, `BULL`, or `MISS`.
- `sector` is the segment number, 1 to 20, or null when the board has no
  position (a bounce).
- `ring` is `single`, `double`, `triple`, `bull`, `25`, or `miss`.
- `throw_in_visit` starts at 1 and can be higher than 3.
- `outcome` is `bounce`, `miss`, `bust`, `hit_target`, or `scored`.
- `player` is who threw, before the dart counted.
- `player_color` is `#rrggbb` on play events.

`visit_band` is `180` for exactly 180, `140` for 140 to 179, and `100` for 100
to 139, and only on a complete three-dart visit in a points game.

A bust is null. A checkout is null even if the darts add to 180. Marks,
target, and lives games (cricket and the like) send null on the closing dart,
so three triple 20s there are not a 180.

A missing `visit_band` means this event did not close the visit, or the board
is old enough that it does not send the field. `null` means this board says
there is no band. `visit_edited` always includes the field, including `null`
for a short visit or a clear.

Celebrate a bust, a leg, or a game from `bust`, `leg_complete`, or
`game_over`, not also from the `throw`.

The vocabulary is longer than this table (`call`, `visit_full`, and the
party-game moments). The full list is [EVENTS_API.md](EVENTS_API.md).

## What you can control

Reading needs no token.

| Read | What it is |
| --- | --- |
| `GET /events` | the live stream |
| `GET /events/recent` | the last events still in memory |
| `GET /status` | a snapshot of the session |
| `GET /games` | the mode ids you can start |
| `GET /board-geometry` | the board drawing |
| `GET /game/resumable` | whether a game can be resumed |
| `GET /api/control/v1/hello` | name, version, whether a controller is linked. Never a token |

These change the live game. They are open on the home network, they do not
check a token, and a control link does not lock them. Call one only when the
player expects your app to drive the board.

Every POST, PUT, PATCH and DELETE to the board must send Content-Type: application/json, also when there is no body (send {}). The board refuses other requests with 415. This stops a web page on the same network from pressing the board's buttons.

| Change | What it does |
| --- | --- |
| `POST /game/new`, `POST /game/resume`, `POST /game/abandon` | start, resume, or drop a game |
| `POST /throw` | commit a dart at a board position, in millimetres |
| `POST /detect` | ask the board to look for a dart now |
| `POST /visit/new`, `POST /visit/resume`, `POST /visit/commit` | visit lifecycle |
| `POST /correct` | revise the last committed dart |
| `POST /review/correct`, `/review/remove`, `/review/bounce`, `/review/add`, `/review/clear`, `/review/missed` | change the darts held on the card |

Control v1 is discovery and consent. It does not start a game, send a dart, or
take a turn. Those are not in this version.

| Control | Auth | Result |
| --- | --- | --- |
| `POST /api/control/v1/link` with `controller_name` and `controller_kind` | none on an unlinked board | `{token}`. The board stores only a hash, so this is the only time you see that token. 409 `{"detail": "linked"}` if it is already linked and you did not send the current token. Sending the current token hands the link over and returns a new one |
| `GET /api/control/v1/whoami` | `Authorization: Bearer TOKEN` | the link, or 401 |
| `POST /api/control/v1/unlink` | the bearer token, or no header | drops the link. No header is the Settings **Unlink** button. On a PIN board that tap needs an admin token. A wrong token leaves the link in place. The linked controller can still unlink itself with its token |

One controller at a time. Settings shows **Controlled by:** and the name.

Not yours, and not stable:

- `GET /poll`
- `/calibrate`, `/camera`, `/identity`, `/roster`, `/settings`, `/models`,
  `/tournament`, `/stats`, `/debug`, `/feedback`, `/undo`

Any device that can reach port 8788 can call the play routes above.

On a board with no PIN it can also call `POST /identity/backup` and `POST
/identity/backup/show` while the board still holds the 12 words, and `POST
/identity/archive/key` for as long as that player's key file exists. Those
calls return the words and the archive key.

`approver`, where a route asks for one, is an npub compared as a string. A
refusal that the caller is not a resident includes the resident list.

A board PIN applies only after one is set. It is 4 to 6 digits. Five wrong
tries wait one minute, escalating to 5, 15, and 60 minutes on repeated failed
batches, persisted across restarts in `admins.fails.json` (a right PIN clears
the count).

Setting a board PIN closes `POST /identity/backup` and `POST
/identity/archive/key`: they then need a live admin token. `POST
/identity/backup/show` still answers a live one-time display token from the
ask; a token minted before the PIN was set is refused.

The concern is a casual tap from a device already on the home network.

The full route tiers are [BOARD_API.md](BOARD_API.md). The link rules are
[CONTROL_API.md](CONTROL_API.md).

## Your first add-on

An add-on on the board is a Python package. The board calls `register(app,
ctx, pipe)` from the entry-point group `ocd_core.plugins`. Return `False` to
stay off. Any other return means loaded.

If `register` raises, the board logs one line and still starts. `register`
must return without waiting on the network.

Do not import trainer internals. The board does not check imports, and
trainer.pipeline is off limits.

The sound add-on, `open-dart-detection/ocd-sfx`, is the worked example.

| File | What it does |
| --- | --- |
| `ocd_sfx/__init__.py` | `register`. Serves the script and the sounds at `/plugins/sfx/`. If `ctx.ui_extensions` is a list, appends one checkbox, id `sfx`, label `Sound effects`, script `/plugins/sfx/widget.js`. `default_enabled` is true only when `DT_SFX_DEFAULT` is `1`, `true`, `yes`, or `on`. Anything else, including a typo, is off. Returns `True` |
| `ocd_sfx/widget.js` | The script on the board's screen. If `window.__OCD_EXT__.onEvent` is missing, it does nothing and does not open its own stream. It listens with `onEvent`, and `ocd:ext-toggle` for id `sfx` starts and stops playback |
| `ocd_sfx/cues.js` | Chooses the sound from the event: `outcome`, `visit_band`, and whether the visit closed |
| `ocd-sfx/packaging/nfpm.yaml` | Installs the package under `/opt/ocd-core/plugins` and declares the `ocd-core` release it needs |
| `ocd-sfx/packaging/postinst.sh` | Restarts the board only when it is idle. A live game keeps running |

The package's code is MIT OR Apache-2.0. The sound files are CC0. Your own
add-on can use any licence.

A minimal add-on is the same shape. `default_enabled` has to be false: if you
omit it, the checkbox starts on.

```python
from pathlib import Path

from fastapi.responses import FileResponse

HERE = Path(__file__).resolve().parent


def register(app, ctx, pipe):
    @app.get("/plugins/mine/widget.js")
    def widget_js():
        return FileResponse(str(HERE / "widget.js"), media_type="application/javascript")

    exts = getattr(ctx, "ui_extensions", None)
    if isinstance(exts, list):
        exts.append({
            "id": "mine",
            "label": "My add-on",
            "script": "/plugins/mine/widget.js",
            "default_enabled": False,
        })
    return True
```

`id` is 1 to 64 characters: letters, digits, underscore, dash. `script` has to
be a same-origin path under `/plugins/`, with no `..`. Settings → Add-ons
draws one checkbox per add-on, and the section stays hidden until one is
registered. A page that is showing a hosted match loads no add-on.

On that screen the board already holds the one event stream. Use it. A second
connection spends one of the eight listener slots.

```javascript
(function () {
  if (!window.__OCD_EXT__ || typeof window.__OCD_EXT__.onEvent !== "function") return;
  var stop = null;
  function listen() {
    if (stop) return;
    stop = window.__OCD_EXT__.onEvent(function (env) {
      if (!env || env.type !== "throw") return;
      var data = env.data || {};
      console.log(data.score, data.sector, data.ring);
    });
  }
  function quiet() {
    if (!stop) return;
    stop();
    stop = null;
  }
  window.addEventListener("ocd:ext-toggle", function (ev) {
    var detail = ev.detail || {};
    if (detail.id !== "mine") return;
    if (detail.enabled) listen();
    else quiet();
  });
  if (window.__OCD_EXT__.isEnabled("mine")) listen();
})();
```

The envelope is the same object as on the stream: `type`, `ts`, `id`, `v`,
`data`. `onEvent` returns a function that unsubscribes.

The page passes events on only when at least one add-on is registered. Turning
the checkbox off fires `ocd:ext-toggle` with `{id, enabled}` and does not
remove the script, so the script stops itself. Turning it back on does not run
the script a second time.

If `__OCD_EXT__` is missing, do nothing. An app on another computer is the one
that opens `http://BOARD:8788/events` itself.

### Try it before you package it

The service can import a package directory placed at `/opt/ocd-core/plugins`.
Put yours there, then add one line to `/etc/ocd-core/config.env`.

This list is for an add-on that is not already installed as a package. An
installed package is found from its entry point. Leave the line off once the
package is installed, or the board will register it twice.

The sound add-on, while you are trying an unpackaged copy:

```text
DT_PLUGINS=sfx=ocd_sfx:register
```

The minimal add-on above:

```text
DT_PLUGINS=mine=my_addon:register
```

The form is `name=module:function`, or `module:function` (the function then
defaults to `register`). Several specs are separated by commas.

Then restart the board software. Not over a live game:

```bash
sudo systemctl try-restart ocd-core
```

Turn one add-on off without removing it by setting `DT_PLUGIN_SFX=0` (or
`DT_PLUGIN_MINE=0`).

The name is the entry-point name, uppercased. A dash becomes an underscore,
and only the part before the first dot is used. `0`, `false`, `off`, and `no`
all mean off.

### Package it

An installed package ships an entry-point file:

```text
[ocd_core.plugins]
mine = my_addon:register
```

`ocd-sfx` is that package, built from `open-dart-detection/ocd-sfx/packaging`.
This puts it on a board that already has `ocd-core`:

```bash
sudo apt install ocd-sfx
```

The board scores the same without it. Players turn it on under
Settings → Add-ons.

## Build it with an AI assistant

Copy this whole block into an assistant, then replace the last line with what
you want. The block is the board's contract. An assistant that invents a route
or a field is wrong.

Three ideas, if you want one to start from:

- A TV scoreboard on another computer that shows each dart as it lands and flashes when visit_band is 180.
- A phone page that counts how many darts in this session land in segment 20.
- An add-on on the board screen, one Settings checkbox, that keeps the last twenty dart positions and draws them on a small board.

```text
You are helping a hobby developer build on an Open Core Darts board.

The board scores darts on its own computer and shows them at http://BOARD:8788. The port is 8788 unless the board's config sets DT_PORT. No account is required. Playing works with no internet. Do not invent routes, event types, or fields. If you are not sure, say so.

There are two ways to build. An app on any computer or phone on the same home network opens its own event stream. An add-on installed on the board can serve pages at /plugins/NAME/ and, when it should appear on the board's own screen, one checkbox under Settings, Add-ons.

Event stream. GET http://BOARD:8788/events is Server-Sent Events. It is read-only and needs no token. Each event is one frame: a line "id: EPOCH-N", then a line "data: JSON", then a blank line. A heartbeat is a comment line ": hb" about every 15 seconds. A comment is not an event. The JSON object has id, v, type, ts, and data. v is 1. ts is seconds. data is an object. Ignore types and fields you do not know. The first connection is live only. You do not receive history. To resume, send the header Last-Event-ID with the last id you applied. If that id is not one this run can resume from, you get one event of type bus_reset and no id line. data.reason is restart when the id has no hyphen or the part before the last hyphen is not this run, and stale_id when the number after it cannot be read or is outside the last 256. The board keeps the last 256 events for that resume. GET /events allows 8 subscribers in total. One address other than loopback may hold at most 3 of those streams. Addresses other than loopback together may hold at most 6, so two slots stay for the board itself. A listener past the cap gets HTTP 503 and {"detail": "subscriber cap reached"}. Treat more than 60 seconds of silence as a dead connection and reconnect. GET http://BOARD:8788/events/recent returns an object with epoch and events. GET http://BOARD:8788/status is a safe snapshot. Never call GET /poll. That route is the board screen's own tick, and without the board's decision worker it runs a scoring step.

The dart you count. Count type throw. That is one committed dart. Do not also add type dart_landed. dart_landed is an early preview, it can be corrected or dropped, and it has no x_mm or y_mm. A dart entered after the fact can have a throw and no dart_landed. data.score is a string such as T20, D16, S5, 25, BULL, or MISS. data.sector is the segment number, 1 to 20, or null when the board has no position (a bounce). The field name is sector. data.ring is single, double, triple, bull, 25, or miss. data.x_mm and data.y_mm are millimetres on the board, or null when there is no position. data.throw_in_visit starts at 1 for the first dart of a visit and can be higher than 3. data.outcome is bounce, miss, bust, hit_target, or scored. data.player is who threw the dart, before the dart was applied. data.player_color is a #rrggbb colour and is present on play events. The board does not send a visit total. Add the face values of throw events yourself. S is the number, D is twice, T is three times, 25 is 25, BULL is 50, MISS is 0. Reset that sum when throw_in_visit is 1. data.visit_band is on the closing dart's throw, on bust, on a checkout (leg_complete, game_over when that payload has won or finish, and round_complete when made is true), and on every visit_edited. It is absent on an earlier dart of a visit that is still open. A missing field can also mean an older board that does not send it. null means this board says there is no band. On visit_edited the field is always present, including null for a short visit or a clear. The value 180 means exactly 180. 140 means 140 to 179. 100 means 100 to 139. A bust is null. A checkout is null even when the darts add to 180. Marks, target, and lives games send null on the closing dart.

Other events. game_start is a new game. The opening thrower is on this event. No turn event follows it. turn means the next thrower changed. data.remote true means the next dart is on the other board. bust, leg_complete, and game_over mean the visit or the game ended. Celebrate from these, not also from the throw. takeout means the board was cleared. visit_edited means the player changed the darts held on the card. Replace what you stored for this visit with data.held. motion_start and impact are cosmetic. They carry no player. Do not score from them.

What you may call. Reading needs no token: GET /events, GET /events/recent, GET /status, GET /games, GET /board-geometry, GET /game/resumable. These change the live game and are open on the home network with no token: POST /throw, POST /detect, POST /visit/new, POST /visit/resume, POST /visit/commit, POST /game/new, POST /game/resume, POST /game/abandon, POST /correct, and POST /review/correct, /review/remove, /review/bounce, /review/add, /review/clear, /review/missed. Call a route that changes the game only when the player expects the app to drive the board. Do not call /calibrate, /camera, /identity, /roster, /settings, /models, /tournament, /stats, /debug, /feedback, or /undo. Those belong to the board's own screen and can change. On a board with no PIN, any device on the home network can ask POST /identity/backup and POST /identity/backup/show for the 12 words while the board still holds them, and POST /identity/archive/key for the archive key while that file exists. Setting a board PIN closes POST /identity/backup and POST /identity/archive/key: they then need a live admin token. POST /identity/backup/show still answers a live one-time display token from the ask; a token minted before the PIN was set is refused. Every POST, PUT, PATCH and DELETE to the board must send Content-Type: application/json, also when there is no body (send {}). The board refuses other requests with 415. This stops a web page on the same network from pressing the board's buttons.

Control. Control v1 is discovery and consent. It does not start a game, send a dart, or take a turn. GET /api/control/v1/hello needs no token and never returns a token. POST /api/control/v1/link with controller_name and controller_kind returns {token}. The board keeps only a hash, so this is the only time that token is shown. If the board is already linked and you did not send the current token, the answer is 409 and detail is linked. Sending the current token hands the link over and returns a new token. GET /api/control/v1/whoami needs Authorization: Bearer TOKEN, or it answers 401. POST /api/control/v1/unlink with that token drops the link. With no Authorization header it also drops the link, which is the board's Settings Unlink; on a PIN board that tap needs an admin token. A wrong token leaves the link in place. The linked controller can still unlink itself with its token. A link does not lock the play routes, and those routes do not check this token. One controller at a time. The board announces _opendarts._tcp on port 8788 with TXT api=1 while it is scoring. If nothing answers on 8788, ask the player to switch the board to its scoring mode. Do not switch it yourself.

An add-on on the board. The entry-point group is ocd_core.plugins. The function is register(app, ctx, pipe). Return False to stay off. Any other return means loaded. If register raises, the board still starts. For a test, add one line to /etc/ocd-core/config.env, DT_PLUGINS=mine=my_addon:register, and do not also install the same add-on as a package or it registers twice. The service can import a package placed at /opt/ocd-core/plugins. Turn one plugin off with DT_PLUGIN_MINE=0 (also false, off, or no). The name is uppercased, a dash becomes an underscore, and only the part before the first dot is used. Serve files only under /plugins/NAME/ on the board's own origin. A script path has to match /plugins/ plus letters, digits, underscore, dot, slash, or dash, and must not contain two dots in a row. To show a checkbox, if ctx.ui_extensions is a list, append an object with id, label, script, and default_enabled set to false. id is 1 to 64 of letters, digits, underscore, or dash. If you omit default_enabled, the checkbox starts on. Settings, Add-ons draws one checkbox per add-on, and the section stays hidden until one is registered. A hosted match page loads no add-on. On the board's screen, read events with window.__OCD_EXT__.onEvent. The envelope is the same object as on the stream: type, ts, id, v, and data. onEvent returns a function that unsubscribes. If __OCD_EXT__ or onEvent is missing, do nothing. Do not open EventSource on that page. The page passes events on only when at least one add-on is registered. Turning the checkbox off fires the window event ocd:ext-toggle with id and enabled, and does not remove the script, so stop your own work. Turning it back on does not run the script a second time. register must return without waiting on the network. Do not import trainer internals. The board does not check imports, and trainer.pipeline is off limits. Catch your own errors. Stay quiet while you are off. Work with no internet and no account.

The board's code is MIT OR Apache-2.0. Auto-scoring weights are under the model licence: household DIY is free, and so are amateur clubs and free-play venues on up to two boards with no fee for automated scoring. A commercial venue with three or more boards, a kit preinstall, or pay-to-play needs an agreement. Your add-on can use any licence.

Full references, in the public repository https://github.com/opencoredarts/ocd : open-dart-detection/docs/EVENTS_API.md, open-dart-detection/docs/BOARD_API.md, open-dart-detection/docs/CONTROL_API.md, and the worked add-on open-dart-detection/ocd-sfx.

PASTE YOUR IDEA HERE
```

## Rules and good manners

- Do not slow the board. `register` returns immediately. Do not do heavy work
  on the request that serves the game. On the board's screen, do not open a
  second event stream.
- Default off. A player turns your add-on on. Omitting `default_enabled`
  starts it on, so set it to false.
- Offline first. The board plays with no internet and no account. Your add-on
  should too.
- A listener that throws is kept off the board's page when the error mentions
  `/plugins/`, but catch your own errors anyway.
- Eight listeners in total. Addresses other than loopback together may hold at
  most 6, and one such address may hold at most 3. A debug tab left on
  `/events` holds a slot. A listener past the cap is refused.
- One linked controller. Unlink is the player's button in Settings.
- The board (`ocd-core`) is MIT OR Apache-2.0. Your add-on can be any
  licence you choose.

Stuck, or built something you like? You are welcome in the project's Discussions at
<https://github.com/opencoredarts/ocd>. Ask a question, or show what you made if you
want to. Your add-on is yours: keep it to yourself, share it anywhere, or put it in
your own repository.
