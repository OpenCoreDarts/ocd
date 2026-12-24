"""A package that drops a sudoers grant on purge also drops it on remove."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _postrms():
    found = []
    for path in ROOT.rglob("postrm.sh"):
        if "node_modules" in path.parts or "docs" in path.parts:
            continue
        found.append(path)
    return found


def test_every_postrm_that_removes_sudoers_does_it_on_remove_too():
    checked = 0
    for path in _postrms():
        text = path.read_text()
        if "sudoers" not in text:
            continue
        checked += 1
        assert "remove" in text, "%s removes a sudoers file only on purge" % path
        # purge-only: `[ "$1" = "purge" ]` with no remove beside it
        purge_only = '[ "$1" = "purge" ]' in text and "remove" not in text.split("purge", 1)[0]
        assert not purge_only or "remove" in text
        assert '"remove"' in text or "'remove'" in text or "remove|" in text or "|remove" in text
    assert checked >= 2
