"""The pipeline refuses with PipelineConflict; the app answers it byte-for-byte as the
HTTPException it replaced (status code + {"detail": ...})."""
import pytest

from trainer.pipeline.errors import PipelineConflict


def test_the_pipeline_refusal_is_a_plain_exception_not_a_web_one(mk_app):
    pipe = mk_app().state.pipe
    with pytest.raises(PipelineConflict) as e:
        pipe.build_game("x01", {"players": ["a", "b", "c", "d", "e"]})
    assert e.value.status == 422
    assert e.value.detail == "up to 4 players per board — for more, run a knockout"
    assert not isinstance(e.value, ValueError)     # start_game's ValueError->400 must not eat it


def test_the_app_answers_a_refusal_exactly_like_the_old_http_exception(mk_client):
    cl = mk_client()
    r = cl.post("/game/new", json={
        "mode": "x01", "config": {"players": ["a", "b", "c", "d", "e"]},
    })
    assert r.status_code == 422
    assert r.content == b'{"detail":"up to 4 players per board \xe2\x80\x94 for more, run a knockout"}'
    r = cl.post("/game/new", json={"mode": "x01", "config": {"players": ["Ann", "ann"]}})
    assert (r.status_code, r.json()) == (422, {"detail": "each player needs a distinct name"})
