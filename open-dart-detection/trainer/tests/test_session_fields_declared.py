"""SessionState is the contract for per-session state: every field the trainer writes onto
`st` must be declared there. An ad-hoc attribute (takeout_recheck, turn_pub_due, ... were
once set only by assignment) reads back through getattr defaults nobody can find, and a
reader in another module has no way to know the field exists or what shape it has."""
import dataclasses
import re
from pathlib import Path

from trainer.session import SessionState

TRAINER = Path(__file__).resolve().parents[1]
WRITE = re.compile(r"\bst\.([a-z_][a-z0-9_]*)\s*(?:=(?!=)|\+=|-=)")


def test_every_field_written_onto_st_is_declared():
    declared = {f.name for f in dataclasses.fields(SessionState)}
    undeclared = {}
    for f in TRAINER.rglob("*.py"):
        if "tests" in f.parts:
            continue
        for m in WRITE.finditer(f.read_text()):
            if m.group(1) not in declared:
                undeclared.setdefault(m.group(1), set()).add(str(f.relative_to(TRAINER)))
    assert undeclared == {}, "declare these on SessionState: %r" % undeclared
