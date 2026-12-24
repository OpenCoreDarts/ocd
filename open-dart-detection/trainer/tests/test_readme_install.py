"""By-hand install docs check the APT key and install the mode switch."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIN = "49E8 C5B6 9E66 A954 5B66  2DB6 6EA1 6D4F 8E30 2BCE"


def test_readme_and_install_md_check_the_key_and_install_ocd_dartswitch():
    for name in ("README.md", "INSTALL.md"):
        text = (ROOT / name).read_text()
        assert "gpg --show-keys" in text, name
        assert PIN in text, name
        assert "apt install ocd-core ocd-dartswitch" in text, name
        assert "curl -fsSL https://ocdarts.com/apt/gpg.key |" not in text, name
