"""autodarts-ctl: one verb set over two autodarts generations.

v1 is a SYSTEM unit, v2 a USER unit of whichever account installed it (checked against
autodarts 2.0.2 in containers). These run the real shell script against a fake /etc/passwd, fake
homes and a fake systemctl that records every argv — on a copy with its three constants edited,
because the shipped script deliberately takes no overrides (it runs as root via sudo).
"""
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "packaging" / "ocd-dartswitch" / "autodarts-ctl"

# The fake: `is-active` prints the state named in $STATES_DIR/<scope>, where scope is `system`
# or the -M user; every other verb exits $RC_<verb> (default 0). All calls are logged.
FAKE_SYSTEMCTL = r"""#!/bin/sh
echo "$*" >> "$LOG"
scope=system
[ "$1" = "--user" ] && { scope="${3%@}"; shift 3; }
case "$1" in
    is-active) cat "$STATES/$scope" 2>/dev/null || echo inactive ;;
    *) exit 0 ;;
esac
"""


class Rig:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        # The helper only trusts uid>=1000 accounts whose unit file they own. As ourselves that
        # means our own uid; as root (CI containers) any such uid works, since root can chown.
        self.root = os.getuid() == 0
        self.uid = 4242 if self.root else os.getuid()
        self.passwd = tmp / "passwd"
        self.passwd.write_text("root:x:0:0::/root:/bin/sh\n")
        self.unit_dir = tmp / "etc-systemd-system"
        self.unit_dir.mkdir()
        self.states = tmp / "states"
        self.states.mkdir()
        self.log = tmp / "log"
        self.log.write_text("")
        fake = tmp / "systemctl"
        fake.write_text(FAKE_SYSTEMCTL)
        fake.chmod(0o755)
        s = SCRIPT.read_text()
        for old, new in (("PASSWD=/etc/passwd", "PASSWD=%s" % self.passwd),
                         ("SYSTEMCTL=systemctl", "SYSTEMCTL=%s" % fake),
                         ('UNIT_DIRS="/etc/systemd/system /usr/lib/systemd/system /lib/systemd/system"',
                          'UNIT_DIRS="%s"' % self.unit_dir)):
            assert s.count(old) == 1, old   # the constants this test edits must still exist
            s = s.replace(old, new)
        self.script = tmp / "autodarts-ctl"
        self.script.write_text(s)

    def v1(self, state="active"):
        (self.unit_dir / "autodarts.service").write_text("[Service]\n")
        (self.states / "system").write_text(state + "\n")

    def user(self, name, uid=None, service=True, bundle=True, state="active"):
        """A login account. uid defaults to ours, so the ownership check passes on real files."""
        home = self.tmp / "home" / name
        if service:
            (home / ".config/systemd/user").mkdir(parents=True)
            (home / ".config/systemd/user/autodarts.service").write_text("[Service]\n")
        if bundle:
            (home / ".local/share/autodarts").mkdir(parents=True)
            b = home / ".local/share/autodarts/autodarts"
            b.write_text("")
            b.chmod(0o755)
        home.mkdir(parents=True, exist_ok=True)
        if self.root:
            for f in [home, *home.rglob("*")]:
                os.chown(f, self.uid, self.uid)
        with self.passwd.open("a") as f:
            f.write("%s:x:%d:%d::%s:/bin/bash\n" % (name, self.uid if uid is None else uid,
                                                   self.uid, home))
        (self.states / name).write_text(state + "\n")

    def run(self, verb):
        r = subprocess.run(["sh", str(self.script), verb], capture_output=True, text=True,
                           env={"PATH": os.environ["PATH"], "LOG": str(self.log),
                                "STATES": str(self.states)})
        calls = [l for l in self.log.read_text().splitlines() if l]
        self.log.write_text("")
        return r, calls


@pytest.fixture
def rig(tmp_path):
    if 0 < os.getuid() < 1000:
        pytest.skip("the helper only trusts uid>=1000 accounts, and we cannot chown as uid %d"
                    % os.getuid())
    return Rig(tmp_path)


def acting(calls):
    """The calls that change something — is-active probes filtered out."""
    return [c for c in calls if " is-active " not in " %s " % c]


# --- v1: exactly what ocd-dartswitch did before ---------------------------------------------------

def test_v1_start_stop_is_the_system_unit(rig):
    rig.v1()
    r, calls = rig.run("start")
    assert r.returncode == 0 and calls == ["start autodarts.service"]
    r, calls = rig.run("stop")
    assert r.returncode == 0 and acting(calls) == ["stop autodarts.service"]
    r, _ = rig.run("is-active")
    assert r.returncode == 0


def test_v1_inactive(rig):
    rig.v1(state="inactive")
    assert rig.run("is-active")[0].returncode == 1


# --- v2: the user unit, from root ---------------------------------------------------------------

def test_v2_goes_through_the_owning_users_manager(rig):
    rig.user("board")
    r, calls = rig.run("start")
    assert r.returncode == 0
    assert calls == ["--user -M board@ start --no-block autodarts.service"]
    r, calls = rig.run("stop")
    assert acting(calls) == ["--user -M board@ stop autodarts.service"]


def test_v2_activating_counts_as_holding_the_cameras(rig):
    # Type=notify: `activating` until the cameras are open. Reporting "off" then would let the
    # trainer start into a camera fight.
    rig.user("board", state="activating")
    assert rig.run("is-active")[0].returncode == 0


def test_v2_unreachable_user_manager_reads_inactive(rig):
    # no linger, nobody logged in: systemctl -M fails and prints nothing we recognise
    rig.user("board", state="")
    assert rig.run("is-active")[0].returncode == 1


def test_v2_user_is_found_whatever_it_is_called(rig):
    # the account name is whatever owns the unit
    rig.user("casey")
    _, calls = rig.run("start")
    assert calls == ["--user -M casey@ start --no-block autodarts.service"]


# --- the migration states in between ------------------------------------------------------------

def test_stop_frees_the_cameras_from_both_generations(rig):
    # a v1 unit left beside v2 would fight it; stop has to mean "cameras free"
    rig.v1()
    rig.user("board")
    _, calls = rig.run("stop")
    assert acting(calls) == ["--user -M board@ stop autodarts.service",
                             "stop autodarts.service"]


def test_start_prefers_v2_over_a_leftover_v1_unit(rig):
    rig.v1(state="inactive")
    rig.user("board")
    _, calls = rig.run("start")
    assert calls == ["--user -M board@ start --no-block autodarts.service"]


def test_start_refuses_to_guess_between_two_v2_users(rig):
    rig.user("alice")
    rig.user("bob")
    r, calls = rig.run("start")
    assert r.returncode == 2 and calls == []
    assert "alice" in r.stderr and "bob" in r.stderr


def test_v2_without_its_service_cannot_be_started_and_says_why(rig):
    rig.user("board", service=False)
    r, calls = rig.run("start")
    assert r.returncode == 2 and calls == []
    assert "Service" in r.stderr
    assert rig.run("which")[0].stdout.split("\n")[0] == "v2-no-service board"


def test_nothing_installed(rig):
    r, calls = rig.run("start")
    assert r.returncode == 2 and calls == [] and "no autodarts" in r.stderr
    assert rig.run("which")[0].stdout.strip() == "none"
    assert rig.run("is-active")[0].returncode == 1


def test_which_lists_every_board(rig):
    rig.v1()
    rig.user("board")
    rig.user("guest", service=False)
    assert rig.run("which")[0].stdout.splitlines() == [
        "v2 board", "v2-no-service guest", "v1"]


# --- what the root-run helper must never trust ------------------------------------------------

def test_system_accounts_are_ignored(rig):
    # uid < 1000 (e.g. opendarts, the caller itself) cannot plant a board for root to drive
    rig.user("opendarts", uid=120)
    assert rig.run("which")[0].stdout.strip() == "none"


def test_a_unit_file_not_owned_by_its_account_is_ignored(rig):
    # home listed for uid 1234 but the file is ours: not that account's board
    rig.user("mallory", uid=1234 if rig.uid != 1234 else 1235)
    assert rig.run("which")[0].stdout.strip() == "none"


def test_bad_verb(rig):
    r, calls = rig.run("enable")
    assert r.returncode == 2 and calls == []


def test_shipped_script_takes_no_overrides():
    # It runs as root on a caller's say-so; the only knob is the verb.
    s = SCRIPT.read_text()
    assert "AUTODARTS_CTL_" not in s
    assert "${1:-}" in s and "$2" not in s
    assert os.access(SCRIPT, os.X_OK)
