#!/bin/bash
set -e
# ocd-core and ocd-core-offline replace each other. dpkg calls that `remove in-favour <package>`,
# but the board stays installed, so it is handled like an update. apt removes the one with a plain
# `remove` before it installs the other: see the note below.
if [ "${2:-}" = "in-favour" ]; then set -- upgrade; fi
# Record that it was RUNNING, so postinst can bring it back. Without this an `apt upgrade` leaves a
# board stopped mid-session. postinst's own is-active check cannot work: this script stops the
# unit right here, so by the time postinst asks, it is always inactive. Not on remove: a later
# install would find the note and start a board nobody asked to start.
if [ "$1" != "remove" ] && systemctl is-active --quiet ocd-core 2>/dev/null; then
    mkdir -p /run/ocd-core && touch /run/ocd-core/was-running
fi
# postinst switches the daily backup on. An owner who switched it off keeps it off.
if [ "$1" != "remove" ] && [ "$(systemctl is-enabled ocd-core-backup.timer 2>/dev/null)" = "disabled" ]; then
    mkdir -p /run/ocd-core && touch /run/ocd-core/backup-timer-off
fi
# What a remove switches off, for the postinst of the other build. The same package installed
# again does not use it, and neither does one that comes much later.
if [ "$1" = "remove" ]; then
    {
        echo "package ${DPKG_MAINTSCRIPT_PACKAGE:-ocd-core}"
        if systemctl is-active --quiet ocd-core 2>/dev/null; then echo "running"; fi
        for unit in ocd-core.service ocd-core-autoupdate.timer ocd-core-backup.timer; do
            if systemctl is-enabled --quiet "$unit" 2>/dev/null; then echo "$unit"; fi
        done
        if command -v loginctl >/dev/null 2>&1; then
            loginctl list-users --no-legend 2>/dev/null | while read -r _ user _; do
                [ -n "$user" ] || continue
                if systemctl --user -M "$user@" is-enabled --quiet ocd-core-caller.service 2>/dev/null; then
                    echo "caller $user"
                fi
            done
        fi
    } > /run/ocd-core-removed || true
fi
systemctl stop ocd-core 2>/dev/null || true
# Whether the board starts at boot and whether it updates itself is the owner's choice, so only a
# remove takes that back. The backup timer is enabled by postinst; stopping it on an upgrade would
# only race a daily run that no-ops until a folder is set.
if [ "$1" = "remove" ]; then
    rm -f /run/ocd-core/was-running /run/ocd-core/backup-timer-off
    systemctl disable ocd-core 2>/dev/null || true
    systemctl disable --now ocd-core-autoupdate.timer 2>/dev/null || true
    systemctl disable --now ocd-core-backup.timer 2>/dev/null || true
    # Restart=always would respawn a unit whose files are gone. Not on upgrade:
    # postinst try-restart is what loads the new code, and only if it was active.
    if command -v loginctl >/dev/null 2>&1; then
        loginctl list-users --no-legend 2>/dev/null | while read -r _ user _; do
            [ -n "$user" ] || continue
            systemctl --user -M "$user@" disable --now ocd-core-caller.service 2>/dev/null || true
        done
    fi
fi
