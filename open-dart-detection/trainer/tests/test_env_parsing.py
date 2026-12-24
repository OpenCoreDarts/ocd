"""DT_* env parsing: a config.env value must never stop the board from STARTING, and every
on/off flag must read the same words the same way.

Why this exists: two tunables were parsed with bare int()/float() at params import, so one typo
in /etc/ocd-core/config.env raised before the app loaded (on a board that reads as the switch
flipping straight back to autodarts). The on/off flags used five idioms: DT_PERF=0 turned perf
ON (`bool("0")`), and DT_RECONCILE=true / DT_DRIFT_MONITOR=true were silently OFF (`== "1"`).
"""
import importlib

import pytest

from trainer import params


@pytest.mark.parametrize("raw,expected", [
    ("1", True), ("true", True), ("YES", True), (" on ", True),
    ("0", False), ("false", False), ("No", False), ("off", False),
])
def test_env_flag_reads_the_usual_words(monkeypatch, raw, expected):
    monkeypatch.setenv("DT_TEST_FLAG", raw)
    assert params.env_flag("DT_TEST_FLAG", default=not expected) is expected


@pytest.mark.parametrize("raw", ["", "maybe", "2"])
def test_env_flag_unset_or_garbage_keeps_the_default(monkeypatch, raw):
    monkeypatch.setenv("DT_TEST_FLAG", raw)
    assert params.env_flag("DT_TEST_FLAG", default=True) is True
    assert params.env_flag("DT_TEST_FLAG", default=False) is False


@pytest.fixture
def _reload_params(monkeypatch):
    """params snapshots env at import; reload it under the test env, then restore the clean one.
    This teardown runs BEFORE monkeypatch's, so undo the env first — reloading under the test's
    env would leak DT_AUTO_BOUNCE=false into every later test."""
    yield lambda: importlib.reload(params)
    monkeypatch.undo()
    importlib.reload(params)


def test_bad_numeric_tunables_fall_back_instead_of_crashing_import(monkeypatch, _reload_params):
    monkeypatch.setenv("DT_CLEAN_BOARD_TRIES", "four")
    monkeypatch.setenv("DT_PULL_RATIO", "0,7")       # a decimal comma — the realistic typo
    p = _reload_params()
    assert p._CLEAN_BOARD_TRIES == 4
    assert p._PULL_RATIO == 0.7


def test_word_flags_enable_the_opt_in_features(monkeypatch, _reload_params):
    monkeypatch.setenv("DT_RECONCILE", "true")
    monkeypatch.setenv("DT_DRIFT_MONITOR", "on")
    monkeypatch.setenv("DT_AUTO_BOUNCE", "false")    # default-ON flag: "false" must turn it off
    p = _reload_params()
    assert p.RECONCILE_ON is True
    assert p.DRIFT_MONITOR is True
    assert p.AUTO_BOUNCE is False


def test_dt_perf_zero_means_off(monkeypatch):
    import trainer.perf as perf
    monkeypatch.setenv("DT_PERF", "0")
    try:
        assert importlib.reload(perf).ON is False
    finally:
        monkeypatch.delenv("DT_PERF")
        importlib.reload(perf)


def test_drift_monitor_default_follows_params(monkeypatch):
    """One snapshot, not two: maybe_build() with no argument must agree with params."""
    from trainer import drift_monitor
    monkeypatch.setattr(params, "DRIFT_MONITOR", True)
    assert drift_monitor.maybe_build() is not None
    monkeypatch.setattr(params, "DRIFT_MONITOR", False)
    assert drift_monitor.maybe_build() is None


def test_cam_reopen_kill_switch_tolerates_whitespace():
    from trainer.monitor import cam_reopen_enabled
    assert cam_reopen_enabled({"DT_CAM_REOPEN": "0 "}) is False
    assert cam_reopen_enabled({"DT_CAM_REOPEN": " off"}) is False
    assert cam_reopen_enabled({}) is True
