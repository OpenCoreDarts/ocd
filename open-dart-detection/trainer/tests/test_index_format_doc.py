"""docs/INDEX_FORMAT.md against the code: its commands, its sample program and its tables."""
from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import pytest

from trainer import identity
from trainer.boards import X01_STARTS, board_key
from trainer.indexer.__main__ import main
from trainer.indexer.accept import CODES
from trainer.indexer.snapshots import LOWER_IS_BETTER
from trainer.stats.store import StatsStore
from trainer.tests._index_games import ELEVEN, NINE, game, key, leg, pub
from trainer.tests.test_readable_documents import _blocks, _visible

ROOT = Path(__file__).resolve().parents[2]
DOC = (ROOT / "docs" / "INDEX_FORMAT.md").read_text(encoding="utf-8")
ROWS = json.loads((ROOT / "trainer/tests/fixtures/index_vectors.json").read_text(encoding="utf-8"))["rows"]


def _chapter(number: int) -> str:
    return re.split(r"^## \d+\. ", DOC, flags=re.M)[number]


def _first_cells(text: str, header: str) -> list[str]:
    """Every `word` in the first column of the table under this header."""
    table = text[text.index(header):].split("\n\n")[0].splitlines()[2:]
    return [word for line in table for word in re.findall(r"`([^`]+)`", line.split("|")[1])]


def _lists(kind: int) -> list[dict]:
    return [one for row in ROWS for one in row["expect"]["lists"] if one["kind"] == kind]


def test_every_command_on_the_page_works(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    ann = game("board-a", "r1", ["ann", "bob"], [leg(NINE, ELEVEN)], mode="match501")
    Path("players.txt").write_text(pub("ann") + "\n", encoding="utf-8")
    Path("curator.key").write_text(identity.bech32_encode("nsec", key("curator")._secret), encoding="utf-8")
    Path("curator.key").chmod(0o600)
    commands = [line for block in re.findall(r"```bash\n(.*?)```", DOC, re.S) for line in block.splitlines()]
    assert len(commands) == 8
    assert commands.pop(0) == "sudo ocd-core export-results > results.jsonl"
    board = StatsStore(str(tmp_path / "data"))
    board.add_signed_event(ann, received_ts=ann["created_at"])
    board.close()
    assert main(["export", "--data", str(tmp_path / "data")]) == 0
    Path("results.jsonl").write_text(capsys.readouterr().out, encoding="utf-8")
    for number, command in enumerate(commands):
        words = shlex.split(command.replace("$BOARD", pub("board-a")).replace("$CURATOR", pub("curator")))
        assert words[:3] == ["python3", "-m", "trainer.indexer"]
        target = None
        if ">" in words:
            words, target = words[:-2], words[-1]
        if "--out" in words:
            words[words.index("--out") + 1] = "lists-%d" % number
        assert main(words[3:]) == 0, command
        said = capsys.readouterr().out
        if target:
            Path(target).write_text(said, encoding="utf-8")
    assert any((tmp_path / ("lists-%d" % n) / "lb/x01/all/verified.json").is_file() for n in range(len(commands)))


def test_the_sample_program_prints_the_fingerprint(monkeypatch, capsys):
    monkeypatch.chdir(ROOT)
    program = re.findall(r"```python\n(.*?)```", DOC, re.S)
    assert len(program) == 1
    exec(compile(program[0], "INDEX_FORMAT.md", "exec"), {})
    assert ["input_fp", capsys.readouterr().out.strip()] in ROWS[0]["expect"]["lists"][0]["tags"]


def test_the_table_of_reasons_is_the_one_in_the_code():
    rows = re.findall(r"^\| `(\w+)` \| (.*?) \|$", _chapter(2), re.M)
    assert dict(rows) == CODES


def test_the_tables_name_every_key():
    assert _first_cells(_chapter(4), "| tag | value |") == [tag[0] for tag in _lists(30701)[0]["tags"]]
    assert set(_first_cells(_chapter(5), "| key | meaning |")) == set(json.loads(_lists(30701)[0]["content"])["rows"][0])
    assert set(_first_cells(_chapter(6), "| key | meaning |")) == set(json.loads(_lists(30702)[0]["content"]))
    assert set(_first_cells(_chapter(7), "| key | meaning |")) == set(json.loads(_lists(30703)[0]["content"])["rows"][0])


def test_the_table_of_boards_names_only_real_ones_and_ranks_them_as_the_code_does():
    x01 = {board_key(start, out, double_in) for start in X01_STARTS for out in ("double", "straight")
           for double_in in (False, True)}
    others = {"x01_finish", "x01_180", "n140", "cricket_score", "cricket_noscore", "cricket_cutthroat"}
    table = _chapter(5)[_chapter(5).index("| board |"):].split("\n\n")[0].splitlines()[2:]
    named = {}
    for line in table:
        cells = line.split("|")
        for board in re.findall(r"`([^`]+)`", cells[1]):
            named[board] = cells[3].strip()
    assert others <= set(named) <= others | x01
    assert {board for board, first in named.items() if first == "the fewest"} == set(named) & LOWER_IS_BETTER


@pytest.mark.parametrize("number, text", _blocks(DOC))
def test_no_block_is_a_wall_of_text(number, text):
    assert len(_visible(text)) <= 220, "line %d" % number
