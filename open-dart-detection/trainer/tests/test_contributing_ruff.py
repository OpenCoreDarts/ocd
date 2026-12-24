"""CONTRIBUTING names the ruff version CI installs."""
import re
from pathlib import Path

from trainer.tests._paths import exported_or_private

HERE = Path(__file__).resolve()
OCD = HERE.parents[2]
REPO = HERE.parents[3]


def test_contributing_ruff_pin_matches_ci():
    doc = exported_or_private(OCD / "CONTRIBUTING.md", REPO / "CONTRIBUTING.md")
    ci = exported_or_private(OCD / ".github" / "workflows" / "ci.yml",
                             REPO / ".github" / "workflows" / "ci.yml")
    pin = re.search(r"ruff==([0-9.]+)", ci.read_text())
    assert pin, "CI does not pin ruff"
    text = doc.read_text()
    assert "pip install ruff==%s" % pin.group(1) in text
    assert "[ -d trainer ] || cd open-dart-detection" in text
