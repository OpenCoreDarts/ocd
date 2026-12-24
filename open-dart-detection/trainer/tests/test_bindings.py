"""The name <-> npub registry (trainer.bindings): one Player ID = one name, bound both ways, kept for
good."""
import json

import pytest

from trainer.bindings import BindingError, Bindings

A = "npub1" + "a" * 58
B = "npub1" + "b" * 58


def test_a_name_is_bound_to_one_npub_for_good(tmp_path):
    b = Bindings(str(tmp_path))
    assert b.bind("Alex", A, "key", ts=10) == "alex"
    assert b.npub_of(" ALEX ") == A and b.name_of(A) == "alex" and b.display_of(A) == "Alex"
    with pytest.raises(BindingError) as e:
        b.bind("alex", B, "guest")
    assert e.value.code == "name_bound"
    assert Bindings(str(tmp_path)).npub_of("alex") == A           # on disk, read back


def test_an_npub_has_one_current_name(tmp_path):
    b = Bindings(str(tmp_path))
    b.bind("alex", A, "key")
    with pytest.raises(BindingError) as e:
        b.bind("tester", A, "guest")
    assert e.value.code == "npub_bound" and e.value.name == "alex"
    # rebuilding from the board's own records: the second name is kept as an old name of the first
    assert b.bind("tester", A, "guest", alias_ok=True) == "alex"
    assert b.canonical("Tester") == "alex" and b.aliases() == {"tester": "alex"}
    assert b.names_of(A) == ["alex", "tester"]


def test_the_same_binding_again_changes_nothing(tmp_path):
    b = Bindings(str(tmp_path))
    b.bind("alex", A, "key", ts=10)
    assert b.bind("Alex", A, "guest", ts=99) == "alex"
    assert b.since("alex") == 10


def test_a_rename_keeps_the_old_name_as_an_alias(tmp_path):
    b = Bindings(str(tmp_path))
    b.bind("alex", A, "key", ts=10)
    b.bind("tester", A, "guest", alias_ok=True)
    assert b.rename(A, "Sam Stone", ts=50) == "sam stone"
    assert b.name_of(A) == "sam stone" and b.since("sam stone") == 50
    assert b.aliases() == {"alex": "sam stone", "tester": "sam stone"}
    with pytest.raises(BindingError):
        b.rename(B, "alex")                                       # an old name stays reserved
    assert b.rename(A, "alex", ts=60) == "alex"                  # back to an old name of their own
    assert b.aliases() == {"sam stone": "alex", "tester": "alex"}


def test_an_unreadable_file_is_kept_aside_never_overwritten(tmp_path):
    (tmp_path / "bindings.json").write_text("{not json")
    b = Bindings(str(tmp_path))
    assert b.npubs() == {}
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("bindings.json.unreadable-")]


def test_a_file_with_two_current_names_for_one_npub_is_repaired(tmp_path):
    (tmp_path / "bindings.json").write_text(json.dumps({"v": 1, "names": {
        "old": {"npub": A, "name": "old", "since": 1, "how": "guest", "alias_of": None},
        "new": {"npub": A, "name": "new", "since": 2, "how": "key", "alias_of": None}}}))
    b = Bindings(str(tmp_path))
    assert b.name_of(A) == "new" and b.aliases() == {"old": "new"}


def test_done_steps_are_kept(tmp_path):
    b = Bindings(str(tmp_path))
    assert not b.done("recovered_v1")
    b.mark_done("recovered_v1", ts=5)
    assert Bindings(str(tmp_path)).done("recovered_v1")
