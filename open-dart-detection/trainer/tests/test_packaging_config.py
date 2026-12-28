"""Where the board's settings live, and what the package may do to them.

/etc/ocd-core/config.env is the one settings file. It can hold the board's central token, and
that token may be the only copy, so the package seeds the file once and never writes it again:
an upgrade that replaced it would stop every upload while the UI still looks fine.
"""
import pathlib
import re
import subprocess

import pytest

PKG = pathlib.Path(__file__).resolve().parents[2] / "packaging" / "ocd-core"
CONF = "/etc/ocd-core/config.env"


def test_postinst_checks_sudoers_before_installing_it():
    src = (PKG / "postinst.sh").read_text()
    check = src.index("visudo -cf /opt/ocd-core/sudoers")
    install = src.index("install -m 0440 -o root -g root /opt/ocd-core/sudoers")
    assert check < install
    assert "visudo -cf /etc/sudoers.d/ocd-core" not in src


def test_the_speaker_reads_the_port_file_the_trainer_refreshes():
    """The speaker runs as a login user, so it cannot read the root-only trainer config.
    The port file holds DT_PORT alone, and the trainer unit rewrites it on start."""
    caller = (PKG / "ocd-core-caller.service").read_text()
    trainer = (PKG / "ocd-core.service").read_text()
    post = (PKG / "postinst.sh").read_text()
    assert "EnvironmentFile=-/etc/ocd-core/port.env" in caller
    assert "/etc/ocd-core/port.env" in trainer
    assert "/etc/ocd-core/port.env" in post
    assert "chmod 0644 /etc/ocd-core/port.env" in post


@pytest.mark.parametrize("unit", ["ocd-core.service", "ocd-core-autoupdate.service"])
def test_units_read_the_one_settings_file_and_tolerate_its_absence(unit):
    """A second file would be a second place a setting can hide. Optional (-): the unit must
    not fail on a board whose file was removed."""
    lines = re.findall(r"^EnvironmentFile=(\S+)", (PKG / unit).read_text(), re.M)
    assert lines == ["-" + CONF]


def test_the_board_starts_without_the_settings_file():
    """What the start command needs has a default in the unit, the same one as in the template. The
    model is not among them: a board whose DT_EXTRA line was taken out scores by tapping."""
    unit = (PKG / "ocd-core.service").read_text()
    template = dict(re.findall(r"^(DT_[A-Z_]+)=(.*)$", (PKG / "env.default").read_text(), re.M))
    needed = re.findall(r" \$\{(DT_[A-Z_]+)\}", unit[unit.index("\nExecStart="):])
    assert needed == ["DT_PORT", "DT_DEVICES", "DT_PLAYER", "DT_RIG_ID"]
    assert dict(re.findall(r"^Environment=(DT_[A-Z_]+)=(.*)$", unit, re.M)) == {k: template[k] for k in needed}


def test_config_is_not_a_conffile_in_either_build():
    """dpkg must not own the config. It holds the token; a conffile is a file dpkg can argue with."""
    nfpm = (PKG / "nfpm.yaml").read_text()
    assert "dst: %s" % CONF not in nfpm, "config must be seeded by postinst, not packaged"
    assert 'dst: /usr/lib/ocd-core/config.env.template' in nfpm, "template must ship"
    assert "config|noreplace" not in nfpm, "no conffiles: nothing left for dpkg to prompt about"

    build = (PKG / "build-deb.sh").read_text()
    assert "DEBIAN/conffiles" not in re.sub(r"(?m)^\s*#.*$", "", build), \
        "build-deb.sh must not declare conffiles (comments explaining why are fine)"


def _seed_block(tmp_path):
    """postinst's settings block, with its two folders pointed into tmp."""
    src = (PKG / "postinst.sh").read_text()
    block = src[src.index("install -d -m 0755 /etc/ocd-core"):]
    block = block[:block.index("chmod 0600 /etc/ocd-core/config.env")]
    etc, lib = tmp_path / "etc", tmp_path / "lib"
    for d in (etc, lib):
        d.mkdir()
    script = block.replace("/etc/ocd-core", str(etc)).replace("/usr/lib/ocd-core", str(lib))
    return script, etc, lib


def test_postinst_seeds_the_settings_from_the_template_on_a_first_install(tmp_path):
    script, etc, lib = _seed_block(tmp_path)
    template = "DT_EXTRA=--model-weights /x.onnx\nDT_PORT=8788\n"
    (lib / "config.env.template").write_text(template)
    r = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (etc / "config.env").read_text() == template


def test_postinst_is_idempotent_and_never_clobbers_an_existing_config(tmp_path):
    """Re-running the upgrade must not overwrite config the admin has since written."""
    script, etc, lib = _seed_block(tmp_path)
    (lib / "config.env.template").write_text("DT_PORT=8788\n")
    etc.joinpath("config.env").write_text("DT_PORT=9999   # mine\n")
    for _ in range(2):
        assert subprocess.run(["sh", "-c", script], capture_output=True).returncode == 0
    assert (etc / "config.env").read_text() == "DT_PORT=9999   # mine\n"


def test_postinst_writes_the_settings_file_only_in_the_seed():
    """Appending or rewriting a setting on upgrade would change a board behind its admin's back."""
    code = [l.strip() for l in (PKG / "postinst.sh").read_text().splitlines()
            if l.strip() and not l.lstrip().startswith("#")]
    writes = [l for l in code if re.search(r">>?\s*%s\b" % re.escape(CONF), l)
              or re.search(r"\b(cp|mv|install|tee|sed -i)\b.*%s\s*$" % re.escape(CONF), l)]
    assert writes == ["cp /usr/lib/ocd-core/config.env.template %s" % CONF]
    assert code[code.index(writes[0]) - 1] == "if [ ! -e %s ]; then" % CONF


def test_local_deb_build_stamps_the_version_file():
    """/status.version (and the UI's auto-reload-on-deploy key) reads /opt/ocd-core/VERSION.
    The nfpm path ships that file; the local build-deb.sh path must stamp it too, or a locally
    built deb leaves the file of the build before in place and stale tabs never reload."""
    s = (PKG / "build-deb.sh").read_text()
    assert '> "$BUILD/opt/ocd-core/VERSION"' in s


def test_local_deb_build_takes_model_json_from_data_when_the_ci_folder_is_absent():
    """A clone puts the published MODEL.json in data/; the local packager must read it there
    when packaging/ocd-core/model/MODEL.json is not present."""
    s = (PKG / "build-deb.sh").read_text()
    assert '[ -f "$ROOT/data/MODEL.json" ]' in s
    assert 'cp "$ROOT/data/MODEL.json" "$BUILD/opt/ocd-core/data/MODEL.json"' in s


def test_postinst_installs_no_library_and_says_what_the_trainer_will_find():
    """The libraries are the ocd-core-deps package. postinst installs nothing; it only checks
    that they LOAD from that package, so a broken install is loud at install time instead of
    a board that will not start."""
    src = (PKG / "postinst.sh").read_text()
    code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
    assert "pip" not in code and "/opt/ocd-core/wheels" not in code
    assert "PYTHONPATH=$DEPS python3" in code and "DEPS=/usr/lib/ocd-core/pydeps" in code
    assert "import onnxruntime, coincurve, pydantic, fastapi, uvicorn, httpx" in code
    assert "WARNING: the libraries in $DEPS do not load" in code
    assert code.count("dpkg-query -W -f='${Version}' ocd-core-deps") == 1


def test_offline_deb_ships_the_model_no_wheels_and_no_calibration():
    """The air-gap artifact is a separate per-arch package, not the daily slim deb."""
    offline = (PKG / "nfpm-offline.yaml").read_text()
    daily = (PKG / "nfpm.yaml").read_text()
    assert "name: ocd-core-offline" in offline
    assert "arch: ${PKG_ARCH}" in offline
    assert "dst: /opt/ocd-core/data/tipnet.onnx" in offline
    # no wheelhouse: the libraries are ocd-core-deps (packaging/pydeps)
    assert "wheels" not in "\n".join(l for l in offline.splitlines() if not l.lstrip().startswith("#"))
    assert "src: data/calibration" not in offline
    # The daily deb stays arch:all; it ships the model too.
    assert "arch: all" in daily
    assert "src: data/calibration" not in daily


def test_env_default_says_the_deb_ships_the_model_it_points_at():
    text = (PKG / "env.default").read_text()
    assert "DT_EXTRA=--model-weights /opt/ocd-core/data/tipnet.onnx" in text
    assert "The deb ships this file" in text and "does NOT bundle weights" not in text


def test_env_default_is_offline_by_default_and_unit_handles_empty_central_url():
    """Open-source / fresh package installs must be offline by default (no silent auto-upload),
    and the systemd unit must pass --central-url= with '=' so an unset/empty DT_CENTRAL_URL
    never swallows $DT_EXTRA."""
    text = (PKG / "env.default").read_text()
    assert not re.search(r"^\s*DT_CENTRAL_URL=", text, re.M), \
        "env.default must not enable DT_CENTRAL_URL by default (offline-first)"
    assert not re.search(r"^\s*DT_HUB_URL=", text, re.M), \
        "env.default must not enable DT_HUB_URL by default (offline-first)"
    assert "#DT_CENTRAL_URL=https://ocdarts.com/dataset" in text
    assert "#DT_HUB_URL=https://ocdarts.com" in text
    unit = (PKG / "ocd-core.service").read_text()
    assert "--central-url=${DT_CENTRAL_URL}" in unit


def test_postinst_data_dir_is_group_readable_not_group_writable(tmp_path):
    """Directory write lets any group member replace a 0600 file in the data dir.

    Login users stay in the group so they can list and rsync. The mode is applied on every
    upgrade, so a board left at 2775 is corrected by installing this package.
    """
    src = (PKG / "postinst.sh").read_text()
    assert 'chmod 2750 "$DATA_DIR"' in src
    assert "2775" not in src
    assert "usermod -aG opendarts" in src
    trouble = (PKG.parents[1] / "docs" / "TROUBLESHOOTING.md").read_text()
    assert "`2750`" in trouble
    assert "`2775`" not in trouble

    data = tmp_path / "data"
    data.mkdir()
    data.chmod(0o2775)
    script = "DATA_DIR=%s\nchmod 2750 \"$DATA_DIR\"\n" % data
    ran = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert data.stat().st_mode & 0o7777 == 0o2750


CTL = "/usr/lib/ocd-core/autodarts-ctl"


def test_unit_hands_autodarts_over_through_autodarts_ctl():
    """autodarts v2 is a systemd USER unit: `sudo systemctl stop autodarts` says "not loaded" and
    v2 keeps the cameras, so the board would start blind. Every hand-off goes through the helper,
    and every build ships the helper at the path the unit and the sudoers grant name."""
    unit = (PKG / "ocd-core.service").read_text()
    assert "ExecStartPre=-/usr/bin/sudo %s stop" % CTL in unit
    assert "ExecStopPost=-/usr/bin/sudo %s start" % CTL in unit
    assert not re.search(r"^Exec\S*=.*systemctl (stop|start|restart) autodarts", unit, re.M)
    grant = next(l for l in (PKG / "sudoers").read_text().splitlines() if l.startswith("opendarts "))
    assert CTL + " start" in grant and CTL + " stop" in grant
    for build in ("nfpm.yaml", "nfpm-offline.yaml"):
        y = (PKG / build).read_text()
        assert "src: packaging/ocd-dartswitch/autodarts-ctl\n    dst: %s" % CTL in y, build
    # A comment can contain the path without installing anything. The install
    # has to be a command of its own.
    build_deb = (PKG / "build-deb.sh").read_text()
    commands = [
        re.sub(r"\s+#.*", "", line).strip()
        for line in build_deb.splitlines()
    ]
    assert 'install -Dm755 "$PKG/../ocd-dartswitch/autodarts-ctl" "$BUILD/usr/lib/ocd-core/autodarts-ctl"' in commands
    # ocd-dartswitch ships the same script at ITS path — two packages must never own one file
    sw = (PKG.parent / "ocd-dartswitch" / "nfpm.yaml").read_text()
    assert CTL not in sw


def _nfpm_depends(name: str) -> list[str]:
    """The `depends:` list of an nfpm yaml (comments stripped), without needing PyYAML."""
    lines = (PKG / name).read_text().splitlines()
    i = lines.index("depends:")
    out = []
    for line in lines[i + 1:]:
        m = re.match(r"^  - ([^#\n]+?)\s*(?:#.*)?$", line)       # the whole entry: a version bound counts
        if not m:
            break
        out.append(m.group(1))
    return out


def _build_deb_depends() -> list[str]:
    m = re.search(r"^Depends: (.+)$", (PKG / "build-deb.sh").read_text(), re.M)
    assert m, "build-deb.sh has no Depends: line"
    return [d.strip() for d in m.group(1).split(",")]


def test_the_three_depends_lists_agree():
    """The runtime Depends is hand-copied into nfpm.yaml, nfpm-offline.yaml and build-deb.sh.
    A dependency added to one build and not the others ships a board that fails only when it
    installs from THAT build."""
    online = _nfpm_depends("nfpm.yaml")
    assert online, "parsed no depends from nfpm.yaml"
    assert _nfpm_depends("nfpm-offline.yaml") == online
    assert _build_deb_depends() == online


def test_no_shipped_runtime_module_imports_pil():
    """python3-pil was dropped from the Depends (no shipped production module used it). If rig
    code starts importing PIL, put the dependency back in all three lists — this test names it."""
    root = PKG.parents[1]
    nfpm = (PKG / "nfpm.yaml").read_text()
    shipped_dirs = re.findall(r"^  - src: (\w+)\s*$", nfpm, re.M)
    shipped_model_files = re.findall(r"^  - src: (model/[\w.]+\.py)\s*$", nfpm, re.M)
    assert {"trainer", "calibration"} <= set(shipped_dirs), shipped_dirs
    assert "model/infer.py" in shipped_model_files, shipped_model_files
    # dev-time only: the click-to-label tool and the certified-dataset loader (a lazy import,
    # reached only from repo tooling that reads data/certified, which no deb ships)
    allowed = {"calibration/io_util.py",
               "trainer/jpeg_canary/make_canary.py"}  # generator, not imported by the board
    # A labelling tool the published tree does not ship may import PIL.
    for extra in (root / "calibration").glob("click_*.py"):
        allowed.add(extra.relative_to(root).as_posix())
    py_files = [p for d in shipped_dirs for p in (root / d).rglob("*.py")]
    py_files += [root / rel for rel in shipped_model_files]
    offenders = []
    for p in py_files:
        rel = p.relative_to(root).as_posix()
        if "/tests/" in rel or rel in allowed:
            continue
        if re.search(r"^\s*(from PIL\b|import PIL\b)", p.read_text(errors="replace"), re.M):
            offenders.append(rel)
    assert not offenders, "imports PIL but python3-pil is not a Depends: %s" % offenders
    assert "python3-pil" not in _nfpm_depends("nfpm.yaml")


# nfpm resolves src from open-dart-detection/. NOTICE and LICENSING.md sit at
# the repository root. MODEL_LICENSE.md sits beside INSTALL.md.
_LICENSE_SHIPPED = (
    ("/opt/ocd-core/data/MODEL_LICENSE.md", ("MODEL_LICENSE.md",)),
    ("/opt/ocd-core/LICENSING.md", ("../LICENSING.md",)),
    ("/opt/ocd-core/NOTICE", ("../NOTICE",)),
    ("/opt/ocd-core/LICENSE-MIT", ("LICENSE-MIT",)),
    ("/opt/ocd-core/LICENSE-APACHE", ("LICENSE-APACHE",)),
    ("/opt/ocd-core/licenses/tailwindcss-MIT.txt", ("packaging/ocd-core/licenses/tailwindcss-MIT.txt",)),
    ("/opt/ocd-core/licenses/vite-MIT.txt", ("packaging/ocd-core/licenses/vite-MIT.txt",)),
    ("/opt/ocd-core/licenses/OFL-Bungee.txt", ("packaging/ocd-core/licenses/OFL-Bungee.txt",)),
    ("/opt/ocd-core/licenses/OFL-AtkinsonHyperlegible.txt", ("packaging/ocd-core/licenses/OFL-AtkinsonHyperlegible.txt",)),
)


def _stage_root_notice():
    """The development checkout keeps the notice beside the package. Place it
    at the repository root so the package paths resolve. A published tree
    already has the root file."""
    odd = PKG.parents[1]
    stage = odd.parent / "scripts" / "stage_public_licenses.sh"
    if stage.is_file() and not (odd.parent / "NOTICE").is_file():
        subprocess.run(["sh", str(stage)], check=True)


def _src_installed_to(text, dst):
    """src of the content entry whose next line installs to dst."""
    found = re.search(r"^  - src: (\S+)\n    dst: %s$" % re.escape(dst), text, re.M)
    assert found, "no content entry ships %s" % dst
    return found.group(1)


def _assert_licenses_resolve(text, build):
    odd = PKG.parents[1]
    for dst, allowed in _LICENSE_SHIPPED:
        src = _src_installed_to(text, dst)
        assert src in allowed, "%s ships %s from %r" % (build, dst, src)
        assert (odd / src).is_file(), "%s: %s is not a file" % (build, src)


def test_debs_ship_serving_model_closure_no_training_and_model_license():
    """Official packages ship only the runtime ONNX serving closure under model/ (no training
    scripts, no labeling/), and include MODEL_LICENSE.md right beside the .onnx weights.
    The licence texts the package reads sit at the paths the package files name."""
    want_model = {
        "model/__init__.py",
        "model/constants.py",
        "model/paths.py",
        "model/infer.py",
        "model/geometry_tip.py",
        "model/ring_fit.py",
        "model/wire_crops.py",
    }
    for build in ("nfpm.yaml", "nfpm-offline.yaml"):
        text = (PKG / build).read_text()
        assert not re.search(r"^  - src: labeling\s*$", text, re.M), "%s still ships labeling/" % build
        assert not re.search(r"^  - src: model\s*$", text, re.M), "%s still ships all of model/" % build
        assert "model/train.py" not in text, "%s ships model/train.py" % build
        got_model = set(re.findall(r"^  - src: (model/[\w.]+\.py)\s*$", text, re.M))
        assert got_model == want_model, "%s model files drift: %s" % (build, got_model)
        _stage_root_notice()
        _assert_licenses_resolve(text, build)
    deb_sh = (PKG / "build-deb.sh").read_text()
    assert "for d in trainer calibration;" in deb_sh
    assert "labeling" not in deb_sh
    assert "MODEL_LICENSE.md" in deb_sh
    assert "ocd-core-caller.service" in deb_sh
    assert "caller-user" in deb_sh
    assert "wire_refiner.onnx" in deb_sh and "percam_tipnet.onnx" in deb_sh


def test_link_shipped_licenses_checks_the_root_texts(tmp_path):
    """The package reads NOTICE and LICENSING.md from the repository root.
    A missing root text fails the check."""
    import os
    script = PKG / "link-shipped-licenses.sh"
    parent = tmp_path / "parent"
    parent.mkdir()
    (parent / "MODEL_LICENSE.md").write_text("parent-model\n")
    (parent / "LICENSING.md").write_text("root-licensing\n")
    (parent / "NOTICE").write_text("parent-notice\n")
    tree = tmp_path / "open-dart-detection"
    tree.mkdir()
    (tree / "MODEL_LICENSE.md").write_text("local-model\n")
    env = dict(os.environ, LICENSE_LINK_ROOT=str(tree), LICENSE_SRC_ROOT=str(parent))
    got = subprocess.run(["sh", str(script)], env=env, capture_output=True, text=True, timeout=10)
    assert got.returncode == 0, got.stderr
    bare_parent = tmp_path / "bare-parent"
    bare_parent.mkdir()
    (bare_parent / "MODEL_LICENSE.md").write_text("only-model\n")
    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / "MODEL_LICENSE.md").write_text("only-model\n")
    env = dict(os.environ, LICENSE_LINK_ROOT=str(bare), LICENSE_SRC_ROOT=str(bare_parent))
    got = subprocess.run(["sh", str(script)], env=env, capture_output=True, text=True, timeout=10)
    assert got.returncode != 0
    assert "LICENSING.md" in got.stderr and "NOTICE" in got.stderr


def test_nfpm_license_sources_exist_in_this_layout():
    """NOTICE at the repository root."""
    _stage_root_notice()
    odd = PKG.parents[1]
    for build in ("nfpm.yaml", "nfpm-offline.yaml"):
        text = (PKG / build).read_text()
        _assert_licenses_resolve(text, build)
        src = _src_installed_to(text, "/opt/ocd-core/NOTICE")
        assert (odd / src).is_file(), "%s: %s is not a file" % (build, src)


def test_shipped_license_fields_and_local_names():
    _stage_root_notice()
    odd = PKG.parents[1]
    for build in ("nfpm.yaml", "nfpm-offline.yaml"):
        _assert_licenses_resolve((PKG / build).read_text(), build)
    sw_nfpm = (odd / "packaging/ocd-dartswitch/nfpm.yaml").read_text()
    for dst, allowed in (
        ("/opt/ocd-dartswitch/LICENSE-MIT", ("LICENSE-MIT",)),
        ("/opt/ocd-dartswitch/LICENSE-APACHE", ("LICENSE-APACHE",)),
        ("/opt/ocd-dartswitch/NOTICE", ("../NOTICE",)),
    ):
        src = _src_installed_to(sw_nfpm, dst)
        assert src in allowed, "ocd-dartswitch/nfpm.yaml ships %s from %r" % (dst, src)
        assert (odd / src).is_file(), "ocd-dartswitch/nfpm.yaml: %s is not a file" % src
    ui = (odd / "trainer/ui/package.json").read_text()
    assert '"license": "(MIT OR Apache-2.0)"' in ui
    sfx = (odd / "ocd-sfx/packaging/nfpm.yaml").read_text()
    assert 'license: "(MIT OR Apache-2.0) AND CC0-1.0"' in sfx


# --- a data-dir ownership repaired as root before every start ----------------------
OWNER = "/usr/lib/ocd-core/data-owner"


def test_unit_repairs_data_ownership_as_root_before_anything_else():
    unit = (PKG / "ocd-core.service").read_text()
    pre = [l for l in unit.splitlines() if l.startswith("ExecStartPre=")]
    assert pre and pre[0].startswith("ExecStartPre=-+%s " % OWNER), (
        "the repair must run FIRST, as root (+), and never fail the start (-)")


def test_local_deb_leaves_out_ui_sources_and_gates_calibration():
    build = (PKG / "build-deb.sh").read_text()
    assert 'rm -rf "$BUILD/opt/ocd-core/trainer/ui"' in build
    assert 'DT_BUNDLE_CALIBRATION' in build
    assert 'if [ "${DT_BUNDLE_CALIBRATION:-}" = 1 ]; then' in build
    # The copy of a camera file sits inside that gate, not above it.
    gate = build.index('if [ "${DT_BUNDLE_CALIBRATION:-}" = 1 ]; then')
    copy = build.index('data/calibration/cam$n/calibration.json')
    assert copy > gate


def test_every_build_ships_data_owner():
    for build in ("nfpm.yaml", "nfpm-offline.yaml"):
        assert "dst: %s" % OWNER in (PKG / build).read_text(), build
    assert "$BUILD%s" % OWNER in (PKG / "build-deb.sh").read_text()


def test_data_owner_logs_and_hands_back_foreign_files(tmp_path):
    data = tmp_path / "data"
    (data / "identities").mkdir(parents=True)
    for f in ("stats.db", "stats.db-wal", "identities/p.nsec"):
        (data / f).write_text("")
    stub = tmp_path / "bin"
    stub.mkdir()
    log = tmp_path / "chowned"
    (stub / "chown").write_text('#!/bin/sh\nshift 2\nfor f; do echo "$f" >> %s; done\n' % log)
    (stub / "chown").chmod(0o755)
    # an owner that is NOT whoever runs the test, so every file is "foreign" — root on a workstation,
    # nobody in CI (which runs as root: with owner=root the script rightly finds nothing to fix)
    import os
    owner = "nobody" if os.geteuid() == 0 else "root"
    env = {"PATH": "%s:/usr/bin:/bin" % stub, "DT_DATA_OWNER": owner}
    out = subprocess.run(["python3", str(PKG / "data-owner.py"), str(data)], env=env,
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0
    # Without root the helper cannot chown; it still logs each foreign file it would hand back.
    assert "stats.db-wal was owned by" in out.stdout


def test_data_owner_never_fails_on_a_missing_dir(tmp_path):
    out = subprocess.run(["python3", str(PKG / "data-owner.py"), str(tmp_path / "nope")],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0


def _run_launcher(tmp_path, conf=None):
    """ocd-core.sh with stub sudo/systemctl/hostname; the settings path points into tmp."""
    import os
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in (("sudo", "exit 0"), ("systemctl", "exit 0"), ("hostname", "echo 10.0.0.5")):
        stub = bindir / name
        stub.write_text("#!/bin/sh\n%s\n" % body)
        stub.chmod(0o755)
    conf_path = tmp_path / "config.env"
    if conf is not None:
        conf_path.write_text(conf)
    env = {"PATH": "%s:%s" % (bindir, os.environ["PATH"]), "DT_SUDO": "", "DT_CONF": str(conf_path)}
    return subprocess.run(["bash", str(PKG / "ocd-core.sh")], env=env, capture_output=True, text=True)


@pytest.mark.parametrize("conf,port", [
    ("DT_CENTRAL_TOKEN=x\nDT_PORT=8790\n", "8790"),
    ("DT_PLAYER=a\n", "8788"),                                 # no DT_PORT: the default
    (None, "8788"),                                            # no settings file at all
])
def test_the_launcher_prints_the_port_and_nothing_on_stderr(tmp_path, conf, port):
    r = _run_launcher(tmp_path, conf)
    assert r.returncode == 0
    assert "Tablet:  http://10.0.0.5:%s\n" % port in r.stdout
    assert r.stderr == "", "a missing settings file must not print a sed error"
    assert "DT_CENTRAL_TOKEN" not in r.stdout and "x\n" not in r.stdout.split("Tablet")[0]


def test_the_launcher_reads_the_one_settings_file():
    text = (PKG / "ocd-core.sh").read_text()
    assert 'DT_CONF="${DT_CONF:-%s}"' % CONF in text
    assert re.findall(r"read_(?:port|rig) (\S+)", text) == ['"$DT_CONF")', '"$DT_CONF")']
    assert '[ -r "$1" ]' in text
    assert "Open Core Darts starting" in text


def _run_admin_reset(tmp_path, uid, *args, conf=None):
    return _run_as_board(tmp_path, uid, "admin-reset", *args, conf=conf)


def _run_as_board(tmp_path, uid, command, *args, conf=None):
    """ocd-core.sh COMMAND … with stub id/sudo/systemctl: sudo prints what it would run."""
    import os
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in (("id", "echo %s" % uid), ("sudo", 'echo "SUDO $*"'),
                       ("systemctl", "echo SYSTEMCTL >&2; exit 1"), ("hostname", "echo 10.0.0.5")):
        stub = bindir / name
        stub.write_text("#!/bin/sh\n%s\n" % body)
        stub.chmod(0o755)
    conf_path = tmp_path / "config.env"
    if conf is not None:
        conf_path.write_text(conf)
    env = {"PATH": "%s:%s" % (bindir, os.environ["PATH"]), "DT_SUDO": "", "DT_CONF": str(conf_path)}
    return subprocess.run(["bash", str(PKG / "ocd-core.sh"), command, *args], env=env,
                          capture_output=True, text=True)


def test_export_results_reads_the_boards_data_as_opendarts(tmp_path):
    """`sudo ocd-core export-results > results.jsonl`: nothing but results may reach the file, so the
    script itself prints nothing, and the trainer is never started."""
    r = _run_as_board(tmp_path, 0, "export-results")
    unit = (PKG / "ocd-core.service").read_text()
    pypath = next(x for x in unit.splitlines() if x.startswith("Environment=PYTHONPATH=")).split("=", 2)[2]
    assert r.returncode == 0, r.stderr
    assert r.stdout == ("SUDO -u opendarts env -C /opt/ocd-core PYTHONPATH=%s "
                        "python3 -m trainer.indexer export --data /var/lib/ocd-core\n" % pypath)
    assert r.stderr == ""


def test_export_results_without_root_says_the_whole_command(tmp_path):
    r = _run_as_board(tmp_path, 1000, "export-results")
    assert r.returncode == 1 and r.stdout == ""
    assert "sudo ocd-core export-results > results.jsonl" in r.stderr


def test_a_word_the_command_does_not_know_starts_nothing(tmp_path):
    """A slip in the name of a command must not stop autodarts and start the board."""
    r = _run_as_board(tmp_path, 0, "export-result")
    assert r.returncode == 2 and "SYSTEMCTL" not in r.stderr and "SUDO" not in r.stdout
    assert "admin-reset" in r.stderr and "export-results" in r.stderr


def test_admin_reset_runs_as_opendarts_with_the_services_pythonpath(tmp_path):
    """`sudo ocd-core admin-reset …` runs the reset as opendarts on the data dir,
    with the unit's PYTHONPATH (pydeps included: without the identity module the pick reads "no
    owner"), and never starts the trainer."""
    r = _run_admin_reset(tmp_path, 0, "--show")
    assert r.returncode == 0, r.stderr
    unit = (PKG / "ocd-core.service").read_text()
    pypath = next(x for x in unit.splitlines() if x.startswith("Environment=PYTHONPATH=")).split("=", 2)[2]
    assert r.stdout.strip() == ("SUDO -u opendarts env -C /opt/ocd-core PYTHONPATH=%s "
                                "python3 -m trainer.admin_reset "
                                "--out-dir /var/lib/ocd-core --show" % pypath)
    assert "SYSTEMCTL" not in r.stderr
    wrapper = (PKG / "ocd-core.sh").read_text()
    assert "env -C /opt/ocd-core" in wrapper
    assert "python3 -m trainer.admin_reset" in wrapper


def test_admin_reset_refuses_without_root(tmp_path):
    r = _run_admin_reset(tmp_path, 1000, "--clear-pins")
    assert r.returncode == 1
    assert "sudo ocd-core admin-reset" in r.stderr
    assert "SUDO" not in r.stdout


def test_admin_reset_passes_the_boards_id_from_the_config(tmp_path):
    """An explicit DT_RIG_ID decides which household passes are this board's: the reset reads that
    one line (never the token) and passes it on."""
    r = _run_admin_reset(tmp_path, 0, "--show", conf="DT_CENTRAL_TOKEN=secret\nDT_RIG_ID=seat-n2\n")
    assert r.returncode == 0, r.stderr
    assert "--out-dir /var/lib/ocd-core --rig-id seat-n2 --show" in r.stdout
    assert "secret" not in r.stdout


def test_admin_reset_wrapper_still_passes_the_configured_rig_id():
    """The launcher hands the config value through; resolving `auto` is the reset's job."""
    text = (PKG / "ocd-core.sh").read_text()
    assert "DT_RIG_ID=" in text
    assert '--rig-id "$rig"' in text


# Specifiers systemd expands on purpose. A literal percent in a unit is written %%.
_UNIT_SPECIFIERS = frozenset("iIhHnNpPfFuUbBvV%")
_EXEC_LINE = re.compile(r"^(ExecStart|ExecStartPre|ExecStartPost|ExecStop|ExecStopPost)=(.*)$")


def _shipped_units():
    root = PKG.parents[1]
    found = []
    for folder in (
        root / "packaging" / "ocd-core",
        root / "packaging" / "ocd-dartswitch",
        root / "ocd-wled" / "packaging",
        root / "ocd-wled",
    ):
        found.extend(sorted(folder.glob("*.service")))
    return found


def _systemd_percent(text: str) -> str:
    """What systemd hands to the command: %% becomes %, %s becomes the user's shell."""
    out = []
    i = 0
    while i < len(text):
        if text[i] == "%" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt == "%":
                out.append("%")
                i += 2
                continue
            if nxt == "s":
                out.append("/bin/bash")
                i += 2
                continue
            out.append("%" + nxt)
            i += 2
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def test_shipped_units_have_no_stray_percent_specifiers():
    """%s in a unit is the user's shell. A literal percent must be written %%."""
    stray = []
    for unit in _shipped_units():
        for n, line in enumerate(unit.read_text().splitlines(), 1):
            m = _EXEC_LINE.match(line)
            if not m:
                continue
            body = m.group(2)
            i = 0
            while i < len(body):
                if body[i] != "%":
                    i += 1
                    continue
                if i + 1 >= len(body):
                    stray.append("%s:%d trailing %%" % (unit.name, n))
                    break
                nxt = body[i + 1]
                if nxt not in _UNIT_SPECIFIERS:
                    stray.append("%s:%d %%%s" % (unit.name, n, nxt))
                i += 2
    assert stray == []


def _port_refresh_command():
    unit = (PKG / "ocd-core.service").read_text()
    for line in unit.splitlines():
        if "port.env" in line and line.startswith("ExecStartPre="):
            raw = line.split("=", 1)[1]
            raw = raw.lstrip("-+!")
            start = raw.index("'")
            end = raw.rindex("'")
            return raw[start + 1:end]
    raise AssertionError("trainer unit has no port.env refresh")


def test_the_port_refresh_writes_the_configured_port_and_the_default(tmp_path):
    """systemd expands %% to % before sh sees the command. The speaker then reads DT_PORT."""
    cmd = _systemd_percent(_port_refresh_command())
    assert "/opt/" not in cmd, "the port comes from the settings file only"
    etc = tmp_path / "etc"
    port_dir = tmp_path / "port"
    etc.mkdir()
    port_dir.mkdir()
    cmd = (cmd
           .replace("/etc/ocd-core/config.env", str(etc / "config.env"))
           .replace("/etc/ocd-core/port.env", str(port_dir / "port.env")))
    (etc / "config.env").write_text("DT_PORT=8800\n")
    ran = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert (port_dir / "port.env").read_text() == "DT_PORT=8800\n"
    (etc / "config.env").unlink()
    ran = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert (port_dir / "port.env").read_text() == "DT_PORT=8788\n"
