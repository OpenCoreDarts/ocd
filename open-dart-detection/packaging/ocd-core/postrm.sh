#!/bin/bash
set -e
# Never leave a sudo grant behind on a machine that no longer has the package.
# The `opendarts` user and /var/lib/ocd-core are left ALONE: that data is real readings and
# the training set, and a purge is not a licence to delete it.
# ocd-core and ocd-core-offline ship the same files and replace each other. When this script
# runs for the one that left, the other may already be installed: the rule then belongs to it,
# and its source file is in place.
ROOT="${OCD_CORE_ROOT:-}"
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    [ -e "$ROOT/opt/ocd-core/sudoers" ] || rm -f "$ROOT/etc/sudoers.d/ocd-core"
fi
# The settings stay too: a token that was set by hand has no other copy, and the board id in them
# belongs to the data. But a token must not stay behind without a word.
if [ "$1" = "purge" ] && [ ! -e "$ROOT/opt/ocd-core/sudoers" ]; then
    echo "ocd-core: Your games and players stay in /var/lib/ocd-core, your settings in /etc/ocd-core/config.env."
    token_files=""
    for f in /etc/ocd-core/config.env /var/lib/ocd-core/.central-token; do
        if [ -e "$ROOT$f" ]; then token_files="$token_files $f"; fi
    done
    if [ -n "$token_files" ]; then
        echo "The server token of this board can still be in there. To delete it, with the settings: sudo rm$token_files"
    fi
fi
