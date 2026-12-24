"""The sounds are the import: a changed byte or an extra file fails the check."""
import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]


def _importer():
    spec = importlib.util.spec_from_file_location("import_sfxkit", PKG / "scripts" / "import_sfxkit.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _read(rel: str) -> str:
    return (PKG / rel).read_text()


def test_nfpm_ships_notice():
    y = _read("packaging/nfpm.yaml")
    assert "dst: /opt/ocd-core/plugins/ocd_sfx/NOTICE" in y
    assert "src: ../../NOTICE" in y


def test_version_is_a_deliberate_choice():
    assert _read("VERSION").strip() == "0.1.7"
    assert "\n## 0.1.7 — " in _read("changelog.md")


def _depends(nfpm: str) -> list[str]:
    """The Depends items, comments dropped. Read as text: these tests need no YAML library."""
    block = re.split(r"(?m)^[a-z_]+:", nfpm.split("\ndepends:", 1)[1], maxsplit=1)[0]
    items = [ln.split("#", 1)[0].strip() for ln in block.splitlines()]
    return [ln[1:].strip() for ln in items if ln.startswith("-")]


def test_the_package_lands_in_the_boards_add_on_folder_and_needs_the_board():
    y = _read("packaging/nfpm.yaml")
    assert _depends(y) == ["ocd-core (>= 26.12.2)", "python3"]
    dsts = re.findall(r"(?m)^\s+dst:\s*(\S+)", y)
    assert len(dsts) == 5
    for dst in dsts:
        assert dst.startswith("/opt/ocd-core/plugins/ocd_sfx"), dst
    # No relation to any other package name: this package stands on its own.
    for key in ("provides", "conflicts", "replaces", "breaks", "recommends", "suggests", "overrides"):
        assert key not in re.findall(r"(?m)^([a-z_]+):", y), key


def test_install_and_removal_restart_the_board_only_when_it_is_idle():
    for rel in ("packaging/postinst.sh", "packaging/postrm.sh"):
        sh = _read(rel)
        gate = sh.index("GATE=/usr/lib/ocd-core/autoupdate_gate.py")
        restart = sh.index("systemctl try-restart ocd-core")
        assert gate < sh.index('python3 "$GATE"') < restart, rel
        assert sh.count("systemctl ") == 1, rel
        assert subprocess.run(["bash", "-n", str(PKG / rel)]).returncode == 0


# Names this package must never carry. Built from parts, so this file passes its own check.
_GONE = tuple(a + b for a, b in (
    ("dart-", "trainer"), ("dart-", "switch"), ("dart_", "switch"), ("dart_", "trainer"),
    ("dart-room", ".list"), ("dart-room", ".gpg"), ("/usr/lib/", "opendarts"),
))
# Changelog entries before this version stay as they were written.
_FIRST_CHECKED = (0, 1, 7)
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
    assert len(files) > 20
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


def test_import_check_passes():
    r = subprocess.run(
        [sys.executable, str(PKG / "scripts" / "import_sfxkit.py"), "--check"],
        capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_check_fails_after_a_byte_change(tmp_path):
    dest = tmp_path / "sfx-kit"
    shutil.copytree(PKG / "ocd_sfx" / "vendor" / "sfx-kit", dest)
    wav = next(dest.rglob("*.wav"))
    blob = bytearray(wav.read_bytes())
    blob[-1] ^= 0xFF
    wav.write_bytes(bytes(blob))
    mod = _importer()
    assert mod.check(dest) != 0
    assert mod.check() == 0


def test_check_fails_when_an_extra_file_appears(tmp_path):
    dest = tmp_path / "sfx-kit"
    shutil.copytree(PKG / "ocd_sfx" / "vendor" / "sfx-kit", dest)
    extra = dest / "sounds" / "extra.wav"
    extra.write_bytes(b"not-a-wav")
    assert _importer().check(dest) != 0


