import gzip
import json
from pathlib import Path

from trainer.tests.journal_corpus import journal_digest

FIX_DIR = Path(__file__).parent / "fixtures" / "nseat"
CORPUS = FIX_DIR / "hub_journals.jsonl.gz"
DIGESTS = FIX_DIR / "hub_digests.json"


def test_hub_journals_replay_as_on_the_baseline():
    gold = json.loads(DIGESTS.read_text())
    assert gold["baseline"] == "nseat-baseline"
    rows = [json.loads(line) for line in gzip.open(CORPUS, "rt", encoding="utf-8")]
    assert {r["id"] for r in rows} == set(gold["digests"]) | set(gold["baseline_diverged"])
    for r in rows:
        if r["id"] in gold["baseline_diverged"]:
            continue  # kept, flagged, not asserted
        got = journal_digest(r["cfg"], r["players"], r["events"])
        assert got == gold["digests"][r["id"]], r["id"]


def test_most_of_the_corpus_is_asserted():
    gold = json.loads(DIGESTS.read_text())
    assert len(gold["digests"]) >= 4 * len(gold["baseline_diverged"])
