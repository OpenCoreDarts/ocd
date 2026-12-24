"""The player-facing phase language lives in one table (trainer/ui/src/matchview/phase.ts).

setReady (status-bar verb + colour) and glow.ts (edge vignette) both consume it
via @ocd/matchview.
"""
import re
from pathlib import Path

TRAINER = Path(__file__).resolve().parent.parent
ROOT = TRAINER.parent  # open-dart-detection/
UI = TRAINER / "ui" / "src"
PHASE_TS = (UI / "matchview" / "phase.ts").read_text()
GLOW_TS = (UI / "lib" / "glow.ts").read_text()
RENDER_TS = (UI / "app" / "render.ts").read_text()

PHASES = ("idle", "ready", "pulled", "visit", "review", "busy", "bust", "won", "over")
VERBS = ("—", "THROW", "THROW 1", "PULL", "OK?", "WAIT", "BUST", "LEG", "OVER")


def _q(s: str) -> tuple[str, str]:
    """The MatchView uses double quotes; accept either so a style flip isn't a silent miss."""
    return ("'%s'" % s, '"%s"' % s)


def _has(hay: str, needle: str) -> bool:
    a, b = _q(needle)
    return a in hay or b in hay


def _phase_names():
    m = re.search(r"export const PHASE_NAMES = \[([^\]]+)\]", PHASE_TS, re.S)
    assert m, "PHASE_NAMES export missing"
    return tuple(re.findall(r"['\"](\w+)['\"]", m.group(1)))


def test_phase_table_covers_every_named_phase():
    names = _phase_names()
    assert names == PHASES
    for name in PHASES:
        assert re.search(r"\b%s\s*:" % name, PHASE_TS), "PHASE missing row %s" % name


def test_every_setReady_literal_is_a_named_phase():
    """A tenth state added at a call site without a PHASE row is a silent no-glow.
    Scan ALL of ui/src (not a named-file list): a call site added in visit.ts or a
    pane would otherwise bypass exactly the guard this test exists for."""
    src = "\n".join(p.read_text() for p in sorted(UI.rglob("*.ts")))
    calls = set(re.findall(r"setReady\('(\w+)'", src))
    assert calls, "no setReady('…') literals found"
    extra = calls - set(PHASES)
    assert not extra, "setReady states missing from PHASE: %s" % sorted(extra)


def test_consumers_do_not_keep_a_private_map():
    assert "const TOKEN" not in GLOW_TS
    assert "lookupPhase" in GLOW_TS
    assert "lookupPhase" in RENDER_TS
    assert "edge='emerald'" not in RENDER_TS
    assert "themeColor('ok-text')" not in RENDER_TS.split("export function setReady", 1)[1].split(
        "export function renderView", 1)[0]


def test_verbs_are_the_short_ones():
    for verb in VERBS:
        assert _has(PHASE_TS, verb), "PHASE lost verb %r" % verb


def test_visit_bar_and_glow_are_deliberately_split():
    """Status bar is sky (info); glow/LED are yellow (warn). Not a typo."""
    m = re.search(r"visit:\s*\{([^}]+)\}", PHASE_TS)
    assert m, "visit row missing"
    row = m.group(1)
    assert "token: 'info-text'" in row or 'token: "info-text"' in row
    assert "glow: 'warn-text'" in row or 'glow: "warn-text"' in row


def test_busy_holds_the_glow():
    m = re.search(r"busy:\s*\{([^}]+)\}", PHASE_TS)
    assert m, "busy row missing"
    row = m.group(1)
    assert "hold: true" in row
    assert "glow: null" in row
