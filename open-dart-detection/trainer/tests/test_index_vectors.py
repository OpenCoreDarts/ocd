"""index_vectors.json: the lists that follow from signed events, for any program that builds them.

The file is append-only. Every row is pinned here by the SHA-256 of its canonical JSON. Never edit
a digest to make a row pass: a change of the format adds rows and raises the version.
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

import pytest

from trainer.indexer.accept import EVERYONE, accept
from trainer.indexer.snapshots import build
from trainer.tests.fixtures import gen_index_vectors

FIXTURE = Path(__file__).parent / "fixtures" / "index_vectors.json"
ROWS = json.loads(FIXTURE.read_text(encoding="utf-8"))["rows"]

FROZEN: dict[str, str] = {
    "one game": "fef9395d40a6d454d6609ed99850d449ebc8d1cd2235a05d89a415cf132e39f6",
    "a match": "e5c854e07e088921b2d85ddedf45ffa2ba1adab1f914daad79730a71a5eaccf9",
    "copies and entries that are no events": "fd60722a99cba786def27a6c505baf334ed20fbf6668f45a2854d47e12452492",
    "two results for one game": "ecda6fab9f8cbb58da7fc46bd915f529b382687f62dbba1769c6031a3cecdc0b",
    "a correction changes the winner": "3be959f9313dbdd1b53bcf1f10665a508518885dbe3d37762514371d21b081d5",
    "a pass that had ended": "f285f6913c9af9d7e94990cf5c11f1cfc24ac9b96af977110269c46f90095687",
    "a key that was retired": "f8ce52de7b1a8b181000204d1fbc088b260e6ee6f20a04d2f9f61db5fce2fcdb",
    "boards on a list": "7abd243277e710ccdf6366008cdc893a6b9f925baf9d1c68532c236c11b0c515",
    "a clock the board did not trust": "a450074b90ef73eeff5d9038f0b19cbc51eb56b61770318390da6a16965a7f2c",
    "a player who is not shown": "3d55089139404cbfc323401c08ccdecea975c7f844a63ffebfbb9fe375dd1791",
    "the same number of darts": "5840f60f99393d843ecb1ef4d77b20bc8df2500ca985f79898829ea9b6a341cd",
    "double in": "ee71504edb6bcded0472b1a5e384c8444106bee4d1b0ae38afa03180b62b0a95",
    "straight out": "407d39b47a164fcc9601e104489eab818811ed3f2f673ae7050189784299008e",
    "cricket cutthroat": "7ece2c321f6bb65049873c6a54fd7b7aca08924e3ab32c2b092665da3c658b4a",
    "a match with 31 legs": "df4b7da683f23df69d96bfd39d8ce74c9572baeb6745299bdc1bfcdad3947606",
    "a bust": "eeea5e1049c814874545f305e8b450c53b20adb147b49931384dd2cc9ae9a08d",
    "midnight in UTC, and week 53": "2a3d01ee02502b245d1d627c3c1c6cd799785f3a4a0991a5a87328284504d10f",
    "a second result signed with a retired key": "f42ef47fc8b12e9f3bed68432a5f659867e85108b1c40e9c32b57e341f04e6a5",
    "an end with an old date": "50bde820831c82a084a73de5562fd746db6cfb5409d896ba4dc46bedf6fe99b8",
    "a board that ends a pass for the past": "6c98f8f97741af83dba3f9614490a3c80b37b4aa650f8958252b6e421ad7e00f",
    "a catch-up round in which both finish": "ee1245253100b3f565c44e3c1ba68a9f85899dd4367638298eb3ffd55be5a02c",
    "ids that name a row of a game": "f79c225bef69b24540d74822835641afe63386ae8d69e4a11ce9e42a284a75ba",
    "two names and one second": "acb7b43cb07aa793081d21a19837815be97952d1ec0dde64ddeda6c8a6702f28",
    "a second event that is no result": "2d7e34454e78db46876c0dcb2ea8893cc64b14ab93a62aeec60e731b5fdb5192",
    "darts after a checkout": "68c9f6b0eb24661b18772e78fef649436705ebedbc9de6b0d3d6617dd7ada3c3",
}


def _digest(row: dict) -> str:
    text = json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def test_no_row_was_changed_or_removed():
    assert {row["name"]: _digest(row) for row in ROWS} == FROZEN
    assert len(ROWS) == len(FROZEN)


def test_the_generator_writes_this_file():
    assert gen_index_vectors.document() == FIXTURE.read_text(encoding="utf-8")


@pytest.mark.parametrize("row", ROWS, ids=[row["name"] for row in ROWS])
def test_the_lists_follow_from_the_events(row):
    events = list(row["events"])
    random.Random(1).shuffle(events)
    done = accept(events, curators=[(key, name) for key, name in row["curators"]],
                  show=EVERYONE if row["show"] == "everyone" else row["show"])
    want = row["expect"]
    assert [[r.root_id, r.view.event_id, r.verified] for r in done.results] == want["results"]
    assert [[one.event_id, one.code] for one in done.refusals] == want["refused"]
    assert done.unreadable == want["unreadable"]
    assert [{"kind": s.kind, "tags": [list(tag) for tag in s.tags], "content": s.content}
            for s in build(done, row["periods"])] == want["lists"]
