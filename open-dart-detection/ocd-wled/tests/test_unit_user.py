"""The LED bridge runs as the trainer's unprivileged user, with the unit hardened."""
from pathlib import Path

UNIT = Path(__file__).resolve().parents[1] / "ocd-wled.service"
POSTINST = Path(__file__).resolve().parents[1] / "packaging" / "postinst.sh"
NFPM = Path(__file__).resolve().parents[1] / "packaging" / "nfpm.yaml"


def test_unit_runs_as_opendarts_with_hardening():
    text = UNIT.read_text()
    assert "User=opendarts" in text
    assert "Group=opendarts" in text
    assert "User=root" not in text
    assert "NoNewPrivileges=yes" in text
    assert "ProtectSystem=strict" in text
    assert "ProtectHome=yes" in text
    assert "PrivateTmp=yes" in text


def test_standalone_install_creates_the_service_user():
    post = POSTINST.read_text()
    nfpm = NFPM.read_text()
    depends = nfpm.split("depends:", 1)[1].split("contents:", 1)[0]
    names = {line.strip().lstrip("-").split()[0] for line in depends.splitlines()
             if line.strip().startswith("-")}
    # The package that creates the user is not a dependency, so this one creates it too.
    assert "ocd-core" not in names
    assert "adduser --system --group --home /var/lib/ocd-core --no-create-home" in post
    assert "opendarts" in post
    assert "adduser" in names
