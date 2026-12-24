#!/bin/bash
set -e

# The opendarts system user is created by the ocd-core package (a hard dependency). Be defensive
# in case of an unusual install order.
if ! id opendarts >/dev/null 2>&1; then
    adduser --system --group --home /var/lib/ocd-core --no-create-home \
            --gecos "Open Darts rig" opendarts >/dev/null 2>&1 || true
fi

# The switch needs root for the eight grants in its sudoers file. Check the source first:
# a malformed file never lands in sudoers.d.
visudo -cf /opt/ocd-dartswitch/sudoers >/dev/null || {
    rm -f /etc/sudoers.d/ocd-dartswitch          # never leave a broken sudoers file behind
    echo "ocd-dartswitch: refusing to install a malformed sudoers file" >&2
    exit 1
}
install -m 0440 -o root -g root /opt/ocd-dartswitch/sudoers /etc/sudoers.d/ocd-dartswitch

systemctl daemon-reload 2>/dev/null || true

# ocd-dartswitch is the ALWAYS-ON toggle the tablet talks to: enable at boot and (re)start now so an
# upgrade runs the new code. ocd-core stays un-enabled here. A board that also has autodarts
# lands on autodarts at boot; a board with only OCD starts the trainer at boot.
systemctl enable ocd-dartswitch 2>/dev/null || true
systemctl restart ocd-dartswitch 2>/dev/null || true

ip=$(hostname -I | awk '{print $1}')
echo "ocd-dartswitch installed.  Board toggle:  http://${ip}:8090"
