"""postinst against a temporary root: the shim gets the shipped presets once, and
nothing else on the board is written, moved or removed."""
import os
import subprocess
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
POSTINST = PKG / "packaging" / "postinst.sh"
SHIPPED = (PKG / "ocd_wled" / "shim" / "presets.json").read_bytes()
STATE = "var/lib/ocd-wled-shim/presets.json"


def _write(root: Path, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _layout(root: Path, *, presets: bytes | None) -> None:
    """What dpkg has unpacked when postinst runs, plus files that are not this package's."""
    _write(root, "etc/ocd-wled.conf", (PKG / "ocd-wled.conf.example").read_bytes())
    _write(root, "etc/ocd-wled-shim.conf", (PKG / "ocd-wled-shim.conf.example").read_bytes())
    _write(root, "opt/ocd-wled/ocd_wled/shim/presets.json", SHIPPED)
    _write(root, "etc/other-lights.conf", b"BRIGHTNESS=7\nWLED_LED_COUNT=9\n")
    _write(root, "etc/systemd/system/other-lights.service",
           b"[Service]\nEnvironment=WLED_LED_COUNT=9\n")
    _write(root, "var/lib/other-lights/presets.json", b'{"9":{"n":"theirs"}}\n')
    if presets is not None:
        _write(root, STATE, presets)


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _run(root: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["OCD_WLED_ROOT"] = str(root)
    return subprocess.run(["bash", str(POSTINST)], capture_output=True, text=True, env=env)


def test_a_first_install_gives_the_shim_the_shipped_presets_and_changes_nothing_else(tmp_path):
    _layout(tmp_path, presets=None)
    before = _tree(tmp_path)
    r = _run(tmp_path)
    assert r.returncode == 0, r.stderr
    after = _tree(tmp_path)
    assert after.pop(STATE) == SHIPPED
    assert after == before


def test_presets_already_on_the_board_stay(tmp_path):
    mine = b'{"1":{"n":"mine"}}\n'
    _layout(tmp_path, presets=mine)
    before = _tree(tmp_path)
    r = _run(tmp_path)
    assert r.returncode == 0, r.stderr
    assert _tree(tmp_path) == before
    assert (tmp_path / STATE).read_bytes() == mine


def test_the_install_says_where_the_logs_are_and_nothing_about_other_services(tmp_path):
    _layout(tmp_path, presets=None)
    r = _run(tmp_path)
    assert r.stdout == "ocd-wled installed. Logs: journalctl -u ocd-wled -f\n"
    assert r.stderr == ""
