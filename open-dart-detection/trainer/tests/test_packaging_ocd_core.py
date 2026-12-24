"""The board package is ocd-core: its names, its places on disk, its relations and scripts,
and what builds it."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PACKAGING = ROOT / "packaging"
PKG = PACKAGING / "ocd-core"
PYDEPS = PACKAGING / "pydeps"
REPO = ROOT.parent
BUILDS = ("nfpm.yaml", "nfpm-offline.yaml")
UNITS = {
    "ocd-core.service",
    "ocd-core-autoupdate.service",
    "ocd-core-autoupdate.timer",
    "ocd-core-backup.service",
    "ocd-core-backup.timer",
    "ocd-core-caller.service",
}
FLAG = "/run/ocd-core/was-running"
# The version field and the release field of the package, as nfpm joins them.
OFFLINE_PROVIDES = "ocd-core (= ${PKG_VERSION}-1+${DISTRO})"


def _yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def _code(path: Path) -> list[str]:
    """The lines that run: no blank lines, no comment lines."""
    return [l.strip() for l in path.read_text().splitlines()
            if l.strip() and not l.lstrip().startswith("#")]


def _relations(config: dict) -> dict:
    """Every relation other than Depends, at both places nfpm reads one."""
    found = {}
    for where in (config, config.get("deb") or {}):
        for field in ("provides", "replaces", "conflicts", "breaks"):
            if field in where:
                found[field] = where[field]
    return found


# --- names and relations ----------------------------------------------------------------------

def test_the_two_builds_are_one_package_with_the_same_files_and_scripts():
    slim, offline = (_yaml(PKG / b) for b in BUILDS)
    assert slim["name"] == "ocd-core" and slim["arch"] == "all"
    assert offline["name"] == "ocd-core-offline" and offline["arch"] == "${PKG_ARCH}"
    assert slim["scripts"] == {
        "postinstall": "packaging/ocd-core/postinst.sh",
        "preremove": "packaging/ocd-core/prerm.sh",
        "postremove": "packaging/ocd-core/postrm.sh",
    }
    assert offline["scripts"] == slim["scripts"]
    assert offline["depends"] == slim["depends"]
    assert sorted(c["dst"] for c in offline["contents"]) == sorted(c["dst"] for c in slim["contents"])


def test_the_only_relation_is_between_the_two_builds():
    """ocd-core and ocd-core-offline ship the same files, so each excludes the other. No other
    package name appears in a relation: one that no repository carries protects nothing."""
    assert _relations(_yaml(PKG / "nfpm.yaml")) == {
        "replaces": ["ocd-core-offline"], "conflicts": ["ocd-core-offline"]}
    assert _relations(_yaml(PKG / "nfpm-offline.yaml")) == {
        "replaces": ["ocd-core"], "conflicts": ["ocd-core"], "provides": [OFFLINE_PROVIDES]}
    assert _relations(_yaml(PYDEPS / "nfpm-trainer-deps.yaml")) == {}
    control = (PKG / "build-deb.sh").read_text()
    assert re.findall(r"^(Provides|Replaces|Conflicts|Breaks): (.*)$", control, re.M) == [
        ("Conflicts", "ocd-core-offline"), ("Replaces", "ocd-core-offline")]
    assert re.findall(r"^Package: (.*)$", control, re.M) == ["ocd-core"]


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version.split("-")[0].split("+")[0]))


def _add_on_floors() -> dict[str, str]:
    """Every package in this tree whose Depends names ocd-core, and the version it asks for."""
    floors = {}
    for config in sorted(ROOT.glob("*/packaging/nfpm.yaml")) + sorted(PACKAGING.glob("*/nfpm.yaml")):
        for dep in _yaml(config).get("depends") or []:
            if str(dep).split()[0] == "ocd-core":
                floors[str(config.relative_to(ROOT))] = str(dep)
    return floors


def _satisfies(version: str, floor: str) -> bool:
    """`version` answers a Depends `(>= floor)`: by dpkg where it is installed."""
    dpkg = shutil.which("dpkg")
    if dpkg:
        return subprocess.run([dpkg, "--compare-versions", version, "ge", floor]).returncode == 0
    return _numbers(version) >= _numbers(floor)


def test_the_air_gap_build_provides_ocd_core_at_its_own_version():
    """An add-on depends on `ocd-core (>= version)`. dpkg lets a Provides answer that only
    when the Provides has a version of its own, so the air-gap build provides ocd-core at
    exactly the version the slim build of the same tree has."""
    offline = _yaml(PKG / "nfpm-offline.yaml")
    assert offline["version"] == "${PKG_VERSION}" and offline["release"] == "1+${DISTRO}"
    assert offline["provides"] == [OFFLINE_PROVIDES]
    board = (PKG / "VERSION").read_text().strip()
    for distro in ("bookworm", "trixie", "noble"):
        provided = OFFLINE_PROVIDES.replace("${PKG_VERSION}", board).replace("${DISTRO}", distro)
        version = re.fullmatch(r"ocd-core \(= (\S+)\)", provided)
        assert version and version.group(1) == "%s-1+%s" % (board, distro)
        assert _satisfies(version.group(1), board), "an add-on that asks for >= this version installs"


def test_every_add_on_asks_for_a_version_this_tree_builds():
    """`>=` is the form both builds answer. A floor above the board's own version cannot be
    installed from this tree at all: it moves together with the board's VERSION."""
    board = (PKG / "VERSION").read_text().strip()
    floors = _add_on_floors()
    assert floors, "no add-on in this tree depends on ocd-core"
    for config, dep in floors.items():
        asked = re.fullmatch(r"ocd-core \(>= ([0-9][0-9.]*)\)", dep)
        assert asked, "%s: %s" % (config, dep)
        assert _satisfies("%s-1+trixie" % board, asked.group(1)), \
            "%s asks for %s; this tree builds ocd-core %s" % (config, dep, board)


def test_the_libraries_package_and_its_floor():
    deps = _yaml(PYDEPS / "nfpm-trainer-deps.yaml")
    assert deps["name"] == "ocd-core-deps"
    assert [c["dst"] for c in deps["contents"]] == ["/usr/lib/ocd-core/pydeps"]
    floor = "ocd-core-deps (>= %s)" % (PYDEPS / "VERSION").read_text().strip()
    for build in BUILDS:
        assert floor in _yaml(PKG / build)["depends"], build
    assert floor in (PKG / "build-deb.sh").read_text()


def test_the_package_folder_holds_one_package_and_its_air_gap_build():
    """One package: two nfpm configs for it, its three maintainer scripts, and no script whose
    job is another package or another layout."""
    assert sorted(p.name for p in PKG.glob("nfpm*.yaml")) == ["nfpm-offline.yaml", "nfpm.yaml"]
    assert sorted(p.name for p in PKG.glob("*.sh")) == [
        "build-deb.sh", "link-shipped-licenses.sh", "ocd-core-autoupdate.sh", "ocd-core.sh",
        "postinst.sh", "postrm.sh", "prerm.sh"]
    assert sorted(p.name for p in PKG.glob("*.py")) == ["autoupdate_gate.py", "data-owner.py"]


# --- places on disk ---------------------------------------------------------------------------

def test_every_shipped_file_lands_in_the_boards_own_places():
    folders = ("/opt/ocd-core/", "/usr/lib/ocd-core/")
    commands = {"/usr/bin/ocd-core", "/usr/bin/ocd-core-autoupdate"}
    units = {"/usr/lib/systemd/system/" + u for u in UNITS - {"ocd-core-caller.service"}}
    units.add("/usr/lib/systemd/user/ocd-core-caller.service")
    for build in BUILDS:
        dsts = {c["dst"] for c in _yaml(PKG / build)["contents"]}
        assert commands | units <= dsts, build
        assert sorted(d for d in dsts - commands - units if not d.startswith(folders)) == [], build


_PATH = re.compile(r"(?<![\w$}.-])/(?:opt|etc|var|run|home|usr/lib|usr/local|usr/share|tmp)\b[\w./+-]*")
_OWN = ("/etc/ocd-core", "/etc/sudoers.d/ocd-core", "/etc/apt/sources.list.d/ocdarts.list",
        "/opt/ocd-core", "/run/ocd-core", "/run/ocd-core-removed", "/usr/lib/ocd-core", "/usr/share/ocd-core",
        "/var/lib/ocd-core")


def _is_own(path: str) -> bool:
    if any(path == own or path.startswith(own + "/") for own in _OWN):
        return True
    # the unpacked libraries of an optional add-on, on the unit's PYTHONPATH
    return re.fullmatch(r"/usr/lib/[a-z0-9-]+/pydeps", path) is not None


def test_scripts_and_units_name_only_the_boards_own_places():
    """A path outside these folders is a second place for settings, data or code to hide."""
    names = ["postinst.sh", "prerm.sh", "postrm.sh", "ocd-core.sh", "ocd-core-autoupdate.sh",
             "autoupdate_gate.py", "sudoers", "env.default", "caller-user", *sorted(UNITS)]
    stray = []
    for name in names:
        for line in _code(PKG / name):
            stray += ["%s: %s" % (name, p) for p in _PATH.findall(line) if not _is_own(p)]
    assert stray == []


def test_the_units_are_named_for_the_package_and_described_as_the_product():
    assert {p.name for p in PKG.iterdir() if p.suffix in (".service", ".timer")} == UNITS
    for name in sorted(UNITS):
        described = re.findall(r"^Description=(.*)$", (PKG / name).read_text(), re.M)
        assert len(described) == 1 and "Open Core Darts " in described[0], name
    board = (PKG / "ocd-core.service").read_text()
    for line in ("User=opendarts", "WorkingDirectory=/opt/ocd-core", "SyslogIdentifier=ocd-core"):
        assert line in board.splitlines()
    assert " --out-dir /var/lib/ocd-core " in board
    update = (PKG / "ocd-core-autoupdate.service").read_text()
    assert "ExecStart=/usr/bin/ocd-core-autoupdate" in update.splitlines()
    assert "Unit=" not in (PKG / "ocd-core-autoupdate.timer").read_text(), \
        "the timer starts the service of its own name"


def test_the_start_command_and_the_sudo_rule_carry_the_package_name():
    post = (PKG / "postinst.sh").read_text()
    assert "install -m 0440 -o root -g root /opt/ocd-core/sudoers /etc/sudoers.d/ocd-core" in post
    assert post.rstrip().splitlines()[-1] == (
        'echo "ocd-core installed.  Configure /etc/ocd-core/config.env, then start:  ocd-core"')
    launcher = (PKG / "ocd-core.sh").read_text()
    assert "sudo systemctl start ocd-core\n" in launcher
    assert "sudo systemctl stop ocd-core" in launcher and "journalctl -u ocd-core -f" in launcher


# --- upgrade: the board comes back only when it was running ----------------------------------

def _stubs(tmp_path: Path) -> tuple[dict, Path]:
    """systemctl and loginctl that record their arguments; is-active answers $ACTIVE, and is-enabled
    looks for the last argument in $ENABLED. Ann is logged in."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    log = tmp_path / "systemctl.log"
    (bindir / "systemctl").write_text(
        '#!/bin/sh\ncase "$*" in *is-active*) exit "${ACTIVE:-3}" ;; *is-enabled*) for last; do :; done\n'
        'case " ${ENABLED:-} " in *" $last "*) echo enabled; exit 0 ;; *) echo disabled; exit 1 ;; esac ;; esac\n'
        'echo "$*" >> %s\n' % log)
    (bindir / "loginctl").write_text('#!/bin/sh\necho "1000 ann -"\n')
    for stub in bindir.iterdir():
        stub.chmod(0o755)
    env = dict(os.environ, PATH="%s:%s" % (bindir, os.environ["PATH"]))
    return env, log


UNITS_ON = "ocd-core.service ocd-core-autoupdate.timer ocd-core-backup.timer ocd-core-caller.service"


def _prerm(tmp_path: Path, action: str, active: bool, *more: str, enabled: str = UNITS_ON,
           package: str = "ocd-core") -> list[str]:
    env, log = _stubs(tmp_path)
    log.write_text("")
    script = tmp_path / "prerm.sh"
    script.write_text((PKG / "prerm.sh").read_text().replace("/run/ocd-core", str(tmp_path / "run")))
    env.update(ACTIVE="0" if active else "3", ENABLED=enabled, DPKG_MAINTSCRIPT_PACKAGE=package)
    subprocess.run(["bash", str(script), action, *more], env=env, check=True)
    return log.read_text().splitlines()


def _postinst_units(tmp_path: Path, package: str = "ocd-core") -> list[str]:
    """The end of postinst: which units it switches on and starts."""
    env, log = _stubs(tmp_path)
    log.write_text("")
    env["DPKG_MAINTSCRIPT_PACKAGE"] = package
    text = (PKG / "postinst.sh").read_text()
    block = "set -e\n" + text[text.index("# --- the units ---"):]
    subprocess.run(["bash", "-c", block.replace("/run/ocd-core", str(tmp_path / "run"))],
                   env=env, check=True, capture_output=True)
    return log.read_text().splitlines()


def _postinst_restart(tmp_path: Path) -> list[str]:
    return [c for c in _postinst_units(tmp_path) if c != "enable --now ocd-core-backup.timer"]


def test_an_upgrade_restarts_a_board_that_was_running(tmp_path):
    calls = _prerm(tmp_path, "upgrade", active=True)
    assert (tmp_path / "run" / "was-running").exists()
    assert "stop ocd-core" in calls
    assert not any("backup" in c or "caller" in c for c in calls), "an upgrade keeps the timer and the speaker"
    assert _postinst_restart(tmp_path) == ["start ocd-core"]
    assert not (tmp_path / "run" / "was-running").exists()
    assert _postinst_restart(tmp_path) == [], "the flag is spent: a second configure starts nothing"


def test_an_upgrade_leaves_a_stopped_board_stopped(tmp_path):
    calls = _prerm(tmp_path, "upgrade", active=False)
    assert not (tmp_path / "run").exists()
    assert "stop ocd-core" in calls
    assert _postinst_restart(tmp_path) == []


def test_a_remove_also_drops_the_backup_timer(tmp_path):
    calls = _prerm(tmp_path, "remove", active=False)
    assert "disable --now ocd-core-backup.timer" in calls


# How dpkg calls prerm for an update, and for the swap between the two builds of the board.
UPDATES = [("upgrade", "26.12.5-1+trixie"),
           ("remove", "in-favour", "ocd-core-offline", "26.12.5-1+trixie"),
           ("deconfigure", "in-favour", "ocd-core-offline", "26.12.5-1+trixie"),
           ("failed-upgrade", "26.12.5-1+trixie")]


@pytest.mark.parametrize("call", UPDATES, ids=lambda c: " ".join(c[:2]))
def test_an_update_leaves_every_enabled_unit_enabled(tmp_path, call):
    """Start at boot and the daily update are the owner's choice; no update may take them back."""
    calls = _prerm(tmp_path, call[0], True, *call[1:])
    assert "stop ocd-core" in calls
    assert [c for c in calls if "disable" in c] == []
    assert _postinst_restart(tmp_path) == ["start ocd-core"]


def test_a_remove_takes_the_board_and_its_timers_out_of_the_boot(tmp_path):
    calls = _prerm(tmp_path, "remove", active=True)
    assert "stop ocd-core" in calls and "disable ocd-core" in calls
    assert "disable --now ocd-core-autoupdate.timer" in calls


def test_a_reinstall_after_a_remove_does_not_start_the_board(tmp_path):
    _prerm(tmp_path, "upgrade", active=True)       # an update that never finished left the flag
    _prerm(tmp_path, "remove", active=True)
    assert not (tmp_path / "run" / "was-running").exists()
    assert _postinst_restart(tmp_path) == []


OTHER = {"ocd-core": "ocd-core-offline", "ocd-core-offline": "ocd-core"}


@pytest.mark.parametrize("old", OTHER)
@pytest.mark.parametrize("active", [True, False])
@pytest.mark.parametrize("on", ["", UNITS_ON, "ocd-core-autoupdate.timer ocd-core-backup.timer"])
def test_the_other_build_puts_back_what_apt_removed_before_it(tmp_path, old, active, on):
    """`apt install ocd-core-offline` on a board with ocd-core removes ocd-core first, with the same
    call as `apt remove`. The board stays a board: it runs again, and its timers are as they were."""
    calls = _prerm(tmp_path, "remove", active, enabled=on, package=old)
    assert "stop ocd-core" in calls and "disable ocd-core" in calls
    back = _postinst_units(tmp_path, package=OTHER[old])
    want = {"ocd-core.service": "enable ocd-core.service",
            "ocd-core-autoupdate.timer": "enable --now ocd-core-autoupdate.timer",
            "ocd-core-backup.timer": "enable --now ocd-core-backup.timer",
            "ocd-core-caller.service": "--user -M ann@ enable --now ocd-core-caller.service"}
    assert sorted(back) == sorted([want[u] for u in on.split()] + ["start ocd-core"] * active)
    assert _postinst_units(tmp_path, package=OTHER[old]) == ["enable --now ocd-core-backup.timer"], "used once"


def test_an_old_remove_says_nothing_about_a_new_install(tmp_path):
    _prerm(tmp_path, "remove", active=True)
    note = tmp_path / "run-removed"
    hour_ago = time.time() - 3600
    os.utime(note, (hour_ago, hour_ago))
    assert _postinst_units(tmp_path, package="ocd-core-offline") == ["enable --now ocd-core-backup.timer"]
    assert not note.exists()


def test_a_remove_and_the_same_package_again_is_a_new_install(tmp_path):
    _prerm(tmp_path, "remove", active=True)
    assert _postinst_units(tmp_path) == ["enable --now ocd-core-backup.timer"]


@pytest.mark.parametrize("call", UPDATES, ids=lambda c: " ".join(c[:2]))
def test_an_update_leaves_a_backup_timer_that_is_off_off(tmp_path, call):
    _prerm(tmp_path, call[0], False, *call[1:], enabled="")
    assert _postinst_units(tmp_path) == []
    _prerm(tmp_path, call[0], False, *call[1:])
    assert _postinst_units(tmp_path) == ["enable --now ocd-core-backup.timer"]


def test_dpkg_can_put_either_build_in_place_of_the_other():
    """Without Replaces beside Conflicts, `dpkg -i` refuses the package."""
    for config, other in (("nfpm.yaml", "ocd-core-offline"), ("nfpm-offline.yaml", "ocd-core")):
        text = (PKG / config).read_text()
        for field in ("replaces", "conflicts"):
            assert re.search(r"^%s:\n(?:  .*\n)*?  - %s$" % (field, other), text, re.M), (config, field)
    control = (PKG / "build-deb.sh").read_text()
    assert "\nConflicts: ocd-core-offline\nReplaces: ocd-core-offline\n" in control


def test_the_flag_is_the_only_thing_in_postinst_that_starts_the_board():
    """Starting the board pauses autodarts, so the package never does it for a board that was
    not running. postinst does not look at its argument either: `configure` after an upgrade
    and `abort-upgrade` after a failed one both put a running board back."""
    text = (PKG / "postinst.sh").read_text()
    code = _code(PKG / "postinst.sh")
    acts = [l for l in code if re.search(r"systemctl\b.*\b(start|restart|enable|unmask)\b", l)]
    assert acts == [
        'systemctl --user -M "$user@" try-restart ocd-core-caller.service 2>/dev/null || true',
        "ocd-core.service) systemctl enable ocd-core.service 2>/dev/null || true ;;",
        "ocd-core-autoupdate.timer) systemctl enable --now ocd-core-autoupdate.timer 2>/dev/null || true ;;",
        'caller\\ ?*) systemctl --user -M "${unit#caller }@" enable --now ocd-core-caller.service 2>/dev/null || true ;;',
        "systemctl enable --now ocd-core-backup.timer 2>/dev/null || true",
        "systemctl start ocd-core 2>/dev/null || true",
    ]
    start = code.index("systemctl start ocd-core 2>/dev/null || true")
    assert code[start - 3] == "if [ -e %s ]; then" % FLAG and code[start + 1] == "fi"
    assert '"$1"' not in text and "$@" not in text
    prerm = (PKG / "prerm.sh").read_text()
    assert "mkdir -p /run/ocd-core && touch %s" % FLAG in prerm
    assert prerm.index("touch %s" % FLAG) < prerm.index("systemctl stop ocd-core")


def test_the_sudo_rule_goes_with_the_package_that_owns_it(tmp_path):
    rule = tmp_path / "etc" / "sudoers.d" / "ocd-core"
    source = tmp_path / "opt" / "ocd-core" / "sudoers"
    rule.parent.mkdir(parents=True)
    source.parent.mkdir(parents=True)
    env = dict(os.environ, OCD_CORE_ROOT=str(tmp_path))

    def postrm(action: str) -> None:
        subprocess.run(["bash", str(PKG / "postrm.sh"), action], env=env, check=True)

    rule.write_text("rule\n")
    source.write_text("rule\n")
    postrm("purge")            # the other build of the board installed the files again
    assert rule.exists()
    source.unlink()
    postrm("upgrade")
    assert rule.exists()
    postrm("remove")
    assert not rule.exists()


def test_a_purge_keeps_the_data_and_says_where_the_server_token_can_be(tmp_path):
    config, token, game, other_build = (tmp_path / p for p in (
        "etc/ocd-core/config.env", "var/lib/ocd-core/.central-token", "var/lib/ocd-core/stats.db",
        "opt/ocd-core/sudoers"))
    for path in (config, token, game, other_build):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n")

    def postrm(action: str) -> str:
        return subprocess.run(["bash", str(PKG / "postrm.sh"), action], check=True, capture_output=True,
                              text=True, env=dict(os.environ, OCD_CORE_ROOT=str(tmp_path))).stdout

    assert postrm("purge") == "", "the other build of the board is installed and uses these files"
    other_build.unlink()
    assert postrm("remove") == ""
    said = postrm("purge")
    assert "Your games and players stay in /var/lib/ocd-core" in said
    assert "server token" in said
    assert said.endswith("sudo rm /etc/ocd-core/config.env /var/lib/ocd-core/.central-token\n")
    assert config.exists() and token.exists() and game.exists()
    config.unlink()
    assert postrm("purge").endswith("sudo rm /var/lib/ocd-core/.central-token\n")
    token.unlink()
    assert "token" not in postrm("purge")


# --- what builds it ---------------------------------------------------------------------------

def test_the_build_script_builds_three_packages_from_one_config_each():
    text = (PACKAGING / "build-debs.sh").read_text()
    assert re.findall(r"^\s+([a-z|-]+)\)\n\s+PACKAGES\+=", text, re.M) == [
        "ocd-core|ocd-core-offline|ocd-dartswitch"]
    assert re.findall(r"nfpm package .*", text) == ['nfpm package -p deb -f "$config"']
    assert text.count('move_debs "$pkg"') == 1
    for pkg in ("ocd-core", "ocd-dartswitch"):
        assert (PACKAGING / pkg / "nfpm.yaml").is_file() and (PACKAGING / pkg / "VERSION").is_file()
    assert (PKG / "nfpm-offline.yaml").is_file()
    readme = (PACKAGING / "README.md").read_text()
    for name in ("`ocd-core`", "`ocd-dartswitch`", "`ocd-core-offline`"):
        assert name in readme


@pytest.mark.parametrize("name", ["ocd-core-deps", "core"])
def test_the_build_script_refuses_any_other_package_name(name):
    ran = subprocess.run(["bash", str(PACKAGING / "build-debs.sh"), name],
                         capture_output=True, text=True, timeout=30)
    assert ran.returncode == 2
    assert "unknown argument: %s" % name in ran.stderr
    assert "PACKAGE is ocd-core, ocd-core-offline or ocd-dartswitch" in ran.stderr


def _build(tmp_path: Path, *packages: str) -> Path | None:
    nfpm = shutil.which("nfpm")
    if not nfpm:
        return None
    missing = [n for n in ("tipnet.onnx", "MODEL.json", "wire_refiner.onnx", "percam_tipnet.onnx")
               if not (ROOT / "data" / n).is_file()]
    if missing:
        return None
    out = tmp_path / "debs"
    out.mkdir()
    env = dict(os.environ, PATH="%s:%s" % (Path(nfpm).parent, os.environ.get("PATH", "")))
    subprocess.run(
        ["bash", str(PACKAGING / "build-debs.sh"),
         "--version", "1.2.3", "--distro", "trixie", "--out", str(out), *packages],
        cwd=REPO, env=env, check=True, capture_output=True, text=True, timeout=180)
    return out


def test_a_build_writes_one_package_with_the_clean_fields(tmp_path):
    out = _build(tmp_path, "ocd-core")
    if out is None:
        pytest.skip("nfpm or the model files are not here")
    assert [p.name for p in out.iterdir()] == ["ocd-core_1.2.3-1+trixie_all.deb"]
    deb = out / "ocd-core_1.2.3-1+trixie_all.deb"
    fields = subprocess.run(["dpkg-deb", "-f", str(deb)], check=True, capture_output=True, text=True).stdout
    assert "Package: ocd-core\n" in fields
    assert "Conflicts: ocd-core-offline\n" in fields
    for field in ("Provides:", "Replaces:", "Breaks:"):
        assert field not in fields
    subprocess.run(["dpkg-deb", "-e", str(deb), str(tmp_path / "ctl")], check=True)
    # nfpm always writes a conffiles list, also for a package without one
    assert not (tmp_path / "ctl" / "conffiles").read_text().strip()
    assert sorted(p.name for p in (tmp_path / "ctl").iterdir() if p.name not in ("md5sums", "conffiles")) == [
        "control", "postinst", "postrm", "prerm"]


def _files_in(deb: Path) -> list[str]:
    listing = subprocess.run(["dpkg-deb", "-c", str(deb)], check=True, capture_output=True, text=True).stdout
    return sorted(line.split(None, 5)[5] for line in listing.splitlines())


def test_the_offline_package_holds_the_same_files_as_the_daily_one(tmp_path):
    """Packed from the unpruned tree it would carry the tests and their camera pictures."""
    out = _build(tmp_path, "ocd-core", "ocd-core-offline")
    if out is None:
        pytest.skip("nfpm or the model files are not here")
    assert sorted(p.name for p in out.iterdir()) == [
        "ocd-core-offline_1.2.3-1+trixie_arm64.deb", "ocd-core_1.2.3-1+trixie_all.deb"]
    offline = _files_in(out / "ocd-core-offline_1.2.3-1+trixie_arm64.deb")
    assert offline == _files_in(out / "ocd-core_1.2.3-1+trixie_all.deb")
    assert not [f for f in offline if "/tests/" in f or "/testdata/" in f]


# --- no name from before the rename -----------------------------------------------------------

def old_name_pattern() -> re.Pattern:
    """The retired package, unit, folder and file names, joined here so that this file does
    not contain them. The voice packs and the key label keep their names."""
    dart, board, switch = "dart", "trainer", "switch"
    names = (
        dart + "-" + board + r"(?!-voices?\b| keys v1)",
        dart + "[-_]" + switch,
        dart + "_" + board + r"\.plugins",
        dart + r"-room\.(?:list|gpg)\b",
        "/usr/lib/open" + "darts" + r"\b",
    )
    return re.compile("|".join(names))


def lines_with_an_old_name(paths) -> list[str]:
    pattern = old_name_pattern()
    hits = []
    for path in paths:
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if pattern.search(line):
                hits.append("%s:%d: %s" % (path.relative_to(REPO), number, line.strip()[:120]))
    return hits


def board_packaging_files() -> list[Path]:
    files = [p for folder in (PKG, PYDEPS) for p in sorted(folder.rglob("*"))
             if "__pycache__" not in p.parts]
    files += [PACKAGING / "build-debs.sh", PACKAGING / "README.md", PACKAGING / "nfpm_schema.py",
              ROOT / "install.sh"]
    tests = Path(__file__).parent
    files += sorted(tests.glob("test_packaging_*.py"))
    files += [tests / "test_autoupdate_gate.py", tests / "test_install_offline_default.py",
              tests / "test_requirements_conformance.py"]
    return files


def test_no_board_packaging_file_carries_a_retired_name():
    files = board_packaging_files()
    assert len([f for f in files if f.is_file()]) > 30
    assert lines_with_an_old_name(files) == []
