"""geom_arbiter / sampling_ab state saves: a failure must never raise (the board keeps scoring)
but must be SAID once — a read-only or full SD used to lose every sample silently."""
import os

import pytest


def _unwritable(tmp_path):
    d = tmp_path / "ro"
    d.mkdir()
    os.chmod(d, 0o500)
    return d


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_sampling_ab_save_failure_is_reported_once(tmp_path, capsys):
    from trainer import sampling_ab
    ab = next(v for v in vars(sampling_ab).values()
              if isinstance(v, type) and hasattr(v, "_save") and v.__module__ == sampling_ab.__name__)
    obj = ab.__new__(ab)
    obj.path = str(_unwritable(tmp_path) / "state.json")
    obj._state = {"games": 1}
    obj._save()
    obj._save()
    out = capsys.readouterr().out
    assert out.count("could not save") == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_geom_arbiter_save_failures_are_reported_once(tmp_path, capsys):
    from trainer.pipeline import geom_arbiter
    cls = next(v for v in vars(geom_arbiter).values()
               if isinstance(v, type) and hasattr(v, "_save_bias") and v.__module__ == geom_arbiter.__name__)
    obj = cls.__new__(cls)
    ro = _unwritable(tmp_path)
    obj.path, obj.bias_path = str(ro / "state.json"), str(ro / "bias.json")
    obj._state, obj._bias = {}, {"cals": {}, "rig": []}
    obj._save()
    obj._save_bias()
    assert capsys.readouterr().out.count("could not save") == 1
