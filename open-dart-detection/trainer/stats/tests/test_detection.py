"""The shared detection meter (trainer/stats/detection.py): one definition for board and central."""
import ast
from pathlib import Path

from trainer.pipeline import origin
from trainer.stats import detection as det


def test_the_meter_is_a_leaf_with_no_imports():
    """Central carries a byte-for-byte copy: an import here would not resolve there."""
    tree = ast.parse(Path(det.__file__).read_text())
    assert not [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]


def test_every_origin_the_rig_stamps_has_a_bucket_and_unknown_is_never_guessed():
    for o in origin.ORIGINS:
        keys = det.throw_bucket(o, False, False, False)
        assert keys and all(k in det.COUNT_KEYS for k in keys)
    assert det.throw_bucket("unknown", False, False, False) == ("unknown",)
    assert det.throw_bucket("restored", False, False, False) == ("unknown",)
    assert det.throw_bucket(None, True, True, True) == ("unstamped",)
    assert det.throw_bucket("", False, False, False) == ("unstamped",)


def test_what_counts_as_right_and_what_counts_against():
    b = det.throw_bucket
    throws = [b("detected", False, False, False),          # right
              b("detected", True, False, False),           # the player moved it
              b("detected", True, True, False),            # the player made it a bounce-out
              b("auto_bounce", False, False, False),       # right
              b("auto_bounce", True, False, True),         # it was on the board after all
              b("added_by_player", False, False, False),   # the board missed it
              b("bounce_by_player", False, False, False),  # the board missed the bounce-out
              b("missed_board_by_player", False, False, False),   # no board could see it
              b(None, False, False, False)]
    removed = [det.removed_bucket("phantom", "detected"), det.removed_bucket("remove", "auto_bounce"),
               det.removed_bucket(None, "detected"), det.removed_bucket("phantom", "added_by_player"),
               det.removed_bucket("phantom", None), det.removed_bucket("bounce", "detected"),
               det.removed_bucket("undone", "detected"), det.removed_bucket("cleared", "detected"),
               det.removed_bucket("superseded", "detected"), det.removed_bucket("refused", "detected")]
    s = det.summarize(throws, removed, n_voided=2)
    assert s["numerator"] == 2
    assert s["denominator"] == 3 + 2 + 1 + 1 + 3 == 10
    assert s["detection_acceptance"] == 0.2
    assert (s["phantoms"], s["removed_player_added"], s["removed_unknown"], s["removed_other"]) == (3, 1, 1, 1)
    assert (s["undone"], s["cleared"], s["superseded"], s["refused"], s["voided"]) == (1, 1, 1, 1, 2)
    assert s["missed_board_by_player"] == 1 and s["unstamped"] == 1
    assert s["detected"] == s["detected_ok"] + s["detected_corrected"] + s["bounced_by_player"]


def test_nothing_to_judge_is_none_never_zero():
    s = det.summarize([det.throw_bucket(None, False, False, False)], [det.removed_bucket("undone", "detected")])
    assert s["detection_acceptance"] is None and s["denominator"] == 0
    assert list(s)[:3] == ["detection_acceptance", "numerator", "denominator"]
    assert tuple(list(s)[3:]) == det.COUNT_KEYS
