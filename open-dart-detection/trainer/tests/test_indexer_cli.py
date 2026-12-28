"""`python3 -m trainer.indexer`: files in, lists out."""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from trainer import identity
from trainer.indexer.__main__ import main
from trainer.ocd_verify import check_board_list, check_event
from trainer.tests._index_games import (
    DAY, ELEVEN, FIFTEEN, NINE, T0, board_list, correction, end_of, game, key, leg, pass_for, pub, random_leg)

ANN = game("board-a", "r1", ["ann"], [leg(NINE)])
BOB = game("board-b", "r2", ["bob"], [leg(ELEVEN)], played=T0 + DAY)
LIST = board_list("curator", "club", ("board-a", 0))


def _nsec(label: str) -> str:
    return identity.bech32_encode("nsec", key(label)._secret)


def _lines(path: Path, *events: object) -> Path:
    path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    return path


def _key_file(tmp_path: Path, text: str | None = None, mode: int = 0o600) -> Path:
    path = tmp_path / "curator.key"
    path.write_text((_nsec("curator") if text is None else text) + "\n", encoding="utf-8")
    path.chmod(mode)
    return path


def _tree(out: Path) -> dict[str, bytes]:
    return {str(p.relative_to(out)): p.read_bytes() for p in sorted(out.rglob("*")) if p.is_file()}


def _build(tmp_path: Path, *args: object, out: str = "out") -> Path:
    assert main(["build", "--out", str(tmp_path / out), *map(str, args)]) == 0
    return tmp_path / out


def _summary(out: Path) -> dict:
    return json.loads((out / "summary.json").read_text(encoding="utf-8"))


# ── reading ─────────────────────────────────────────────────────────────────────────────────
def test_every_form_of_input_gives_the_same_lists(tmp_path):
    one = _lines(tmp_path / "a.jsonl", ANN, BOB)
    array = tmp_path / "b.json"
    array.write_text(json.dumps([BOB, ANN], indent=2), encoding="utf-8")
    archive = tmp_path / "c.ndjson"
    archive.write_text("".join(json.dumps(line) + "\n" for line in [
        {"type": "manifest", "v": 1}, {"type": "event", "event": ANN}, {"type": "event", "event": BOB},
        {"type": "mm", "gid": "r1", "throws": []}, {"type": "game", "gid": "old"}]), encoding="utf-8")
    folder = tmp_path / "folder"
    folder.mkdir()
    _lines(folder / "1.jsonl", ANN)
    _lines(folder / "2.jsonl", BOB)
    single = tmp_path / "ann.json"
    single.write_text(json.dumps(ANN, indent=2), encoding="utf-8")
    want = _tree(_build(tmp_path, "--in", one, "--show-everyone", out="want"))
    assert "lb/x01/all/open.json" in want
    for i, given in enumerate([[array], [archive], [folder], [single, folder / "2.jsonl"], [one, array, folder]]):
        args = [a for path in given for a in ("--in", path)]
        assert _tree(_build(tmp_path, *args, "--show-everyone", out="got%d" % i)) == want


def test_a_line_that_is_no_event_is_counted_and_stops_nothing(tmp_path):
    path = _lines(tmp_path / "in.jsonl", ANN)
    path.write_bytes(path.read_bytes() + b"\n{broken\n\xff\xfe\n[1]\n" + b"[" * 100_000 + b"\n")
    out = _build(tmp_path, "--in", path, "--show-everyone")
    assert _summary(out)["unreadable"] == 4 and _summary(out)["results"] == {"open": 1, "verified": 0}


def test_a_locked_archive_is_named_as_such(tmp_path, capsys):
    path = tmp_path / "mine.ocd-archive"
    path.write_bytes(b"OCDA\x01" + os.urandom(64))
    assert main(["build", "--in", str(path), "--out", str(tmp_path / "out"), "--show-everyone"]) == 1
    assert "mine.ocd-archive is still locked" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_a_file_that_is_not_there_stops_before_anything_is_written(tmp_path, capsys):
    assert main(["build", "--in", str(tmp_path / "no"), "--out", str(tmp_path / "out"), "--show-everyone"]) == 1
    assert "cannot read" in capsys.readouterr().err and not (tmp_path / "out").exists()


# ── what is written ─────────────────────────────────────────────────────────────────────────
def test_the_order_of_the_input_changes_no_byte(tmp_path):
    rng = random.Random(5)
    events = [LIST, *(game(rng.choice(["board-a", "board-b"]), "r%d" % i, [rng.choice(["ann", "bob", "cat"])],
                           [random_leg(rng, 1)], played=T0 + rng.randrange(300) * DAY) for i in range(40))]
    trees = []
    for i in range(3):
        rng.shuffle(events)
        path = _lines(tmp_path / ("in%d.jsonl" % i), *events)
        trees.append(_tree(_build(tmp_path, "--in", path, "--show-everyone", "--curator", pub("curator") + "=club",
                                  "--period", "2026", "--period", "all", out="out%d" % i)))
    assert trees[0] == trees[1] == trees[2] and len(trees[0]) > 20


def test_an_unsigned_list_is_a_kind_its_tags_and_its_content(tmp_path):
    out = _build(tmp_path, "--in", _lines(tmp_path / "in.jsonl", ANN), "--show-everyone")
    raw = (out / "lb/x01/all/open.json").read_bytes()
    evt = json.loads(raw)
    assert set(evt) == {"kind", "tags", "content"} and evt["kind"] == 30701
    assert json.loads(evt["content"])["rows"][0]["value"] == 9
    assert raw == json.dumps(evt, sort_keys=True, ensure_ascii=False).encode() + b"\n"


def test_the_summary_says_what_was_counted_and_what_was_not(tmp_path):
    fixed = correction(ANN, [leg(FIFTEEN)], created=ANN["created_at"] + 60, signer="board-a")
    path = _lines(tmp_path / "in.jsonl", ANN, fixed, BOB, LIST)
    out = _build(tmp_path, "--in", path, "--curator", pub("curator") + "=club", "--show-everyone")
    got = _summary(out)
    assert got["v"] == "1" and got["rules"] == "ocd-rules-1" and got["periods"] == ["all"]
    assert got["results"] == {"open": 2, "verified": 1} and got["held_back"] == 0
    assert got["refused"] == {"replaced": 1} and got["refusals"] == [{"event": ANN["id"], "code": "replaced"}]
    assert got["board_lists"] == [LIST["id"]]
    assert {one["file"] for one in got["lists"]} == set(_tree(out)) - {"summary.json"}
    for one in got["lists"]:
        evt = json.loads((out / one["file"]).read_text(encoding="utf-8"))
        assert ["d", one["d"]] in evt["tags"] and ["input_fp", one["input_fp"]] in evt["tags"]


def test_the_summary_names_the_end_that_kept_a_game_out(tmp_path):
    """A player can sign an end with an old date. The reader has to be able to find it."""
    end = end_of(pass_for("ann", "board-a"), by="ann", created=T0 - 1)
    out = _build(tmp_path, "--in", _lines(tmp_path / "in.jsonl", ANN, end, BOB), "--show-everyone")
    assert _summary(out)["refusals"] == [{"event": ANN["id"], "code": "ended", "by": end["id"]}]


@pytest.mark.parametrize("write", [str, lambda pk: identity.bech32_encode("npub", bytes.fromhex(pk))])
def test_only_the_players_in_the_file_are_shown(tmp_path, write):
    show = tmp_path / "show.txt"
    show.write_text("# may be shown\n\n%s  # Ann\n" % write(pub("ann")), encoding="utf-8")
    out = _build(tmp_path, "--in", _lines(tmp_path / "in.jsonl", ANN, BOB), "--show", show)
    assert _summary(out)["held_back"] == 1
    for data in _tree(out).values():
        assert pub("bob").encode() not in data and b"Bob" not in data
    assert "ps/%s/all/open.json" % pub("ann") in _tree(out)


def test_without_a_word_about_players_nobody_is_shown(tmp_path, capsys):
    out = _build(tmp_path, "--in", _lines(tmp_path / "in.jsonl", ANN, BOB))
    assert set(_tree(out)) == {"summary.json"} and _summary(out)["held_back"] == 2
    assert "--show" in capsys.readouterr().out


def test_an_output_folder_with_something_in_it_is_left_alone(tmp_path, capsys):
    path = _lines(tmp_path / "in.jsonl", ANN)
    out = _build(tmp_path, "--in", path, "--show-everyone")
    before = _tree(out)
    assert main(["build", "--in", str(path), "--out", str(out)]) == 1
    assert "is not empty" in capsys.readouterr().err and _tree(out) == before


def test_an_empty_folder_will_do_and_a_file_will_not(tmp_path, capsys):
    path = _lines(tmp_path / "in.jsonl", ANN)
    (tmp_path / "empty").mkdir()
    assert (_build(tmp_path, "--in", path, "--show-everyone", out="empty") / "summary.json").is_file()
    before = path.read_bytes()
    assert main(["build", "--in", str(path), "--out", str(path)]) == 1
    assert "not empty" in capsys.readouterr().err and path.read_bytes() == before


def test_a_name_is_written_as_itself(tmp_path):
    evt = game("board-a", "r1", [pass_for("ann", "board-a", name="Zoë")], [leg(NINE)])
    out = _build(tmp_path, "--in", _lines(tmp_path / "in.jsonl", evt), "--show-everyone")
    assert "Zoë".encode() in (out / "lb/x01/all/open.json").read_bytes()


@pytest.mark.parametrize("args", [
    [], ["build", "--out", "x"], ["build", "--in", "x"], ["build", "--in", "x", "--out", "y", "--show", "z", "--show-everyone"],
    ["lists"], ["lists", "check"], ["lists", "make", "--name", "club"], ["lists", "make", "--sign-key", "x"]])
def test_a_command_that_lacks_a_word_explains_itself(capsys, args):
    with pytest.raises(SystemExit) as stopped:
        main(args)
    assert stopped.value.code == 2 and "usage:" in capsys.readouterr().err


# ── signing ─────────────────────────────────────────────────────────────────────────────────
def test_signed_lists_carry_a_valid_signature(tmp_path, capsys):
    path = _lines(tmp_path / "in.jsonl", ANN)
    out = _build(tmp_path, "--in", path, "--show-everyone", "--sign-key", _key_file(tmp_path))
    plain = _build(tmp_path, "--in", path, "--show-everyone", out="plain")
    for one in _summary(out)["lists"]:
        evt = json.loads((out / one["file"]).read_text(encoding="utf-8"))
        assert check_event(evt, kinds={30701, 30702, 30703})["pubkey"] == pub("curator")
        unsigned = json.loads((plain / one["file"]).read_text(encoding="utf-8"))
        assert {k: evt[k] for k in unsigned} == unsigned
    said = capsys.readouterr()
    everything = said.out + said.err + "".join(data.decode() for data in _tree(out).values())
    assert _nsec("curator") not in everything and key("curator")._secret.hex() not in everything


@pytest.mark.parametrize("text, mode, says", [
    (None, 0o640, "chmod 600"), (None, 0o604, "chmod 600"), ("nsec1wrong", 0o600, "no valid nsec"),
    ("", 0o600, "no valid nsec"), ("x" * 100_000, 0o600, "no valid nsec")])
def test_a_key_file_that_cannot_be_used_stops_and_shows_nothing_of_it(tmp_path, capsys, text, mode, says):
    path = _key_file(tmp_path, text, mode)
    assert main(["build", "--in", str(_lines(tmp_path / "in.jsonl", ANN)), "--out", str(tmp_path / "out"),
                 "--show-everyone", "--sign-key", str(path)]) == 1
    said = capsys.readouterr()
    assert says in said.err and not (tmp_path / "out").exists()
    held = path.read_text(encoding="utf-8").strip()
    assert not held or held not in said.out + said.err


# ── words on the command line ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("args", [
    ["--curator", "SECRET=club"], ["--curator", "SECRET"], ["--curator", "%s=Big Club"], ["--period", "2026-13"]])
def test_a_wrong_word_stops_and_is_not_repeated(tmp_path, capsys, args):
    args = [a.replace("SECRET", _nsec("ann")).replace("%s", pub("curator")) for a in args]
    assert main(["build", "--in", str(_lines(tmp_path / "in.jsonl", ANN)), "--out", str(tmp_path / "out"), *args]) == 1
    said = capsys.readouterr()
    assert said.err.strip() and _nsec("ann") not in said.out + said.err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("option", ["--sign-key", "--show"])
@pytest.mark.parametrize("pasted", [_nsec("curator"), key("curator")._secret.hex()])
def test_a_key_pasted_where_a_file_belongs_is_not_repeated(tmp_path, capsys, option, pasted):
    path = _lines(tmp_path / "in.jsonl", ANN)
    assert main(["build", "--in", str(path), "--out", str(tmp_path / "out"), option, pasted]) == 1
    said = "".join(capsys.readouterr())
    assert pasted not in said and option in said and "file" in said


@pytest.mark.parametrize("name", ["link-to-nowhere", "in.jsonl/out"])
def test_a_folder_that_cannot_be_written_is_said_in_one_line(tmp_path, capsys, name):
    (tmp_path / "link-to-nowhere").symlink_to(tmp_path / "nowhere")
    path = _lines(tmp_path / "in.jsonl", ANN)
    assert main(["build", "--in", str(path), "--out", str(tmp_path / name), "--show-everyone"]) == 1
    said = capsys.readouterr().err
    assert said.startswith("cannot write to %s: " % (tmp_path / name)) and said.count("\n") == 1


def test_files_with_a_byte_order_mark_are_read(tmp_path):
    """Some editors put one in front of a text file."""
    results, show = tmp_path / "in.jsonl", tmp_path / "show.txt"
    results.write_bytes(b"\xef\xbb\xbf" + (json.dumps(ANN) + "\n").encode())
    show.write_bytes(b"\xef\xbb\xbf" + pub("ann").encode())
    key_file = tmp_path / "curator.key"
    key_file.write_bytes(b"\xef\xbb\xbf" + _nsec("curator").encode())
    key_file.chmod(0o600)
    out = _build(tmp_path, "--in", results, "--show", show, "--sign-key", key_file)
    assert _summary(out)["results"]["open"] == 1 and (out / "lb/x01/all/open.json").is_file()


def test_a_wrong_line_in_the_file_of_players_is_named_by_its_number(tmp_path, capsys):
    show = tmp_path / "show.txt"
    show.write_text("%s\n%s\n" % (pub("ann"), _nsec("bob")), encoding="utf-8")
    assert main(["build", "--in", str(_lines(tmp_path / "in.jsonl", ANN)), "--out", str(tmp_path / "out"),
                 "--show", str(show)]) == 1
    said = capsys.readouterr()
    assert "line 2" in said.err and _nsec("bob") not in said.out + said.err


# ── board lists ─────────────────────────────────────────────────────────────────────────────
def test_a_board_list_is_made_and_checked(tmp_path, capsys):
    a, b = pub("board-a"), pub("board-b")
    assert main(["lists", "make", "--name", "club", "--sign-key", str(_key_file(tmp_path)),
                 "--board", a + ":100", "--board", b + ":100:200", "--board", b + ":300::400"]) == 0
    made = json.loads(capsys.readouterr().out)
    got = check_board_list(made, curator=pub("curator"))
    assert {(e.board, e.since, e.until, e.tainted_from) for e in got.entries} == {
        (a, 100, None, None), (b, 100, 200, None), (b, 300, None, 400)}
    assert main(["lists", "check", str(_lines(tmp_path / "list.json", made))]) == 0
    assert "club" in (said := capsys.readouterr().out) and pub("curator") in said and "3 entries" in said


def test_a_board_list_that_is_not_valid_says_why(tmp_path, capsys):
    bad = {**LIST, "content": "changed"}
    assert main(["lists", "check", str(_lines(tmp_path / "list.json", LIST, bad))]) == 1
    assert "bad_event" in capsys.readouterr().out
    assert main(["lists", "check", str(_lines(tmp_path / "none.json"))]) == 1


@pytest.mark.parametrize("board", ["x:1", "%s", "%s:", "%s:-1", "%s:9:1", "%s:1:2:3:4", "%s:1.5"])
def test_a_board_entry_that_makes_no_sense_stops(tmp_path, capsys, board):
    assert main(["lists", "make", "--name", "club", "--sign-key", str(_key_file(tmp_path)),
                 "--board", board.replace("%s", pub("board-a"))]) == 1
    said = capsys.readouterr()
    assert said.out == "" and said.err.strip()


@pytest.mark.parametrize("args", [["build", "--in", "x", "--out", "y"], ["lists", "check", "x"]])
def test_without_the_signature_library_it_says_so(monkeypatch, capsys, args):
    monkeypatch.setattr(identity, "AVAILABLE", False)
    assert main(args) == 1
    assert "coincurve" in capsys.readouterr().err


def test_it_runs_as_a_module(tmp_path):
    path = _lines(tmp_path / "in.jsonl", ANN)
    done = subprocess.run([sys.executable, "-m", "trainer.indexer", "build", "--in", str(path), "--out",
                           str(tmp_path / "out"), "--show-everyone"], capture_output=True, text=True,
                          cwd=Path(__file__).parents[2], check=False)
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "out/lb/x01/all/open.json").is_file()
