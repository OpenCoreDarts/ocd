"""A release quotes the changelog, so a bad extraction must fail rather than ship empty."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "release_notes.py"
sys.path.insert(0, str(ROOT / "scripts"))

from release_notes import extract  # noqa: E402

SAMPLE = """
<div class="row"><dt>0.9.54<span class="rel-ts">2026-08-17 19:37 UTC</span></dt><dd>
  <b>The three dart fields are readable again.</b>
  <ul>
    <li>The &ldquo;dart 1 / 2 / 3&rdquo; captions are gone &mdash; their position already
      says which dart is which.</li>
    <li>&ldquo;See results&rdquo; and &ldquo;Revert pull&rdquo; share one row.</li>
  </ul>
</dd></div>
<div class="row"><dt>0.9.53<span class="rel-ts">2026-08-17 18:43 UTC</span></dt><dd>
  <b>The controls take less of the screen.</b>
  <ul><li>Every control row shares one compact height.</li></ul>
</dd></div>
"""


def test_extracts_only_the_requested_version():
    out = extract("0.9.54", SAMPLE)
    assert "**The three dart fields are readable again.**" in out
    assert "captions are gone" in out
    assert "controls take less" not in out, "bled into the neighbouring entry"


def test_entities_are_decoded_and_wrapping_collapsed():
    out = extract("0.9.54", SAMPLE)
    assert "“dart 1 / 2 / 3” captions are gone — their position already says" in out
    assert "&ldquo;" not in out and "&mdash;" not in out


def test_bullets_become_markdown_list():
    lines = [l for l in extract("0.9.54", SAMPLE).splitlines() if l.startswith("- ")]
    assert len(lines) == 2


def test_release_timestamp_is_carried_through():
    assert "_Released 2026-08-17 19:37 UTC._" in extract("0.9.54", SAMPLE)


def test_missing_version_is_a_hard_error():
    """Better a red pipeline than a Release with an empty description nobody revisits."""
    with pytest.raises(SystemExit):
        extract("9.9.9", SAMPLE)


def test_entry_without_bullets_is_a_hard_error():
    with pytest.raises(SystemExit):
        extract("0.1.0", "<dt>0.1.0</dt><dd><b>headline only</b></dd>")


def test_the_real_changelog_has_notes_for_the_shipping_version():
    """The version in VERSION must be quotable — this is what CI will run."""
    version = (ROOT / "packaging" / "ocd-core" / "VERSION").read_text().strip()
    out = extract(version, (ROOT / "trainer" / "static" / "changelog.html").read_text())
    assert out.strip(), version
    assert out.lstrip().startswith("**"), "release notes should lead with the headline"


def test_cli_runs_end_to_end(tmp_path):
    version = (ROOT / "packaging" / "ocd-core" / "VERSION").read_text().strip()
    dest = tmp_path / "notes.md"
    r = subprocess.run([sys.executable, str(SCRIPT), version, "-o", str(dest)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert dest.read_text().strip()
