"""The checkout installer is a pointer at the package."""
import pathlib
import subprocess

PKG = pathlib.Path(__file__).resolve().parent.parent


def test_install_script_points_at_the_package():
    sh = (PKG / "install.sh").read_text()
    assert "apt install ocd-wled" in sh
    assert subprocess.run(["bash", "-n", str(PKG / "install.sh")]).returncode == 0
