# ocd-dartswitch

The always-on mode switch. A board runs autodarts or ocd-core, never both:
they share the three USB cameras. This service flips between them and serves a
one-tap page on `:8090`.

It runs as `opendarts`. Root is only the verbs in `/etc/sudoers.d/ocd-dartswitch`.
The trainer runs as the same user and can use those verbs too.

On a board with only OCD installed, ocd-dartswitch starts the trainer when the
switch itself starts and neither detector is running. A board that has
autodarts still boots to autodarts. Set `DT_SWITCH_START_TRAINER_WHEN_ALONE=0`
in `/etc/ocd-core/config.env` to leave an OCD-only board off until someone
taps Trainer. The default is on.

## Install

```bash
sudo apt install ocd-core ocd-dartswitch
```

## Page

Open `http://<board-ip>:8090`. The page reads and writes the API below.

## API

Every request needs a `Host` header the board accepts. Mutating requests send
`Content-Type: application/json`. On a board with a PIN, mode and power ask for
an admin PIN.

| Method | Path | Body | What it does |
|---|---|---|---|
| `GET` | `/api/mode` | | Current mode, whether that side is healthy, and detail. |
| `POST` | `/api/mode` | `{"mode":"trainer"}` or `"autodarts"` or `"off"` | Switch. A PIN board also sends `"pin"`. |
| `POST` | `/api/cameras` | `{"state":"asleep"}` or `{"state":"on"}` | Trainer cameras on or standby. No PIN. |
| `POST` | `/api/power` | `{"action":"shutdown"}` or `"restart"` | Shut the Pi down or restart it. A PIN board also sends `"pin"`. |

`GET /api/power` is not a route.

## Tests

```bash
cd open-dart-detection
python3 -m pytest ocd_dartswitch/tests -q
```
