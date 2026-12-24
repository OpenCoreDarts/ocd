import pytest
from trainer.boards import board_key, board_tags, group_hash, Groups


@pytest.mark.parametrize("start,out,key", [
    (501, "double", "x01"),            # legacy home — NO suffix
    (170, "double", "x01_170"),
    (301, "double", "x01_301"),
    (701, "double", "x01_701"),
    (501, "straight", "x01_501_so"),
    (170, "straight", "x01_170_so"),
    (301, "straight", "x01_301_so"),
    (701, "straight", "x01_701_so"),
])
def test_board_key_grammar(start, out, key):
    assert board_key(start, out) == key


def test_group_hash_normalizes():
    assert group_hash("  Nia-League-2026 ") == group_hash("nia-league-2026")
    assert len(group_hash("x")) == 16


def test_groups_store_roundtrip(tmp_path):
    g = Groups(str(tmp_path))
    row = g.add("nia-league-2026", "Nia League")
    assert row["hash"] == group_hash("nia-league-2026") and row["name"] == "Nia League"
    assert Groups(str(tmp_path)).list() == [row]          # persisted
    assert g.add("nia-league-2026", "")["hash"] == row["hash"]
    assert g.list()[0]["name"] == "Nia League"         # empty re-join does not wipe the label
    assert len(g.list()) == 1                             # idempotent by hash
    # Re-join with a new label renames locally (recover from "I typed my player name by mistake")
    renamed = g.add("nia-league-2026", "League night")
    assert renamed["name"] == "League night" and len(g.list()) == 1
    assert g.remove(row["hash"]) is True
    assert g.list() == []


def test_board_tags():
    assert board_tags("seat-n1", [{"hash": "beef", "name": "x"}]) == ["board:seat-n1", "group:beef"]
    assert board_tags(None, []) == []
    assert board_tags("seat-n1", [], extra=["variant:score"]) == ["board:seat-n1", "variant:score"]
    # extras do not duplicate
    assert board_tags("seat-n1", [], extra=["board:seat-n1", "variant:cutthroat"]) == \
        ["board:seat-n1", "variant:cutthroat"]
