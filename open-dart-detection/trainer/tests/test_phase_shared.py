"""The phase table (THROW / PULL / OK? / WAIT / BUST / LEG / OVER) has ONE home:
trainer/ui/src/matchview/phase.ts (the open MatchView). The trainer imports it through the
@ocd/matchview alias; ocdarts.com's match page compiles the same file.
match-page parity guard."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # open-dart-detection/


def test_trainer_has_no_private_phase_table():
    assert not (ROOT / "trainer/ui/src/lib/phase.ts").exists(), \
        "trainer/ui/src/lib/phase.ts is back — the table lives in trainer/ui/src/matchview/phase.ts"
    shared = (ROOT / "trainer/ui/src/matchview/phase.ts").read_text()
    assert "export const PHASE" in shared and "export function phaseFromView" in shared


def test_trainer_imports_phase_from_matchview():
    render = (ROOT / "trainer/ui/src/app/render.ts").read_text()
    glow = (ROOT / "trainer/ui/src/lib/glow.ts").read_text()
    assert "from '../lib/phase'" not in render and "from './phase'" not in glow
    assert "@ocd/matchview" in render and "@ocd/matchview" in glow
