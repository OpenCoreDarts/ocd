"""↩ Revert pull also brings back darts confirmed BEFORE the pull.

Confirm and the pull are two steps. Confirm commits the held darts; each commit dropped the
undo snapshot, and the pull that followed snapshotted a visit with nothing held — a revert
then brought back an empty visit. "I go to the board, pull the darts, then the opponent says:
you made a mistake." Confirm now stages the pre-commit snapshot in its own field and the pull
promotes it, so the button still appears only after the pull."""
from trainer.tests.test_resume_visit import (  # noqa: F401 — fixtures
    _frames_matching, _inject_settled_event, _start_game_and_hold_two_darts, app_state, client,
    stats_rows,
)


def _auto_pull(client, app_state):
    _inject_settled_event(client, frames=_frames_matching(app_state.empty_anchor))
    assert client.get("/poll").json().get("takeout") is True


def _live(rows):
    return [r for r in rows if not r["voided"]]


def test_confirm_then_pull_then_revert_restores_the_darts(client, app_state, stats_rows):
    _start_game_and_hold_two_darts(client)
    before = app_state.game.state()
    assert client.post("/visit/commit").status_code == 200
    assert len(_live(stats_rows())) == 2 and app_state.held == []
    _auto_pull(client, app_state)
    assert client.get("/status").json()["resumable"] is True
    assert client.post("/visit/resume").status_code == 200
    assert len(app_state.held) == 2, "the confirmed darts are editable again"
    assert app_state.game.state() == before
    assert _live(stats_rows()) == []


def test_the_button_does_not_show_between_confirm_and_pull(client, app_state):
    _start_game_and_hold_two_darts(client)
    client.post("/visit/commit")
    assert app_state.takeout_snapshot is None and app_state.confirm_snapshot is not None
    assert client.get("/status").json()["resumable"] is False
    assert client.post("/visit/resume").status_code == 409


def test_confirm_then_manual_pull_then_revert(client, app_state, stats_rows):
    _start_game_and_hold_two_darts(client)
    before = app_state.game.state()
    client.post("/visit/commit")
    assert client.post("/visit/new").status_code == 200        # 🖐 Pulled
    assert client.get("/status").json()["resumable"] is True
    assert client.post("/visit/resume").status_code == 200
    assert len(app_state.held) == 2 and app_state.game.state() == before
    assert _live(stats_rows()) == []


def test_confirm_after_two_then_a_third_dart_then_pull(client, app_state, stats_rows):
    _start_game_and_hold_two_darts(client)
    before = app_state.game.state()
    client.post("/visit/commit")
    assert client.post("/detect").json()["committed"] is False  # dart 3, held
    assert app_state.confirm_snapshot is not None, "a new dart does not drop the staged visit"
    _auto_pull(client, app_state)
    assert len(_live(stats_rows())) == 3
    assert client.post("/visit/resume").status_code == 200
    assert len(app_state.held) == 3 and app_state.game.state() == before
    assert _live(stats_rows()) == []


def test_a_second_confirm_keeps_the_first_snapshot(client, app_state):
    _start_game_and_hold_two_darts(client)
    before = app_state.game.state()
    client.post("/visit/commit")
    client.post("/detect")
    client.post("/visit/commit")                                # dart 3 confirmed on its own
    _auto_pull(client, app_state)
    assert client.post("/visit/resume").status_code == 200
    assert len(app_state.held) == 3 and app_state.game.state() == before


def test_a_new_game_forgets_a_staged_confirm(client, app_state):
    _start_game_and_hold_two_darts(client)
    client.post("/visit/commit")
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    assert app_state.confirm_snapshot is None


def test_a_plain_pull_is_unchanged(client, app_state):
    _start_game_and_hold_two_darts(client)
    _auto_pull(client, app_state)
    assert app_state.confirm_snapshot is None
    assert client.post("/visit/resume").status_code == 200
    assert len(app_state.held) == 2


# -- a staged Confirm must not outlive a change to what it staged -----------

def test_fixing_a_confirmed_dart_drops_the_staged_snapshot(client, app_state):
    """Confirm, then tap-to-fix the last committed dart, then pull and revert: the staged
    snapshot held the dart as it was BEFORE the fix and brought the wrong score back."""
    _start_game_and_hold_two_darts(client)
    client.post("/visit/commit")
    r = client.post("/correct", json={"contact_mm": {"x": 0.0, "y": 103.0}})
    assert r.status_code == 200, r.text
    assert app_state.confirm_snapshot is None


def test_undoing_a_confirmed_dart_drops_the_staged_snapshot(client, app_state):
    """...and after an undo its dart count was one too many: the revert voided a stats row of
    the visit before."""
    _start_game_and_hold_two_darts(client)
    client.post("/visit/commit")
    assert client.post("/undo").status_code == 200
    assert app_state.confirm_snapshot is None
