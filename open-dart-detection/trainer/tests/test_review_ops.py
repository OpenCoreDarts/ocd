"""review_ops callables match /review/* HTTP."""
from fastapi import HTTPException

from trainer.review_ops import add, bounce, correct, remove
from trainer.tests.test_batch_review import _cl


def test_ops_correct_same_as_http(tmp_path):
    cl = _cl(tmp_path, True)
    cl.post("/detect")
    ctx, pipe = cl.app.state.ctx, cl.app.state.test_hooks["pipe"]
    out = correct(ctx, pipe, 0, {"x": 0.0, "y": 0.0})
    assert ctx.st.held[0]["confirmed"] == {"x": 0.0, "y": 0.0}
    assert out["held"][0]["score"] == "BULL"
    http = cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 50.0}}).json()
    assert http["held"][0]["score"] == "S20"


def test_ops_remove_bounce_add_and_refusals(tmp_path):
    cl = _cl(tmp_path, True)
    cl.post("/detect")
    ctx, pipe = cl.app.state.ctx, cl.app.state.test_hooks["pipe"]
    remove(ctx, pipe, 0, "phantom")
    assert ctx.st.held == []
    add(ctx, pipe, {"x": 0.0, "y": 103.0})
    assert len(ctx.st.held) == 1
    bounce(ctx, pipe, 0)
    assert ctx.st.held[0]["bounce"] is True
    try:
        correct(ctx, pipe, 99, {"x": 0, "y": 0})
        assert False, "expected 409"
    except HTTPException as e:
        assert e.status_code == 409
        assert "no such held dart" in e.detail
