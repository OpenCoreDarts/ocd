"""DT_GEOM_BLOB (0.9.158): the arbiter and the shadow worker fit the same diff patches, `colinear` by default."""
import importlib
import numpy as np


def test_params_default_is_colinear_and_an_unknown_value_falls_back(monkeypatch, capsys):
    import trainer.params as params
    monkeypatch.delenv("DT_GEOM_BLOB", raising=False)
    importlib.reload(params)
    assert params.GEOM_BLOB == "colinear"
    monkeypatch.setenv("DT_GEOM_BLOB", "largest")
    importlib.reload(params)
    assert params.GEOM_BLOB == "largest"
    monkeypatch.setenv("DT_GEOM_BLOB", "banana")
    importlib.reload(params)
    assert params.GEOM_BLOB == "colinear"
    assert "DT_GEOM_BLOB" in capsys.readouterr().out
    monkeypatch.delenv("DT_GEOM_BLOB", raising=False)
    importlib.reload(params)


def _frames():
    return {n: np.zeros((8, 8, 3), np.uint8) for n in (0, 1, 2)}


def test_arbiter_hands_its_blob_to_the_estimator(tmp_path):
    from trainer.pipeline import geom_arbiter as ga
    from model.geometry_tip import GeomEstimate
    seen = []

    def est(cur, prev, Hc, Ud, cams=(0, 1, 2), **kw):
        seen.append(kw.get("blob"))
        return GeomEstimate(None, None, 0)

    arb = ga.GeomArbiter(str(tmp_path), enabled=True, geometry_fn=lambda: ({}, {}, 0.0),
                         elog=lambda *a, **k: None, estimate_fn=est, blob="colinear")
    arb.on_game_start()
    job = arb.start(_frames(), _frames(), cal_key="c")
    arb.finish(job, {"x": 1.0, "y": 2.0})
    assert seen == ["colinear"]


def test_shadow_hands_its_blob_to_the_estimator():
    from trainer.pipeline import geom_shadow as gs
    seen = []

    def est(cur, prev, Hc, Ud, cams=(0, 1, 2), fitter="huber", **kw):
        seen.append(kw.get("blob"))
        raise RuntimeError("stop here: the row is not the point of this test")

    sh = gs.GeomShadow(level=1, elog=lambda *a, **k: None, geometry_fn=lambda: ({}, {}, 0.0),
                       estimate_fn=est, nice_fn=lambda: None, blob="colinear")
    try:
        sh._run_one((_frames(), _frames(), {"x": 0.0, "y": 0.0}, 0))
    except RuntimeError:
        pass
    assert seen == ["colinear"]


def test_estimate_arbiter_honours_blob(monkeypatch):
    import model.geometry_tip as gt
    seen = []
    monkeypatch.setattr(gt, "blob_pixels", lambda c, p: seen.append("largest") or None)
    monkeypatch.setattr(gt, "blob_pixels_merged", lambda c, p: seen.append("colinear") or None)
    H = {n: np.eye(3) for n in (0, 1, 2)}
    gt.estimate_arbiter(_frames(), _frames(), H, None)
    gt.estimate_arbiter(_frames(), _frames(), H, None, blob="colinear")
    assert seen == ["largest"] * 3 + ["colinear"] * 3


def test_the_arbitration_stamp_and_the_shadow_row_name_the_blob(tmp_path):
    """0.9.158 changed the patches mid-window with no stamp; from 0.9.159 on every row says which it used."""
    from trainer.pipeline import geom_arbiter as ga
    from trainer.pipeline.geom_shadow import shadow_row
    from model.geometry_tip import GeomEstimate
    arb = ga.GeomArbiter(str(tmp_path), enabled=True, geometry_fn=lambda: ({}, {}, 0.0),
                         elog=lambda *a, **k: None, estimate_fn=lambda *a, **k: GeomEstimate(None, None, 0),
                         blob="colinear")
    arb.on_game_start()
    job = arb.start(_frames(), _frames(), cal_key="c")
    _, stamp = arb.finish(job, {"x": 1.0, "y": 2.0})
    assert stamp["blob"] == "colinear"
    row = shadow_row(GeomEstimate(None, None, 0), {"x": 0.0, "y": 0.0}, 0.0, 0, 1.0, blob="largest")
    assert row["blob"] == "largest"
    assert "blob" not in shadow_row(GeomEstimate(None, None, 0), None, 0.0, 0, 1.0)
