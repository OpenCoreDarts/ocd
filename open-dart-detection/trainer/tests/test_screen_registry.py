"""The full screens live in lib/screen.ts. The markup stays in index.html.

The registry is the only list: every pane and exit id is an element, the 100dvh rule in
custom.css covers exactly those panes plus the view shells that are not screens (start,
Play, tournaments, the relay error), and nothing outside app/panes.ts shows or hides a pane
root by writing `hidden` or `flex` on it.
"""
import re
from pathlib import Path

TRAINER = Path(__file__).resolve().parents[1]
SCREEN_TS = TRAINER / "ui" / "src" / "lib" / "screen.ts"
CSS = TRAINER / "ui" / "styles" / "custom.css"
HTMLS = (
    TRAINER / "ui" / "index.html",
    TRAINER / "static" / "index.html",
)
# Full-screen shells that are not registered screens (view homes + relay).
NOT_SCREENS = {"start", "play-root", "tournaments-root", "relay-error"}
N_SCREENS = 21
ROW = re.compile(
    r"pane: '([\w-]+)', exit: '([\w-]+)', flex: (true|false)"
    r"(?:, head: \[((?:'[\w-]+'(?:, )?)*)\])?"
)


def _screens():
    rows = ROW.findall(SCREEN_TS.read_text(encoding="utf-8"))
    out = []
    for pane, exit_, flex, head in rows:
        heads = re.findall(r"'([\w-]+)'", head) if head else []
        out.append({"pane": pane, "exit": exit_, "flex": flex == "true", "head": heads})
    return out


def _ids(html: str) -> set[str]:
    return set(re.findall(r'\bid="([\w-]+)"', html))


def test_the_registry_is_twenty_one_screens_each_with_one_exit():
    screens = _screens()
    assert len(screens) == N_SCREENS, [s["pane"] for s in screens]
    panes = [s["pane"] for s in screens]
    exits = [s["exit"] for s in screens]
    assert len(set(panes)) == N_SCREENS
    assert len(set(exits)) == N_SCREENS
    assert set(panes).isdisjoint(NOT_SCREENS)
    assert "bull-screen" not in panes
    assert "play-opts-pane" in panes
    assert "pin-pane" in panes
    # Steps inside a screen, not ways out.
    assert "orient-back" not in exits
    assert "claim-import-back" not in exits
    notes = re.findall(r"^\s*note: '.*',?\s*$", SCREEN_TS.read_text(encoding="utf-8"), re.M)
    assert len(notes) == N_SCREENS


def test_every_pane_exit_and_head_id_is_in_the_built_html():
    screens = _screens()
    wanted = []
    for s in screens:
        wanted.append(s["pane"])
        wanted.append(s["exit"])
        wanted.extend(s["head"])
    for path in HTMLS:
        ids = _ids(path.read_text(encoding="utf-8"))
        missing = [i for i in wanted if i not in ids]
        assert not missing, "%s is missing %s" % (path, missing)


def test_the_dvh_list_is_the_registry_plus_the_view_shells():
    css = CSS.read_text(encoding="utf-8")
    rule = re.search(r"^((?:#[\w-]+,?)+)\{height:100dvh;bottom:auto\}", css, re.M)
    assert rule, "custom.css lacks the 100dvh full-screen-surface rule"
    covered = set(rule.group(1).replace("#", "").split(","))
    panes = {s["pane"] for s in _screens()}
    assert panes == covered - NOT_SCREENS
    assert NOT_SCREENS <= covered
    assert "bull-screen" not in covered


def test_only_apply_pane_writes_hidden_or_flex_on_a_pane_root():
    """A pane file may still read classList.contains('hidden'). Writing it is the registry's job."""
    panes = [s["pane"] for s in _screens()]
    pat = re.compile(
        r"""(?:\$|getElementById)\(\s*['"](%s)['"]\s*\)"""
        r"""\.classList\s*\.\s*(?:add|remove|toggle)\s*\(\s*['"](?:hidden|flex)['"]"""
        % "|".join(re.escape(p) for p in panes)
    )
    bad = []
    for path in (TRAINER / "ui" / "src").rglob("*.ts"):
        text = path.read_text(encoding="utf-8")
        for m in pat.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            bad.append("%s:%d %s" % (path.relative_to(TRAINER), line, m.group(0)[:80]))
    assert not bad, "\n".join(bad)
