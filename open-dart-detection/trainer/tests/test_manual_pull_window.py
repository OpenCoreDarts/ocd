"""A manual Pull gets the automatic pull's blind window.

After the Pull button the board was blind for 3.0 s; the next player's dart 1 landed at about
+3.0 s and was lost (it showed only in dart 2's change). An automatic pull is blind for
DT_POST_PULL_SUPPRESS_S (1.0 s by default, 0.6 s on some boards), and the per-rig value now
applies to both doors. The 3.0 s also covered v11's 2.5 s bounce lockout, which the manual door
never stamped: it stamps it now, so a pull-hand's tail after the shorter window is still not a
bounce-out.
"""
from __future__ import annotations

from trainer import params
from trainer.tests.test_pull_judge_empty import B, _Rig, _scene


def _after_manual_pull(tmp_path, monkeypatch):
    rig = _Rig(tmp_path, monkeypatch, level=0)
    rig.three_darts()
    rig.board["now"] = _scene()
    rig.mon.suppressed.clear()
    r = rig.cl.post("/visit/new")
    assert r.status_code == 200, r.text
    assert rig.st.held == [] and rig.st.throw_in_visit == 0
    return rig


def test_a_manual_pull_is_blind_as_long_as_an_automatic_one(tmp_path, monkeypatch):
    rig = _after_manual_pull(tmp_path, monkeypatch)
    assert rig.mon.suppressed == [params._POST_PULL_SUPPRESS_S]


def test_the_per_rig_window_applies_to_the_manual_pull(tmp_path, monkeypatch):
    monkeypatch.setattr(params, "_POST_PULL_SUPPRESS_S", 0.6)
    rig = _after_manual_pull(tmp_path, monkeypatch)
    assert rig.mon.suppressed == [0.6]


def test_a_pull_tail_after_a_manual_pull_is_not_a_bounce_out(tmp_path, monkeypatch):
    """Nothing changed on the board, a big motion peak: the IGNORE door's auto bounce-out. Inside
    v11's lockout after the pull, as after an automatic one."""
    rig = _after_manual_pull(tmp_path, monkeypatch)
    assert rig.st.last_takeout_ts is not None
    rig.settle(_scene(), peak=params._BOUNCE_PEAK_AUTO + 50)
    assert not rig.rows("auto_bounce")
    assert rig.rows("bounce_lockout")
    assert rig.st.held == []


def test_a_dart_after_the_manual_pull_still_scores(tmp_path, monkeypatch):
    rig = _after_manual_pull(tmp_path, monkeypatch)
    out = rig.settle(_scene(B))
    assert out.get("event") is True and len(rig.st.held) == 1

