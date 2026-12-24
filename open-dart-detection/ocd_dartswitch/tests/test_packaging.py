"""Packaging guards for the standalone ocd-dartswitch deb. Cheap greps that catch the ways this feature
can silently break a non-technical user's board:

  1. the switch service is what the tablet talks to — it MUST be enabled at boot (always on), while
     the trainer must still NEVER be enabled (a reboot must land on autodarts);
  2. the switch runs as the unprivileged opendarts user, so its OWN sudoers MUST grant exactly the
     verbs it needs (autodarts-ctl start/stop/is-active/which + start/stop ocd-core) — no more (no blanket sudo),
     no less (or the toggle 500s);
  3. it is a SEPARATE deb that depends on ocd-core and installs its code under /opt/ocd-dartswitch.
"""
import os
import re
import subprocess
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[2] / "packaging" / "ocd-dartswitch"


def _read(name):
    return (PKG / name).read_text()


def test_unit_runs_the_switch_as_opendarts_always_on():
    unit = _read("ocd-dartswitch.service")
    assert "User=opendarts" in unit
    assert "ocd_dartswitch.switch" in unit                 # python3 -m ocd_dartswitch.switch
    assert "WorkingDirectory=/opt/ocd-dartswitch" in unit
    assert "Restart=always" in unit                     # it must never stay down
    assert "WantedBy=multi-user.target" in unit


def _env_files(unit: str) -> list[str]:
    return [l.split("=", 1)[1] for l in unit.splitlines() if l.startswith("EnvironmentFile=")]


def test_unit_reads_the_board_settings_file():
    """A DT_PORT (or DT_SWITCH_*) set in /etc/ocd-core/config.env must reach the switch, or it
    health-checks the default port and reports a running trainer as failed. The board software's
    own unit reads the same one file, so both see the same values."""
    want = ["-/etc/ocd-core/config.env"]
    assert _env_files(_read("ocd-dartswitch.service")) == want
    trainer = (PKG.parent / "ocd-core" / "ocd-core.service").read_text()
    assert _env_files(trainer) == want


def test_sudoers_grants_exactly_the_needed_verbs():
    s = _read("sudoers")
    grant = next(l for l in s.splitlines() if l.startswith("opendarts "))
    cmds = [c.strip() for c in grant.split("NOPASSWD:", 1)[1].split(",")]
    ctl = "/usr/lib/ocd-dartswitch/autodarts-ctl"
    assert sorted(cmds) == sorted([
        ctl + " start", ctl + " stop", ctl + " is-active", ctl + " which",
        "/usr/bin/systemctl start ocd-core", "/usr/bin/systemctl stop ocd-core",
        "/usr/bin/systemctl poweroff", "/usr/bin/systemctl reboot",      # the tablet's power buttons
    ])
    # autodarts is never named as a unit: v2 is a user unit `systemctl autodarts` cannot see
    assert "systemctl start autodarts" not in s and "systemctl stop autodarts" not in s


def test_every_sudo_command_the_switch_runs_is_granted_and_nothing_else(monkeypatch):
    """A grant that differs from the command line by one word makes sudo ask for a password,
    and the switch then fails without saying why."""
    from types import SimpleNamespace

    from ocd_dartswitch import switch
    ran = []

    def fake_run(argv, **_kw):
        ran.append(list(argv))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(switch.subprocess, "run", fake_run)
    for target in switch.ALLOWED_TARGETS:
        ran.extend(switch.switch_commands(target))
    ran.extend(switch.POWER_COMMANDS.values())
    switch._is_active("autodarts")
    switch._which()
    switch._is_active("ocd-core")
    switch._trainer_up_for()

    def as_sudo_sees_it(argv):
        words = [w for w in argv[1:] if w != "-n"]
        if words[0] == "systemctl":            # sudo finds a bare name on its own secure path
            words[0] = "/usr/bin/systemctl"
        return " ".join(words)

    with_sudo = {as_sudo_sees_it(a) for a in ran if a[0] == "sudo"}
    grant = next(l for l in _read("sudoers").splitlines() if l.startswith("opendarts "))
    assert grant.startswith("opendarts ALL=(root) NOPASSWD: ")
    granted = {c.strip() for c in grant.split("NOPASSWD:", 1)[1].split(",")}
    assert with_sudo == granted
    # asking about the board software's own unit needs no root
    plain = [a for a in ran if a[0] != "sudo"]
    assert plain and all(a[0] == "systemctl" and a[-1] == "ocd-core" for a in plain)


def test_autodarts_ctl_ships_at_the_path_the_sudoers_and_switch_name():
    from ocd_dartswitch import switch
    y = _read("nfpm.yaml")
    assert "src: packaging/ocd-dartswitch/autodarts-ctl" in y
    assert "dst: " + switch.AUTODARTS_CTL in y
    assert switch.AUTODARTS_CTL in _read("sudoers")


def test_readme_names_the_install_line():
    text = (PKG.parents[1] / "ocd_dartswitch" / "README.md").read_text()
    assert "sudo apt install ocd-core ocd-dartswitch" in text


def _top_level_keys(nfpm: str) -> list[str]:
    return re.findall(r"(?m)^([a-z_]+):", nfpm)


def _depends(nfpm: str) -> list[str]:
    """The Depends items, comments dropped. Read as text: these tests need no YAML library."""
    block = re.split(r"(?m)^[a-z_]+:", nfpm.split("\ndepends:", 1)[1], maxsplit=1)[0]
    items = [ln.split("#", 1)[0].strip() for ln in block.splitlines()]
    return [ln[1:].strip() for ln in items if ln.startswith("-")]


def test_nfpm_is_a_separate_pkg_depending_on_trainer():
    y = _read("nfpm.yaml")
    assert "\nname: ocd-dartswitch\n" in "\n" + y
    # The floor is the first board software that keeps its settings where this switch reads them.
    assert _depends(y) == ["python3", "ocd-core (>= 26.12.2)", "sudo"]
    # No relation to any other package name: this package stands on its own.
    for key in ("provides", "conflicts", "replaces", "breaks", "recommends", "suggests", "overrides"):
        assert key not in _top_level_keys(y), key
    assert "/opt/ocd-dartswitch/ocd_dartswitch" in y           # code install path
    assert "/usr/lib/systemd/system/ocd-dartswitch.service" in y
    assert "/etc/sudoers.d" not in y                     # sudoers installed by postinst (visudo-validated), not dropped raw


def test_every_installed_path_is_the_packages_own():
    """Code, helper, unit and licence texts all land in folders named after this package."""
    dsts = re.findall(r"(?m)^\s+dst:\s*(\S+)", _read("nfpm.yaml"))
    assert len(dsts) == 8
    roots = ("/opt/ocd-dartswitch/", "/usr/lib/ocd-dartswitch/",
             "/usr/lib/systemd/system/ocd-dartswitch.service")
    for dst in dsts:
        assert dst.startswith(roots), dst


def test_postinst_checks_sudoers_before_installing_it():
    p = _read("postinst.sh")
    check = p.index("visudo -cf /opt/ocd-dartswitch/sudoers")
    install = p.index("install -m 0440 -o root -g root /opt/ocd-dartswitch/sudoers")
    assert check < install
    assert "visudo -cf /etc/sudoers.d/ocd-dartswitch" not in p


def test_postinst_enables_switch_but_never_the_trainer():
    p = _read("postinst.sh")
    assert "enable" in p and "ocd-dartswitch" in p
    assert "enable ocd-core" not in p
    assert "enable --now ocd-core" not in p


@pytest.mark.parametrize("action, off", [("remove", True), ("upgrade", False), ("failed-upgrade", False)])
def test_prerm_stops_the_switch_and_takes_it_out_of_the_boot_on_a_remove(tmp_path, action, off):
    """In postrm the unit file is gone, and systemctl can no longer switch it off."""
    log, stub = tmp_path / "log", tmp_path / "systemctl"
    stub.write_text('#!/bin/sh\necho "$*" >> %s\n' % log)
    stub.chmod(0o755)
    env = dict(os.environ, PATH="%s:%s" % (tmp_path, os.environ["PATH"]))
    subprocess.run(["bash", str(PKG / "prerm.sh"), action], env=env, check=True)
    assert log.read_text().splitlines() == ["stop ocd-dartswitch"] + ["disable ocd-dartswitch"] * off


def test_version_is_a_deliberate_choice():
    # A deliberate pin: bumping packaging/ocd-dartswitch/VERSION must update this line in the
    # same commit, so a version change is always an explicit decision. What each version
    # changed is in changelog.md.
    assert _read("VERSION").strip() == "0.5.25"
    log = _read("changelog.md")
    assert "## 0.5.25\n\nRemoving the package also takes the switch out of the start-up.\n" in log
    assert "## 0.5.24\n\nThe package and its service are now called ocd-dartswitch.\n" in log


# Names this package must never carry. Built from parts, so this file passes its own check.
_GONE = tuple(a + b for a, b in (
    ("dart-", "trainer"), ("dart-", "switch"), ("dart_", "switch"), ("dart_", "trainer"),
    ("dart-room", ".list"), ("dart-room", ".gpg"), ("/usr/lib/", "opendarts"),
))
# Changelog entries before this version stay as they were written.
_FIRST_CHECKED = (0, 5, 24)
_SKIP_DIRS = {"__pycache__", ".pytest_cache", "build", "node_modules"}


def _own_files():
    for root in (PKG, PKG.parents[1] / "ocd_dartswitch"):
        for path in sorted(root.rglob("*")):
            if path.is_file() and not _SKIP_DIRS & set(path.parts):
                yield path


def _checked_bytes(path, first=_FIRST_CHECKED):
    """A file's bytes. Of a changelog: the header and every entry from `first` on. An entry
    whose heading shows no version is checked too."""
    data = path.read_bytes()
    if path.name != "changelog.md":
        return data
    head, *entries = re.split(rb"(?m)^## ", data)
    keep = [head]
    for entry in entries:
        m = re.match(rb"(\d+)\.(\d+)\.(\d+)", entry)
        if m is None or tuple(int(g) for g in m.groups()) >= first:
            keep.append(entry)
    return b"## ".join(keep)


def test_no_file_of_the_package_carries_a_retired_name():
    hits = [(str(path.relative_to(PKG.parents[1])), name)
            for path in _own_files() for name in _GONE if name.encode() in _checked_bytes(path)]
    assert hits == []


def test_the_changelog_check_skips_only_entries_before_the_first_checked_version(tmp_path):
    log = tmp_path / "changelog.md"
    log.write_text("# Changelog\n\nintro\n\n## 2.0.1\n\nnewer\n\n## 2.0.0\n\nfirst\n\n"
                   "## 1.9.9\n\nolder\n\n## undated\n\nno version\n")
    text = _checked_bytes(log, first=(2, 0, 0)).decode()
    for kept in ("intro", "newer", "first", "no version"):
        assert kept in text
    assert "older" not in text
