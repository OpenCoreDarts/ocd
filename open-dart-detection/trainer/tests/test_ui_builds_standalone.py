"""The open trainer UI builds from its own tree.

The hosted page's build is not in this repository. The MatchView model and renderer
the trainer needs live in `trainer/ui/src/matchview/` and `trainer/ui/styles/match-ui.css`.

So nothing under trainer/ui/ may name a tree that is not in this repository: no import,
alias, tsconfig path, CSS import, build script or comment pointing at it. The DOM id
`#match-ui-root` and the `data-mu` attributes are markup names, not paths, and stay.
"""
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
UI = "open-dart-detection/trainer/ui"

# A path into the tree (`match-ui/`, `../match-ui`) or the old package alias.
FORBIDDEN = re.compile(r"(?:^|[^#\w-])match-ui/|\.\./match-ui\b|@ocd/match-ui\b")


def _in_git() -> bool:
    return subprocess.run(["git", "rev-parse", "--git-dir"], cwd=REPO,
                          capture_output=True).returncode == 0


def _tracked_ui_files() -> list[str]:
    if not _in_git():
        # A plain copy of the tree: every file but installed packages and builds.
        skip = {"node_modules", "dist", ".vite"}
        return sorted(p.relative_to(REPO).as_posix() for p in (REPO / UI).rglob("*")
                      if p.is_file() and not skip & set(p.relative_to(REPO / UI).parts))
    out = subprocess.check_output(["git", "ls-files", "--", UI], cwd=REPO, text=True)
    # The tree's own git-tracked files, plus anything new in the work tree that git
    # would add: a guard that only saw HEAD would pass on an uncommitted regression.
    extra = subprocess.check_output(
        ["git", "ls-files", "--others", "--exclude-standard", "--", UI], cwd=REPO, text=True)
    return sorted(set(out.split()) | set(extra.split()))


def test_trainer_ui_never_names_the_proprietary_match_ui_tree():
    hits = []
    for rel in _tracked_ui_files():
        p = REPO / rel
        if not p.is_file():
            continue
        try:
            text = p.read_text()
        except UnicodeDecodeError:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if FORBIDDEN.search(line):
                hits.append("%s:%d: %s" % (rel, n, line.strip()[:120]))
    assert not hits, "trainer/ui names the proprietary match-ui tree:\n" + "\n".join(hits)


def test_guard_pattern_catches_the_real_shapes():
    """The regex is the whole test — prove it bites on the forms that used to exist."""
    for bad in ("import '../../../match-ui/styles/match-ui.css'",
                "resolve(here, '../../match-ui/src/index.ts')",
                "from '@ocd/match-ui'",
                "// see match-ui/src/relay_provider.ts"):
        assert FORBIDDEN.search(bad), bad
    for ok in ('<div id="match-ui-root">', "#match-ui-root .mu-seat{}", "styles/match-ui.css",
               "import '../styles/match-ui.css'", "@ocd/matchview"):
        assert not FORBIDDEN.search(ok), ok


def test_matchview_lives_in_the_open_tree():
    ui = REPO / UI
    for f in ("types.ts", "phase.ts", "dom_render.ts", "from_trainer.ts", "visits_sheet.ts",
              "card_text.ts", "match_stats.ts", "end_match.ts", "crop_wire.ts", "review_hint.ts",
              "thrower_cam.ts"):
        assert (ui / "src" / "matchview" / f).is_file(), f
        # match-ui's copy is generated (git-ignored), never a second tracked original.
        if not _in_git():
            continue
        tracked = subprocess.check_output(
            ["git", "ls-files", "--", "open-dart-detection/match-ui/src/" + f], cwd=REPO, text=True)
        assert not tracked.strip(), "match-ui/src/%s is tracked again — edit the open original" % f
    assert (ui / "styles" / "match-ui.css").is_file()
