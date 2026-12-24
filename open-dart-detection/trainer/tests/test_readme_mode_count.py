"""The README mode count is the picker catalog, not the opening phases."""
from pathlib import Path

from trainer.games.registry import pickable_modes
from trainer.tests._paths import exported_or_private

ROOT = Path(__file__).resolve().parents[2]


def test_readme_mode_count_matches_the_picker():
    n = len(pickable_modes())
    board = (ROOT / "README.md").read_text(encoding="utf-8")
    # The published tree keeps this file at the repository root as README.md.
    public_md = exported_or_private(ROOT / "README.public.md", ROOT.parent / "README.md")
    public = public_md.read_text(encoding="utf-8")
    assert "%d game modes" % n in board
    assert "%d **Trainer, Play and Tournament** modes" % n in public
