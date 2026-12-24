"""Trainer must consume the shared MatchView (@ocd/matchview) — not a second scoreboard.

Online matches paint via the shared MatchView
renderer. These tests pin the vite alias, the markup contract, and that the
shipped adapter (matchViewFromTrainer) is what the trainer UI imports.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_vite_aliases_the_open_matchview():
    cfg = (ROOT / "ui" / "vite.config.ts").read_text()
    assert "'@ocd/matchview': resolve(here, 'src/matchview/index.ts')" in cfg
    ts = (ROOT / "ui" / "tsconfig.json").read_text()
    assert '"@ocd/matchview": ["./src/matchview/index.ts"]' in ts


def test_trainer_shell_has_the_match_ui_markup_contract():
    html = (ROOT / "ui" / "index.html").read_text()
    assert 'id="match-ui-root"' in html
    assert 'data-mu-seat="0"' in html
    assert 'data-mu-seat="1"' in html
    assert "data-mu='remaining'" in html or 'data-mu="remaining"' in html


def test_online_chrome_imports_the_shipped_adapter():
    src = (ROOT / "ui" / "src" / "lib" / "online" / "online.ts").read_text()
    assert "from '@ocd/matchview'" in src
    assert "matchViewFromTrainer" in src
    assert "renderMatchView" in src
    # Lean /poll omits `online`; flashing the scoreboard off is the same trap
    # syncOnlineChrome already documents. The paint path must share the guard.
    assert "v.online === undefined" in src


def test_online_card_average_reads_in_the_card_ink():
    """the Ø on both online cards was unreadable — the rule painted it
    in the theme's muted grey over the player's colour fill. It inherits the card's ink
    (white on a dark colour, black on a light one), like the remaining score."""
    import re
    css = (ROOT / "ui" / "styles" / "custom.css").read_text()
    m = re.search(r"#match-ui-root \.mu-avg\{([^}]*)\}", css)
    assert m, ".mu-avg rule missing"
    assert "color:inherit" in m.group(1).replace(" ", "")
    assert "ink-muted" not in m.group(1)
