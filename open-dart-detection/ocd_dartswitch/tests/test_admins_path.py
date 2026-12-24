"""ocd-dartswitch reads the same admins file the trainer unit writes, with the same damage rules."""
from pathlib import Path

from ocd_dartswitch import switch
from trainer.admins import make_verifier

ROOT = Path(__file__).resolve().parents[2]
UNIT = ROOT / "packaging" / "ocd-core" / "ocd-core.service"


def test_the_switch_admins_path_is_the_unit_out_dir():
    text = UNIT.read_text()
    assert "--out-dir /var/lib/ocd-core" in text
    assert switch.ADMINS_PATH == "/var/lib/ocd-core/admins.json"
    assert "DT_OUT_DIR" not in Path(switch.__file__).read_text()


def test_a_dropped_admin_row_fails_closed(tmp_path):
    path = tmp_path / "admins.json"
    path.write_text('{"admins":[{"npub":"broken","pin":%s}]}' % __import__("json").dumps(make_verifier("2580", 1)))
    assert switch._admins_have_pin(str(path)) is True
    path.write_text('{"admins":["garbage"]}')
    assert switch._admins_have_pin(str(path)) is True


def test_the_trainer_answer_wins_when_the_file_is_missing(tmp_path):
    missing = str(tmp_path / "missing.json")
    assert switch._pin_protected({
        "admins_path": missing,
        "trainer_protected": lambda: True,
    }) is True
    assert switch._pin_protected({
        "admins_path": missing,
        "trainer_protected": lambda: False,
    }) is False
    assert switch._pin_protected({
        "admins_path": missing,
        "trainer_protected": lambda: None,
    }) is False


def test_admins_file_protected_wins_over_a_trainer_that_says_open(tmp_path):
    path = tmp_path / "admins.json"
    path.write_text('{"v":1,"owner":null,"admins":[{"npub":"npub1ann","name":"Ann","since":1,'
                    '"by":null,"pin":%s}],"lock_on_play":false}'
                    % __import__("json").dumps(make_verifier("2580", 1)))
    assert switch._admins_have_pin(str(path)) is True
    assert switch._pin_protected({
        "admins_path": str(path),
        "trainer_protected": lambda: False,
    }) is True


def test_trainer_is_not_asked_when_the_unit_is_inactive(monkeypatch):
    asked = []
    monkeypatch.setattr(switch, "_is_active", lambda unit: False)
    monkeypatch.setattr(switch, "fetch_json", lambda url: asked.append(url) or {"protected": False})
    assert switch._trainer_protected() is None
    assert asked == []


def test_trainer_power_pin_is_not_asked_when_the_unit_is_inactive(monkeypatch):
    asked = []
    monkeypatch.setattr(switch, "_is_active", lambda unit: False)
    monkeypatch.setattr(switch, "post_json", lambda *a, **k: asked.append(1) or (200, {"ok": True}))
    assert switch._trainer_power_pin("2580")[0] == "down"
    assert asked == []


def test_trainer_power_ok_is_not_asked_when_the_unit_is_inactive(monkeypatch):
    asked = []
    monkeypatch.setattr(switch, "_is_active", lambda unit: False)
    monkeypatch.setattr(switch, "post_json", lambda *a, **k: asked.append(1) or (200, {"ok": True}))
    assert switch._trainer_power_ok("tok") is False
    assert asked == []
