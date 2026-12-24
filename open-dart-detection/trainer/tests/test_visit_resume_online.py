"""↩ Revert pull in an online match asks the hub first (online revert pull).

Until 0.11.20 `/visit/resume` refused outright while a match was live. It now asks the match
port to take the pull back and WAITS: a yes runs the same local restore as offline, a refusal
changes nothing on the board and drops the snapshot (the pull stands), no answer changes
nothing and keeps it (try again)."""
import pytest

from trainer.tests.test_match_port import _Port
from trainer.tests.test_resume_visit import (  # noqa: F401 — fixtures
    _frames_matching, _inject_settled_event, _start_game_and_hold_two_darts, app_state, client,
)


class _Online(_Port):
    def __init__(self, answer):
        super().__init__()
        self.answer = answer

    def public_status(self):
        return {"bound": True, "rewind_open": True}

    def rewind_pull(self):
        self.calls.append(("rewind",))
        return dict(self.answer)

    def on_visit_resumed(self):
        self.calls.append(("resumed",))


def _pulled_online(client, app_state, answer, start=_start_game_and_hold_two_darts):
    start(client)
    port = _Online(answer)
    client.app.state.ctx.match_port = port
    _inject_settled_event(client, frames=_frames_matching(app_state.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True
    assert app_state.held == [] and app_state.takeout_snapshot is not None
    port.calls.clear()
    return port


def test_a_yes_from_the_hub_restores_the_visit(client, app_state):
    port = _pulled_online(client, app_state, {"ok": True})
    r = client.post("/visit/resume")
    assert r.status_code == 200, r.text
    assert len(app_state.held) == 2 and app_state.resumed_takeout is True
    assert port.calls[0] == ("rewind",) and ("resumed",) in port.calls
    assert not [c for c in port.calls if c[0] == "hold"], "a restored dart is not held again"


def test_a_refusal_changes_nothing_and_the_pull_stands(client, app_state):
    msg = "bob already threw — the pull stands"
    port = _pulled_online(client, app_state, {"ok": False, "code": "opponent_threw",
                                              "message": msg, "keep_snapshot": False})
    game, rev = app_state.game, app_state.rev
    r = client.post("/visit/resume")
    assert r.status_code == 409 and r.json()["detail"] == msg
    assert app_state.game is game and app_state.held == []
    assert app_state.takeout_snapshot is None                 # the button goes
    assert app_state.rev > rev                                # ...and the tablet hears it
    assert port.calls[0] == ("rewind",)
    assert not [c for c in port.calls if c[0] in ("resumed", "hold", "pull")]


def test_no_answer_changes_nothing_and_can_be_tried_again(client, app_state):
    port = _pulled_online(client, app_state, {"ok": False, "code": "no_connection",
                                              "message": "no connection — try again",
                                              "keep_snapshot": True})
    r = client.post("/visit/resume")
    assert r.status_code == 409 and r.json()["detail"] == "no connection — try again"
    assert app_state.takeout_snapshot is not None and app_state.held == []
    port.answer = {"ok": True}
    assert client.post("/visit/resume").status_code == 200
    assert len(app_state.held) == 2


@pytest.mark.parametrize("answer", [{"ok": True}])
def test_confirming_the_restored_visit_holds_no_dart_again(client, app_state, answer):
    port = _pulled_online(client, app_state, answer)
    assert client.post("/visit/resume").status_code == 200
    port.calls.clear()
    assert client.post("/visit/commit").status_code == 200
    assert not [c for c in port.calls if c[0] == "hold"]
