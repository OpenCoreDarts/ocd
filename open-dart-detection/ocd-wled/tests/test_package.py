"""Packaging guards for the ocd-wled deb: version pin, nfpm fields, conffile,
unit paths. These checks read the package files."""
import re
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]


def _read(name: str) -> str:
    return (PKG / name).read_text()


def test_version_is_a_deliberate_choice():
    assert _read("VERSION").strip() == "0.2.5"
    assert "0.2.0" in _read("changelog.md")
    assert "First packaged release: the LED bridge installs and updates with apt." in _read("changelog.md")
    assert "\n## 0.2.5 — " in _read("changelog.md")


def _dep_names(block: str) -> set[str]:
    names = set()
    for line in block.splitlines():
        line = line.strip()
        if not line.startswith("-"):
            continue
        names.add(line.lstrip("-").strip().split()[0])
    return names


def test_nfpm_is_arch_all_with_python3_and_no_trainer_depend():
    y = _read("packaging/nfpm.yaml")
    assert "name: ocd-wled" in y
    assert "arch: all" in y
    assert "python3" in y
    depends = y.split("depends:", 1)[1].split("contents:", 1)[0]
    names = _dep_names(depends)
    # The library package is allowed. The trainer application is not: autodarts
    # mode has no ocd-core unit and still needs the shim.
    assert names == {"python3", "adduser", "ocd-core-deps", "python3-spidev", "python3-websockets"}
    # No relation to any other package name: this package stands on its own.
    for key in ("provides", "conflicts", "replaces", "breaks", "recommends", "suggests", "overrides"):
        assert key not in re.findall(r"(?m)^([a-z_]+):", y), key
    assert "python3-spidev" in names
    assert "python3-websockets" in names
    assert "dst: /opt/ocd-wled/ocd_wled" in y
    assert "dst: /opt/ocd-wled/NOTICE" in y
    assert "src: ../../NOTICE" in y
    assert "dst: /lib/systemd/system/ocd-wled.service" in y
    assert "dst: /lib/systemd/system/ocd-wled-shim.service" in y
    assert "dst: /etc/ocd-wled-shim.conf" in y
    assert "dst: /etc/ocd-wled.conf" in y
    assert "type: config|noreplace" in y
    assert "postinstall: packaging/postinst.sh" in y
    assert "preremove: packaging/prerm.sh" in y
    assert "postremove: packaging/postrm.sh" in y


def test_unit_runs_the_packaged_module():
    unit = _read("ocd-wled.service")
    assert "ExecStart=/usr/bin/python3 -m ocd_wled.main" in unit
    assert "WorkingDirectory=/opt/ocd-wled" in unit
    assert "EnvironmentFile=-/etc/ocd-wled.conf" in unit
    assert "After=network.target ocd-core.service\n" in unit
    assert "PartOf=ocd-core.service\n" in unit
    assert "WantedBy=ocd-core.service\n" in unit


def test_conffile_example_has_no_private_address():
    text = _read("ocd-wled.conf.example")
    assert "192.168.1." not in text
    for key in ("TRAINER_URL", "WLED_URL", "BRIGHTNESS", "IDLE_COLOR",
                "SEGMENTS", "PLAYER_SEGMENT", "STATUS_SEGMENT",
                "DT_LED_FLASH_S", "DT_LED_CELEBRATE_S"):
        assert key in text


def test_postinst_and_prerm_name_the_packaged_unit():
    post = _read("packaging/postinst.sh")
    assert "ocd-wled.service" in post
    assert "rm " not in post
    assert "ocd-wled" in _read("packaging/prerm.sh")


def test_a_remove_switches_the_units_off_while_their_files_are_there():
    """systemctl needs the unit file, and that is gone when postrm runs."""
    prerm = _read("packaging/prerm.sh")
    gone = prerm[prerm.index('if [ "${1:-}" = "remove" ]; then'):]
    for unit in ("ocd-wled.service", "ocd-wled-shim.service"):
        assert "systemctl disable %s" % unit in gone
        assert "systemctl disable %s" % unit not in prerm[:prerm.index(gone)]
    assert "systemctl disable" not in _read("packaging/postrm.sh")


def _commands(text: str) -> str:
    """Lines the shell runs. Echoed switch instructions are not commands."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("echo"))


def _trainer_tie_lines(unit: str) -> list[str]:
    """systemd edges that would start or stop the shim with the trainer.

    The pydeps directory is named ocd-core and is how the process imports
    fastapi. That path is not a unit dependency.
    """
    keys = ("After=", "Requires=", "Requisite=", "PartOf=", "WantedBy=", "Wants=", "BindsTo=", "Before=")
    hits = []
    for raw in unit.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "ocd-core" in line and any(key in line for key in keys):
            hits.append(line)
    return hits


def test_shim_unit_is_hardened_and_not_tied_to_the_trainer():
    unit = _read("packaging/ocd-wled-shim.service")
    for line in (
        "User=ocd-led",
        "Group=ocd-led",
        "AmbientCapabilities=CAP_NET_BIND_SERVICE",
        "CapabilityBoundingSet=CAP_NET_BIND_SERVICE",
        "DeviceAllow=char-spi rw",
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateTmp=yes",
        "ReadWritePaths=/var/lib/ocd-wled-shim",
        "StateDirectory=ocd-wled-shim",
        "EnvironmentFile=-/etc/ocd-wled-shim.conf",
        "WantedBy=multi-user.target",
    ):
        assert line in unit
    # spi/gpio are not present on every host; a missing SupplementaryGroups name
    # fails the unit. Device access comes from the ocd-led group membership
    # postinst adds when those groups exist.
    assert "SupplementaryGroups=" not in unit
    assert "DeviceAllow=char-spidev" not in unit
    assert "Environment=PYTHONPATH=/usr/lib/ocd-core/pydeps" in unit
    assert _trainer_tie_lines(unit) == []
    assert "After=network.target\n" in unit


def test_postinst_creates_the_shim_user_and_does_not_enable_the_unit():
    post = _read("packaging/postinst.sh")
    commands = _commands(post)
    assert 'adduser --system --group --home /var/lib/ocd-wled-shim' in post
    assert "--gecos \"OCD LED shim\" ocd-led" in post
    assert "usermod -aG spi ocd-led" in post
    assert "usermod -aG gpio ocd-led" in post
    assert "install -d -o ocd-led -g ocd-led -m 0750" in post
    assert "systemctl enable ocd-wled-shim" not in commands
    assert "systemctl enable --now ocd-wled-shim" not in commands
    assert "systemctl start ocd-wled-shim" not in commands
    # try-restart only if the unit is already running, so an upgrade picks up a fix
    assert "systemctl try-restart ocd-wled-shim" in commands


def test_readme_points_at_the_events_api_and_says_how_to_switch_the_shim_on():
    text = _read("README.md")
    assert "../docs/EVENTS_API.md" in text
    assert "docs/EVENTS_API.md" not in text.replace("../docs/EVENTS_API.md", "")
    assert "sudo systemctl enable --now ocd-wled-shim" in text
    assert "WLED_BIND" in text


def test_reference_is_a_package_manual():
    text = _read("docs/wled-shim-reference.md")
    assert "/home/autodarts" not in text
    assert "VERIFIED" not in text
    assert "our wrapper" not in text
    assert "GET /win" in text or "`/win`" in text
    assert "WLED_BIND" in text
    assert "DDP" in text


def test_postinst_starts_the_bridge_only_when_the_trainer_is_active():
    post = _read("packaging/postinst.sh")
    assert "systemctl is-active --quiet ocd-core" in post
    start = post.index("systemctl is-active --quiet ocd-core")
    restart = post.index("systemctl restart ocd-wled")
    assert start < restart
    assert "then" in post[start:restart]


def test_the_scripts_touch_only_this_packages_units():
    """Every unit a maintainer script names is one of this package's two, or the board
    software's unit it asks about. No other service is stopped, disabled or moved."""
    allowed = {"ocd-wled.service", "ocd-wled", "ocd-wled-shim.service", "ocd-wled-shim",
               "ocd-core", "daemon-reload"}
    for rel in ("packaging/postinst.sh", "packaging/prerm.sh", "packaging/postrm.sh"):
        for line in _commands(_read(rel)).splitlines():
            m = re.search(r"systemctl\s+(.*?)(?:\s+2>|\s*;|\s*$)", line)
            if m is None:
                continue
            words = [w for w in m.group(1).split() if not w.startswith("-")]
            verb, units = words[0], words[1:]
            assert verb in ("daemon-reload", "enable", "disable", "restart", "try-restart",
                            "stop", "is-active"), line
            assert set(units) <= allowed, (rel, line)


# Names this package must never carry: retired package, module and folder names, and the
# folders, files and units of a lights install made by hand. Built from parts, so this file
# passes its own check.
_GONE = tuple(a + b for a, b in (
    ("dart-", "trainer"), ("dart-", "switch"), ("dart_", "switch"), ("dart_", "trainer"),
    ("dart-room", ".list"), ("dart-room", ".gpg"), ("/usr/lib/", "opendarts"),
    ("vision", "pro"), ("trainer_", "wled"), ("trainer-", "wled"), ("wled_shim_", "pi5"),
    ("/var/lib/", "wled-shim"), ("handin", "stalled"),
))
# Changelog entries before this version stay as they were written.
_FIRST_CHECKED = (0, 2, 4)
_SKIP_DIRS = {"__pycache__", ".pytest_cache", "build", "node_modules"}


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
    files = [path for path in sorted(PKG.rglob("*"))
             if path.is_file() and not _SKIP_DIRS & set(path.relative_to(PKG).parts)]
    assert len(files) > 50
    hits = [(str(path.relative_to(PKG)), name)
            for path in files for name in _GONE if name.encode() in _checked_bytes(path)]
    assert hits == []


def test_the_changelog_check_skips_only_entries_before_the_first_checked_version(tmp_path):
    log = tmp_path / "changelog.md"
    log.write_text("# Changelog\n\nintro\n\n## 2.0.1\n\nnewer\n\n## 2.0.0\n\nfirst\n\n"
                   "## 1.9.9\n\nolder\n\n## undated\n\nno version\n")
    text = _checked_bytes(log, first=(2, 0, 0)).decode()
    for kept in ("intro", "newer", "first", "no version"):
        assert kept in text
    assert "older" not in text
