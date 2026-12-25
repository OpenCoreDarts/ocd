"""The interactive installer stays offline unless the answer is yes, and leaves apt working."""
import os
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "install.sh"
PIN = "49E8C5B69E66A9545B662DB66EA16D4F8E302BCE"


def test_install_prompt_defaults_to_no():
    text = SCRIPT.read_text()
    assert 'Connect to ocdarts.com? [y/N]' in text
    assert "[Y/n]" not in text
    assert '""|[Yy]|[Yy][Ee][Ss])' not in text
    assert "Each player is asked before their throws and board pictures are uploaded." in text
    assert "/etc/ocd-core/config.env" in text


def test_install_pins_the_apt_signing_key_before_the_keyring():
    text = SCRIPT.read_text()
    assert PIN in text
    assert "mktemp" in text
    assert "gpg --show-keys --with-colons" in text
    download = text.index("https://ocdarts.com/apt/gpg.key")
    check = text.index("gpg --show-keys --with-colons")
    keyring = text.index("/usr/share/keyrings/ocdarts.gpg")
    assert download < check < keyring
    assert "curl -fsSL https://ocdarts.com/apt/gpg.key |" not in text
    mismatch = text[check:keyring]
    assert "does not match the expected fingerprint" in mismatch
    assert "exit 1" in mismatch


def _code() -> list[str]:
    return [l.strip() for l in SCRIPT.read_text().splitlines()
            if l.strip() and not l.lstrip().startswith("#")]


def test_install_installs_the_board_and_the_switch_by_name():
    """Two fixed names. The installer does not ask apt which name a repository carries: a
    package it cannot install is an error to show, not a reason to pick another. Only what
    this repository installed on the computer before is asked for, and updated first."""
    code = _code()
    installs = [l for l in code if l.startswith("apt-get install")]
    assert installs == ["apt-get install -y -qq gnupg", 'apt-get install -y --only-upgrade "$p"',
                        "apt-get install -y ocd-core ocd-dartswitch"]
    assert [l for l in code if "apt-cache" in l] == ["ours=$(apt-cache policy $manual \\"]
    assert re.findall(r"\b[A-Z]+_PKG\b", SCRIPT.read_text()) == []


def test_install_writes_one_source_file_and_one_keyring():
    text = SCRIPT.read_text()
    assert set(re.findall(r"/etc/apt/sources\.list\.d/([\w.-]+)", text)) == {"ocdarts.list"}
    assert set(re.findall(r"/usr/share/keyrings/([\w.-]+)", text)) == {"ocdarts.gpg"}
    assert "cat > /etc/apt/sources.list.d/ocdarts.list <<EOF\n" in text
    assert ("deb [arch=${ARCH} signed-by=/usr/share/keyrings/ocdarts.gpg] "
            "https://ocdarts.com/apt ${CODENAME} ${COMPONENTS}\n") in text


def test_install_reads_no_other_settings_file():
    text = SCRIPT.read_text()
    assert set(re.findall(r'^[A-Z_]+="(/[^"]+)"$', text, re.M)) == {"/etc/ocd-core/config.env"}


def test_install_closing_text_uses_the_package_names():
    text = SCRIPT.read_text()
    assert "Open Core Darts installed (package: ocd-core)." in text
    assert re.search(r"^  2\. Start it: +ocd-core +#", text, re.M)
    assert "sudo nano /etc/ocd-core/config.env" in text
    # the add-on for online rooms: one install line, then a restart of the board service
    assert re.search(r"^   sudo apt install [a-z-]+ && sudo systemctl restart ocd-core$", text, re.M)


def test_install_opens_the_terminal_instead_of_testing_readable():
    text = SCRIPT.read_text()
    assert "{ : > /dev/tty; } 2>/dev/null" in text
    assert "[ -r /dev/tty ]" not in text


def _key_check_script(key_path: Path) -> str:
    text = SCRIPT.read_text()
    start = text.index("APT_KEY_FPR=")
    end = text.index("gpg --batch --yes --dearmor")
    block = text[start:end]
    block = block.replace("KEY_TMP=$(mktemp)", "KEY_TMP=%s" % key_path)
    lines = []
    for line in block.splitlines():
        if line.startswith("trap ") or "curl " in line or line.startswith("rm -f"):
            continue
        lines.append(line)
    return "\n".join(lines) + "\n"


def test_install_refuses_a_key_file_with_two_primary_keys(tmp_path):
    """The first fingerprint matching is not enough: every primary key in the file is installed."""
    key_path = tmp_path / "gpg.key"
    env = dict(os.environ)
    gpg = shutil.which("gpg")
    if gpg:
        home = tmp_path / "gnupg"
        home.mkdir()
        env["GNUPGHOME"] = str(home)
        for name in ("Ann", "Bob"):
            subprocess.run(
                [gpg, "--batch", "--passphrase", "", "--quick-gen-key", name, "default", "default", "never"],
                env=env, check=True, capture_output=True)
        listed = subprocess.run(
            [gpg, "--batch", "--armor", "--export"],
            env=env, check=True, capture_output=True)
        key_path.write_bytes(listed.stdout)
        colons = subprocess.run(
            [gpg, "--batch", "--show-keys", "--with-colons", str(key_path)],
            env=env, check=True, capture_output=True, text=True)
        first = next(line.split(":")[9] for line in colons.stdout.splitlines()
                     if line.startswith("fpr:"))
        # Pin the first fingerprint so a first-key-only check would accept the file.
    else:
        fake = tmp_path / "bin"
        fake.mkdir()
        stub = fake / "gpg"
        stub.write_text(
            "#!/bin/sh\n"
            "echo 'pub:u:255:22:AAAAAAAAAAAAAAAA:0:0:u::::scESC::::::23::0:'\n"
            "echo 'fpr:::::::::%s:'\n"
            "echo 'pub:u:255:22:BBBBBBBBBBBBBBBB:0:0:u::::scESC::::::23::0:'\n"
            "echo 'fpr:::::::::BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB:'\n"
            % PIN
        )
        stub.chmod(0o755)
        env["PATH"] = "%s:%s" % (fake, env.get("PATH", ""))
        key_path.write_text("two keys\n")

    script = _key_check_script(key_path)
    if gpg:
        script = script.replace(PIN, first)
    ran = subprocess.run(["bash", "-c", script],
                         env=env, capture_output=True, text=True)
    assert ran.returncode != 0
    assert "fingerprint" in (ran.stderr + ran.stdout).lower() or "key" in (ran.stderr + ran.stdout).lower()


# --- the whole script, run the way a person runs it: from a pipe ---------------------------------

TOOLS = ("awk", "bash", "cat", "grep", "mkdir", "mktemp", "rm", "sed", "tr")
STUBS = {
    "dpkg": "echo arm64",
    "curl": 'while [ "$1" != -o ]; do shift; done; echo key > "$2"',
    "gpg": f"""case "$*" in
        *--show-keys*) printf 'pub:u:\\nfpr:::::::::{PIN}:\\n' ;;
        *) while [ "$1" != -o ]; do shift; done; echo keyring > "$2" ;;
    esac""",
    "apt-mark": '[ "$1" = showhold ] && echo "${HELD:-}" || echo "${MANUAL-tool-a}"',
    "systemctl": 'echo "$*" >> "$LOG.systemctl"; [ "$1" != is-active ] || exit "${RUNNING:-3}"',
    # Without a name, `policy` lists the package files instead.
    "apt-cache": """[ $# -gt 1 ] && echo tool-a: || echo "Package files:"
    echo "     500 https://ocdarts.com/apt trixie/main all Packages"
    """,
    # It reads its input like a package that asks a question, and fails for the calls in $FAILING.
    "apt-get": """echo "$*" >> "$LOG"; cat >> "$LOG.input"
    [ -z "${FAILING:-}" ] || ! echo "$*" | grep -Eq -- "$FAILING" || exit 100
    case "$*" in *gnupg*) mv "$LOG.gpg" "${0%/*}/gpg" ;; esac""",
}


def _install(tmp_path, sources=None, failing="", without_gpg=False, args=("--offline",), config=None, **env):
    """Pipe the script into bash with its folders under tmp_path and stand-ins for apt.
    `sources` are files below /etc/apt; the result has them as `.sources` after the run."""
    bin_, etc, log = tmp_path / "bin", tmp_path / "etc", tmp_path / "log"
    (etc / "apt/sources.list.d").mkdir(parents=True, exist_ok=True)
    (etc / "os-release").write_text("VERSION_CODENAME=trixie\n")
    if config is not None:
        (etc / "ocd-core").mkdir()
        (etc / "ocd-core/config.env").write_text(config)
    for name, text in (sources or {}).items():
        (etc / "apt" / name).write_bytes(text.encode())
    bin_.mkdir()
    for name in (*TOOLS, "mv"):
        (bin_ / name).symlink_to(shutil.which(name))
    for name, body in STUBS.items():
        stub = tmp_path / "log.gpg" if name == "gpg" and without_gpg else bin_ / name
        stub.write_text("#!/bin/bash\n%s\n" % body)
        stub.chmod(0o755)
    script = SCRIPT.read_text().replace("/etc/", "%s/" % etc).replace(
        "/usr/share/keyrings", "%s/keyrings" % tmp_path)
    ran = subprocess.run(["bash", "-s", "--", *args], input=script, capture_output=True, text=True,
                         env={"PATH": str(bin_), "LOG": str(log), "FAILING": failing, **env}, timeout=60)
    return SimpleNamespace(
        returncode=ran.returncode, stdout=ran.stdout, stderr=ran.stderr,
        calls=log.read_text().splitlines(), input=(tmp_path / "log.input").read_text(),
        sources={str(p.relative_to(etc / "apt")): p.read_bytes().decode().replace(str(tmp_path), "")
                 for p in sorted((etc / "apt").rglob("*")) if p.is_file()})


INSTALLED = "Open Core Darts installed (package: ocd-core)."
OWN = "sources.list.d/ocdarts.list"
OWN_LINE = "deb [arch=arm64 signed-by=/keyrings/ocdarts.gpg] https://ocdarts.com/apt trixie %s\n"
OTHER = "deb [signed-by=/usr/share/keyrings/other.gpg] https://example.org/apt trixie main beta"


def _off(line):
    return "# replaced by ocdarts.list: " + line


def test_no_command_reads_the_rest_of_the_piped_script(tmp_path):
    """bash reads the script from the pipe while it runs: a package that asks a question would
    take the lines after it as the answer, and the install would end there without an error."""
    ran = _install(tmp_path, without_gpg=True)
    assert ran.input == ""
    assert ran.returncode == 0, ran.stderr
    assert INSTALLED in ran.stdout
    assert [c.split()[-1] for c in ran.calls if " install " in f" {c} "] == ["gnupg", "tool-a", "ocd-dartswitch"]


def test_a_download_that_breaks_off_runs_nothing():
    """bash runs a piped script line by line, so half a script would do half an install."""
    text = SCRIPT.read_text()
    half = text[:text.index("# --- add the ocdarts.com APT repo ---")]
    r = subprocess.run(["bash"], input=half, capture_output=True, text=True)
    assert r.returncode != 0 and r.stdout == ""


def test_an_update_keeps_a_settings_file_the_owner_changed(tmp_path):
    ran = _install(tmp_path, without_gpg=True)
    installs = [c for c in ran.calls if " install " in f" {c} "]
    assert len(installs) == 3
    for call in installs:
        assert "-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold" in call


PARAGRAPH = """{off}Types: deb
URIs: https://ocdarts.com/apt/
Suites: trixie
Components: main{beta}
Signed-By: /usr/share/keyrings/earlier.gpg
"""
WRAPPED = """# the board
types: deb deb-src
uris:
 http://ocdarts.com/apt
suites: trixie
components:
 main{beta}
# in between
{off}signed-by:
 -----BEGIN PGP PUBLIC KEY BLOCK-----
 .
 mQENBF
"""
OFF = "# replaced by ocdarts.list\nEnabled: no\n"
OTHER_PARAGRAPH = """Types: deb
URIs: https://example.org/apt/ https://example.org/ocdarts.com/apt/more
Suites: trixie
Components: main beta
"""
EARLIER = {
    "one-line": "deb [arch=arm64 signed-by=/usr/share/keyrings/earlier.gpg] https://ocdarts.com/apt trixie main{beta}\n",
    "slash": "deb [signed-by=/usr/share/keyrings/earlier.gpg] https://ocdarts.com/apt/ trixie main{beta}\n",
    "tabs": "deb\t[signed-by=/usr/share/keyrings/earlier.gpg]\thttps://ocdarts.com/apt\ttrixie\tmain{beta}\n",
    "options": "  deb [ arch=arm64,amd64 lang=en  signed-by=/usr/share/keyrings/earlier.gpg ]  "
               "http://ocdarts.com/apt  trixie  main{beta}  # the board\n",
    "no options": "deb https://ocdarts.com/apt trixie main{beta}\n",
    "source packages": "deb-src [signed-by=/usr/share/keyrings/earlier.gpg] https://ocdarts.com/apt trixie main{beta}\n",
}


@pytest.mark.parametrize("beta", ["", " beta"], ids=["main", "beta"])
@pytest.mark.parametrize("name", ["sources.list", "sources.list.d/earlier.list"])
@pytest.mark.parametrize("form", EARLIER)
def test_an_earlier_line_for_this_repository_is_switched_off(tmp_path, form, name, beta):
    """apt refuses every command while two entries for one repository name different keyrings."""
    line = EARLIER[form].format(beta=beta)
    before = "# my sources\n" + OTHER + "\n\n%s\t\n#" + line + OTHER   # no line break at the end
    ran = _install(tmp_path, {name: before % line, "sources.list.d/other.list": OTHER})
    assert ran.returncode == 0, ran.stderr
    assert ran.sources == {name: before % _off(line), "sources.list.d/other.list": OTHER,
                           OWN: OWN_LINE % ("main" + beta)}


@pytest.mark.parametrize("beta", ["", " beta"], ids=["main", "beta"])
@pytest.mark.parametrize("form", [PARAGRAPH, WRAPPED], ids=["modernized", "wrapped"])
def test_an_earlier_paragraph_for_this_repository_is_switched_off(tmp_path, form, beta):
    """`apt modernize-sources` turns the one-line form into .sources files."""
    on = "enabled: yes\n" if form is WRAPPED else ""
    before = "# my sources\n\n" + OTHER_PARAGRAPH + "\n%s\n" + OTHER_PARAGRAPH.rstrip("\n")
    ran = _install(tmp_path, {"sources.list.d/earlier.sources": before % form.format(beta=beta, off=on)})
    assert ran.returncode == 0, ran.stderr
    assert ran.sources == {"sources.list.d/earlier.sources": before % form.format(beta=beta, off=OFF),
                           OWN: OWN_LINE % ("main" + beta)}


def test_a_paragraph_shared_with_another_repository_loses_only_this_address(tmp_path):
    text = "Types: deb\nURIs: %shttps://example.org/apt\n %s\nSuites: trixie\nComponents: main beta\n"
    ran = _install(tmp_path, {"sources.list.d/both.sources":
                              text % ("https://ocdarts.com/apt ", "http://ocdarts.com/apt/")})
    assert ran.returncode == 0, ran.stderr
    assert ran.sources == {"sources.list.d/both.sources": text % ("", ""), OWN: OWN_LINE % "main beta"}


def test_an_entry_that_is_off_already_stays_as_it_is_and_does_not_choose_beta(tmp_path):
    off = {"sources.list": "# " + EARLIER["one-line"].format(beta=" beta"),
           "sources.list.d/a.sources": PARAGRAPH.format(beta=" beta", off="Enabled: no\n"),
           "sources.list.d/b.sources": PARAGRAPH.format(beta=" beta", off=OFF)}
    ran = _install(tmp_path, off)
    assert ran.returncode == 0, ran.stderr
    assert ran.sources == {**off, OWN: OWN_LINE % "main"}


def test_a_linked_source_file_stays_a_link_and_a_file_of_someone_else_is_not_written(tmp_path):
    folder = tmp_path / "etc/apt/sources.list.d"
    folder.mkdir(parents=True)
    line = EARLIER["one-line"].format(beta="")
    files = {"earlier.list": line, "other.list": OTHER + " # not https://ocdarts.com/apt trixie main\n",
             "other.sources": OTHER_PARAGRAPH}
    for name, text in files.items():
        (tmp_path / name).write_text(text)
        (folder / name).symlink_to(tmp_path / name)
        (folder / ("plain-" + name)).write_text(text)
    was = {p.name: (p.lstat().st_ino, p.lstat().st_mtime_ns) for p in folder.iterdir()}
    ran = _install(tmp_path)
    assert ran.returncode == 0, ran.stderr
    assert (tmp_path / "earlier.list").read_text() == (folder / "plain-earlier.list").read_text() == _off(line)
    for p in folder.iterdir():
        if p.name not in ("ocdarts.list", "plain-earlier.list"):
            assert (p.lstat().st_ino, p.lstat().st_mtime_ns) == was[p.name], p.name
            assert p.is_symlink() == (not p.name.startswith("plain-")), p.name


BEFORE = {"sources.list": OTHER + "\n" + EARLIER["slash"].format(beta="") + "\n\n",
          "sources.list.d/earlier.sources": PARAGRAPH.format(beta=" beta", off="").rstrip("\n")}


@pytest.mark.parametrize("own", [None, "# mine\n" + OWN_LINE % "main beta" + "\n", ""],
                         ids=["new", "second run", "empty"])
@pytest.mark.parametrize("failing", ["Error-Mode=any .*ocdarts[.]list", "indextargets"],
                         ids=["the list does not load", "apt cannot read its sources"])
def test_a_failed_update_puts_the_sources_back(tmp_path, failing, own):
    """apt-get alone calls a list with a bad signature a warning, keeps the old one and ends well."""
    before = dict(BEFORE) if own is None else {**BEFORE, OWN: own}
    ran = _install(tmp_path, before, failing=failing)
    assert ran.returncode != 0
    assert ran.sources == before
    assert INSTALLED not in ran.stdout
    assert not [c for c in ran.calls if " install " in f" {c} "]
    assert ran.stderr.splitlines() == [
        "Error: apt could not use the ocdarts.com package list, so your apt settings are back as "
        "they were and nothing was installed."]


def test_a_failing_source_of_someone_else_does_not_stop_the_install(tmp_path):
    """Only this repository's own list decides."""
    ran = _install(tmp_path, {"sources.list": OTHER}, failing="update -qq$", without_gpg=True)
    assert ran.returncode == 0, ran.stderr
    assert INSTALLED in ran.stdout
    own = [c for c in ran.calls if " update " in f" {c} " and not c.endswith("update -qq")]
    assert len(own) == 1
    assert "sourcelist=" in own[0] and "/ocdarts.list" in own[0] and "Dir::Etc::sourceparts=-" in own[0]


CONNECTED = "DT_PORT=8788\nDT_CENTRAL_URL=https://example.org/dataset\n  DT_HUB_URL=https://example.org\n#DT_X=1\n"


def test_online_leaves_the_addresses_of_a_connected_board_alone(tmp_path):
    ran = _install(tmp_path, args=["--online"], config=CONNECTED)
    assert (tmp_path / "etc/ocd-core/config.env").read_text() == CONNECTED
    assert "settings stay as they are. To change them, edit" in ran.stdout


@pytest.mark.parametrize("running", [True, False])
def test_offline_disconnects_a_connected_board(tmp_path, running):
    """The service reads its settings when it starts, so a running one starts again."""
    ran = _install(tmp_path, args=["--offline"], config=CONNECTED, RUNNING="0" if running else "3")
    assert ran.returncode == 0, ran.stderr
    assert (tmp_path / "etc/ocd-core/config.env").read_text() == (
        "DT_PORT=8788\n#DT_CENTRAL_URL=https://example.org/dataset\n#  DT_HUB_URL=https://example.org\n#DT_X=1\n"
        "\nDT_DART_ROOM=0\n"), "the online add-on has a built-in address, so it is switched off by name"
    assert "Offline mode (--offline): no throws or images leave your board." in ran.stdout
    calls = (tmp_path / "log.systemctl").read_text().splitlines()
    assert ("restart ocd-core" in calls) == running


TEMPLATE = "DT_PORT=8788\n#DT_CENTRAL_URL=https://ocdarts.com/dataset\n#DT_HUB_URL=https://ocdarts.com\n"


@pytest.mark.parametrize("running", [True, False])
def test_offline_also_switches_the_online_add_on_off_where_no_address_is_set(tmp_path, running):
    """The add-on has a built-in address, so a board without one in its settings can be connected."""
    ran = _install(tmp_path, args=["--offline"], config=TEMPLATE, RUNNING="0" if running else "3")
    assert ran.returncode == 0, ran.stderr
    assert (tmp_path / "etc/ocd-core/config.env").read_text() == TEMPLATE + "\nDT_DART_ROOM=0\n"
    assert "Offline mode (--offline): no throws or images leave your board." in ran.stdout
    calls = (tmp_path / "log.systemctl").read_text().splitlines()
    assert ("restart ocd-core" in calls) == running


@pytest.mark.parametrize("running", [True, False])
def test_online_starts_a_running_board_again(tmp_path, running):
    ran = _install(tmp_path, args=["--online"], config=TEMPLATE, RUNNING="0" if running else "3")
    assert ran.returncode == 0, ran.stderr
    assert "\nDT_HUB_URL=https://ocdarts.com\n" in (tmp_path / "etc/ocd-core/config.env").read_text()
    calls = (tmp_path / "log.systemctl").read_text().splitlines()
    assert ("restart ocd-core" in calls) == running


@pytest.mark.parametrize("empty", ["", '""', "''", "  "])
def test_online_connects_a_board_whose_addresses_are_empty(tmp_path, empty):
    """An empty address is no address: the board is not connected to anything."""
    config = "DT_PORT=8788\nDT_CENTRAL_URL=%s\nDT_HUB_URL=%s\n" % (empty, empty)
    ran = _install(tmp_path, args=["--online"], config=config)
    assert ran.returncode == 0, ran.stderr
    assert (tmp_path / "etc/ocd-core/config.env").read_text() == (
        "DT_PORT=8788\nDT_CENTRAL_URL=https://ocdarts.com/dataset\nDT_HUB_URL=https://ocdarts.com\n")
    assert "Connected to ocdarts.com (--online)" in ran.stdout


def test_a_no_to_the_question_holds_for_an_add_on_that_is_there_already():
    """Without the add-on nothing is written, so that installing it later is all it takes."""
    code = _code()
    no = code[code.index("*)", code.index('case "$REPLY" in')):]
    no = no[:no.index(";;")]
    assert 'if has_online_add_on; then disable_ocdarts_online; fi' in no


def test_online_after_offline_connects_the_board_again(tmp_path):
    off = CONNECTED.replace("DT_C", "#DT_C").replace("  DT_H", "#  DT_H") + "\nDT_DART_ROOM=0\n"
    ran = _install(tmp_path, args=["--online"], config=off)
    assert ran.returncode == 0, ran.stderr
    lines = (tmp_path / "etc/ocd-core/config.env").read_text().splitlines()
    assert "DT_CENTRAL_URL=https://ocdarts.com/dataset" in lines and "DT_HUB_URL=https://ocdarts.com" in lines
    assert "DT_DART_ROOM=0" not in lines


@pytest.mark.parametrize("held", ["ocd-core", "ocd-core\nocd-dartswitch", "tool-a", "ocd-core\ntool-a"])
def test_a_package_on_hold_is_one_clear_sentence(tmp_path, held):
    ran = _install(tmp_path, HELD="tool-b\n" + held, failing="-s install")
    names = held.replace("\n", " ")
    assert ran.returncode != 0
    assert ran.stderr == ("Error: apt does not update a package that is on hold (%s). Run "
                          "'sudo apt-mark unhold %s', then this installer again.\n" % (names, names))
    assert INSTALLED not in ran.stdout
    assert not [c for c in ran.calls if " install -y " in c and " -s " not in c]


def test_a_computer_without_a_package_installed_by_name_gets_the_board(tmp_path):
    ran = _install(tmp_path, MANUAL="")
    assert ran.returncode == 0, ran.stderr
    assert INSTALLED in ran.stdout
    assert not [c for c in ran.calls if "--only-upgrade" in c]


def test_a_hold_with_nothing_to_update_does_not_stop_the_installer(tmp_path):
    ran = _install(tmp_path, HELD="ocd-core")
    assert ran.returncode == 0, ran.stderr
    assert INSTALLED in ran.stdout
