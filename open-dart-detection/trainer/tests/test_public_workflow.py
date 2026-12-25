"""The public CI runs fixed versions of its building blocks, and no text of a pull request as code."""
import re

from trainer.tests._paths import exported_or_private
from trainer.tests.test_contributing_ruff import OCD, REPO

WORKFLOW = exported_or_private(OCD / ".github" / "workflows" / "ci.yml",
                               REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def test_every_action_is_pinned_to_one_commit():
    """A tag can be moved to other code; a commit cannot."""
    uses = re.findall(r"uses: (.*)", WORKFLOW)
    assert uses
    assert [u for u in uses if not re.fullmatch(r"[\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+", u)] == []


def test_a_script_gets_values_of_the_event_through_its_environment():
    lines = [l.strip() for l in WORKFLOW.splitlines() if "${{ github.event." in l]
    assert lines and all(re.fullmatch(r"[A-Z]+: \$\{\{ github\.event\.[a-z_.]+ \}\}", l) for l in lines)
