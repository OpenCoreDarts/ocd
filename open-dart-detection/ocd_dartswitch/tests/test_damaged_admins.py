"""ocd-dartswitch and the trainer share one list of damaged admins.json shapes."""
from ocd_dartswitch import switch
from trainer.tests.damaged_admins import DAMAGED_TEXT


def test_each_shared_damaged_shape_fails_closed(tmp_path):
    for label, text in DAMAGED_TEXT:
        path = tmp_path / ("%s.json" % label)
        path.write_text(text)
        assert switch._admins_have_pin(str(path)) is True, label
        if "pin-" in label:
            assert switch._check_pin_offline(str(path), "2580") == ("down", 0), label


def test_an_unreadable_path_fails_closed(tmp_path):
    path = tmp_path / "admins.json"
    path.mkdir()
    assert switch._admins_have_pin(str(path)) is True


def test_a_missing_file_is_open(tmp_path):
    assert switch._admins_have_pin(str(tmp_path / "missing.json")) is False
