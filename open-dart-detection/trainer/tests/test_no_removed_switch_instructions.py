"""0.10.31 removed the "Allow ocdarts.com to start matches" switch: the control link is the
permission. No text in the trainer UI may tell a player to turn it on."""
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "ui" / "src"
_OLD = "Allow dart-room.com to start matches"
_NEW = "Allow ocdarts.com to start matches"


def test_no_ui_text_tells_a_player_to_turn_on_the_removed_switch():
    bad = []
    for p in SRC.rglob("*.ts"):
        if p.name.endswith(".test.ts"):
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            comment = line.lstrip().startswith(("//", "*", "/*"))
            for phrase in (_OLD, _NEW):
                if phrase not in line:
                    continue
                if (not comment and "setNote" in line) or ("msg:" in line and phrase in line):
                    bad.append("%s:%d" % (p.relative_to(SRC), n))
    assert not bad, bad
