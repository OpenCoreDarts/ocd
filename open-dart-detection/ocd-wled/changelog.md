# Changelog

## 0.2.7 — 2026-12-28

After an update or a restart, a strip with separate zones finds them even when the program that drives the strip needs a few seconds longer to start. Before, the whole strip could light up as one zone.

## 0.2.6 — 2026-12-27

The strip goes dark ten minutes after a game, and as soon as the board is switched off between games. It comes back on when somebody plays. `IDLE_OFF_MIN` in `/etc/ocd-wled.conf` sets another time; `0` keeps the light on. It needs a board on 26.12.13 or newer; with an older one the light stays on as before.

## 0.2.5 — 2026-12-24

Removing the package leaves nothing behind at the next start of the machine, on Ubuntu too. The lights work the same.

## 0.2.4 — 2026-12-23

The bridge follows the board's service, `ocd-core`, and takes its libraries from `ocd-core-deps`. Installing no longer copies settings from a copy of the lights that was set up by hand. The lights work the same.

## 0.2.3 — 2026-12-23

The README says which two setup lines need `sudo`. The lights work the same.

## 0.2.2 — 2026-12-23

Credits FastLED and Adafruit for two pieces of the light effects. The effects look the same.

## 0.2.1 — 2026-12-22

The LED control address `/win` no longer answers a web page from another site. WLED apps work as before.

## 0.2.0 — 2026-12-21

A board whose LED strip hangs on the Pi itself can light it from this package: the new
`ocd-wled-shim` service (off until you switch it on) answers like a WLED controller and drives
the strip over SPI. It listens only on the Pi itself unless you open it to your network in `/etc/ocd-wled-shim.conf`. Boards with a real WLED or GLEDOPTO controller need nothing new.

## 0.1.2 — 2026-12-21

Installing or updating the bridge starts it only when the board's trainer is running.

## 0.1.1 — 2026-12-21

The LED bridge runs as the board's own service user instead of root, with a sandbox.

## 0.1.0 — 2026-12-20

First packaged release: the LED bridge installs and updates with apt.
