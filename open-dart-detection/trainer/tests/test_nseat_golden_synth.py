import json
from pathlib import Path

from trainer.tests.journal_corpus import SYNTH_SEEDS, journal_digest, synth_journal

GOLD = Path(__file__).parent / "fixtures" / "nseat" / "synth_digests.json"


def test_synth_journals_cover_the_shapes():
    kinds = set()
    bust_dart_positions = set()
    early_pull = False
    for s in SYNTH_SEEDS:
        cfg, players, evs = synth_journal(s)
        assert len(players) == 2
        kinds.add(("legs", cfg["legs_to_win"]))
        kinds.add(("starter", cfg["leg_starter"]))
        kinds.update(("ev", e["type"]) for e in evs)

        dart_in_visit = 0
        for e in evs:
            t = e["type"]
            if t == "throw_committed":
                dart_in_visit += 1
                if e.get("busted"):
                    bust_dart_positions.add(dart_in_visit)
            elif t == "visit_pull":
                if 1 <= dart_in_visit < 3:
                    early_pull = True
                dart_in_visit = 0
            elif t in ("visit_ended", "match_started"):
                dart_in_visit = 0

    assert {
        ("legs", 1), ("legs", 2), ("legs", 3),
        ("starter", 0), ("starter", 1),
        ("ev", "visit_pull"), ("ev", "visit_ended"), ("ev", "starter_resolved"),
    } <= kinds
    assert bust_dart_positions == {1, 2, 3}
    assert early_pull


def test_synth_digests_match_the_baseline():
    gold = json.loads(GOLD.read_text())
    assert gold["baseline"] == "nseat-baseline"
    got = {str(s): journal_digest(*synth_journal(s)) for s in SYNTH_SEEDS}
    assert got == gold["digests"]
