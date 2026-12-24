"""Closing a reverted visit on an empty board (online revert pull).

"Misread seen late": the darts are out, the player reverts, fixes a dart and taps ✓ Confirm.
That Confirm is the pull finishing — but only if the board reads empty. It read emptiness
against the single anchor only, so on a board with a lit LED (cam0) it cleared
the visit locally, sent no pull, and the opponent waited on a board that looked finished.
It now asks the board judge like the takeout does, and when the board still does not read
empty it says so: the pull stays owed and the 🖐 Pulled key is offered."""
from types import SimpleNamespace

from trainer.tests.test_resume_visit import (  # noqa: F401 — fixtures
    _frames_far_from_anchor, app_state, client,
)
from trainer.tests.test_visit_resume_online import _pulled_online


def _reverted(client, app_state):
    port = _pulled_online(client, app_state, {"ok": True}, start=_match)
    assert client.post("/visit/resume").status_code == 200
    port.calls.clear()
    return port


def _match(client):
    """A two-player 501: a game whose pull passes the turn, like every online match."""
    r = client.post("/game/new", json={"mode": "match501", "player": "ann", "config": {
        "players": ["ann", "bob"], "legs_to_win": 2, "starter": "off"}})
    assert r.status_code == 200, r.text
    for _ in range(2):
        assert client.post("/detect").json()["committed"] is False


def _pulls(port):
    return [c for c in port.calls if c[0] == "pull"]


def test_confirm_on_a_clean_board_finishes_the_pull(client, app_state):
    port = _reverted(client, app_state)
    v = client.post("/visit/commit").json()
    assert len(_pulls(port)) == 1 and v["pull_owed"] is False
    assert v["resumable"] is True, "and that pull can be taken back again"


def test_led_residue_is_judged_inside_the_board(client, app_state):
    port = _reverted(client, app_state)
    app_state.empty_anchor = _frames_far_from_anchor()   # the anchor says dirty
    app_state.board_judge = SimpleNamespace(level=2, enabled=True, bank=[object()],
                                            empty_change=lambda frames: 0,
                                            set_cal=lambda *_a: None, cams=lambda *_a: None,
                                            note_verdicts=lambda *_a: False, stats={})
    v = client.post("/visit/commit").json()
    assert len(_pulls(port)) == 1 and v["pull_owed"] is False


def test_a_board_that_does_not_read_empty_keeps_the_pull_owed(client, app_state):
    port = _reverted(client, app_state)
    app_state.empty_anchor = _frames_far_from_anchor()
    v = client.post("/visit/commit").json()
    assert _pulls(port) == [] and v["pull_owed"] is True
    assert client.get("/status").json()["pull_owed"] is True
    v = client.post("/visit/new").json()                       # 🖐 Pulled
    assert len(_pulls(port)) == 1 and v["pull_owed"] is False


def test_an_ordinary_confirm_owes_nothing(client, app_state):
    from trainer.tests.test_resume_visit import _start_game_and_hold_two_darts
    _start_game_and_hold_two_darts(client)
    assert client.post("/visit/commit").json()["pull_owed"] is False


def test_a_board_with_no_empty_picture_owes_the_pull_too(client, app_state):
    """With no anchor nothing can be proven, and
    the Confirm ended there in silence — the hub kept waiting for a pull nobody was asked for."""
    port = _reverted(client, app_state)
    app_state.empty_anchor = None
    v = client.post("/visit/commit").json()
    assert _pulls(port) == [] and v["pull_owed"] is True
    client.post("/visit/new")
    assert len(_pulls(port)) == 1


def test_a_new_dart_or_clear_visit_means_no_pull_is_owed_any_more(client, app_state):
    """a reverted FALSE takeout confirmed with darts standing owes a pull —
    but once the player throws on, offering 🖐 Pulled invites a tap that photographs the
    darts as the empty board."""
    _reverted(client, app_state)
    app_state.empty_anchor = _frames_far_from_anchor()
    assert client.post("/visit/commit").json()["pull_owed"] is True
    assert client.post("/detect").json()["pull_owed"] is False      # the visit goes on
    app_state.pull_owed = True
    assert client.post("/review/clear").json()["pull_owed"] is False
