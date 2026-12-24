# Changelog

The board's mode switch (`ocd-dartswitch`, port 8090). Newest first.

## 0.5.25

Removing the package also takes the switch out of the start-up.

## 0.5.24

The package and its service are now called ocd-dartswitch.

## 0.5.23

The switch page wears the new wordmark and lettering.

## 0.5.22

An update checks its permissions file before putting it in place.

## 0.5.21

A device that opens a connection and never sends its request is dropped, so it can no longer block the switch.

## 0.5.20

A board with only OCD installed starts the trainer when it boots.

## 0.5.19

Wrong PIN tries share one counter with the trainer, so a try counted on either side is never lost.

## 0.5.18

The switch page opens the trainer on the board's configured port.

## 0.5.17

The switch page cannot be framed, and it trusts the trainer only while it runs.

## 0.5.16

Type-checked switch code and a tidier switch page header.

## 0.5.15

The switch page takes the one 6px corner.

## 0.5.14

The switch reads the admins file with the trainer's reader, at the trainer's path.

## 0.5.13

Wrong PINs lock out per device, and the PIN still works while the trainer hangs.

## 0.5.12

A damaged admins file reads as PIN-protected, and a request without Host is refused.

## 0.5.11

Mode switches ask for the admin PIN when set, and camera standby works on open boards.

## 0.5.10

A capped request body and escaped error text on the switch page.

## 0.5.9

Public-release wording and the new site address.

## 0.5.8

The PIN can be typed on the switch page and in the app.

## 0.5.7

On a board with an admin PIN, POST /api/power asks the trainer for the admin.

## 0.5.6

The unit reads the board's settings file too, after the older one.

## 0.5.5

Camera standby: a sleeping trainer is healthy, POST /api/cameras, the cameras button.

## 0.5.4

The decision log is copied to the SD card before a restart or shutdown.
