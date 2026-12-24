"""A typed-in or corrected dart and the dart that ENDS the visit.

The invariant: no dart lies past the dart that ends the visit (a checkout, a leg won, the game over,
or in Checkout 121 / Finishing 50 a finish or a bust) — committed there, it is counted by no game
but kept by the board's stats and central. And no real dart's record is ever lost.

- A NO-SCORE dart (💥 bounce-out, missed the board) that would land past the closing dart goes in
  just before it: it was thrown before it (nobody throws on after a checkout), and a MISS before
  the closing dart can never change a bust or a checkout.
- A SCORING dart (➕) past it is refused, and the words say how to get out: "dart N ended the
  visit — correct it first, or pull the darts" (a wrongly read checkout is the usual reason).
- A refusal rolls back exactly the dart it placed, by position — never an equal-looking one.
- A correction that would make an earlier dart end the visit with darts after it is refused.
"""
import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_batch_review import D20, S10, S20, T20, FixedModel, _mode_client
from trainer.tests.test_bounce import _frames
from trainer.tests.test_removed_dart_record import _Sub

BULL = (0.0, 0.0)


def _x01_on_40(tmp_path, *contacts):
    sub = _Sub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FixedModel(T20, T20, S10, *contacts), batch_review=True,
                     submitter=sub)
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "x01", "config": {"start": 170, "double_out": True}}
                   ).status_code == 200
    for _ in range(3):
        cl.post("/detect")
    assert cl.post("/visit/commit").json()["state"]["score"] == 40
    assert cl.post("/visit/new").status_code == 200
    return cl


def _rows(cl):
    st = cl.app.state.ctx.st
    return [r["score"] for r in cl.app.state.ctx.stats.throws(st.run_id) if not r["voided"]]


def _kinds(st):
    return [("M" if h.get("source") == "missed-board" else "BO" if h.get("bounce") else "dart")
            for h in st.held]


# ── B2 · a miss before the checkout ─────────────────────────────────────────────────────────────

def test_missed_board_first_dart_then_checkout(tmp_path):
    """On 40: dart 1 misses the board (no detection), dart 2 is the detected D20. The player picks
    the empty slot, 💥 → Missed the board (the UI appends, idx null): it goes in BEFORE the D20."""
    cl = _x01_on_40(tmp_path, D20)
    cl.post("/detect")
    st = cl.app.state.ctx.st
    r = cl.post("/review/missed", json={"idx": None})
    assert r.status_code == 200, r.text
    assert _kinds(st) == ["M", "dart"]
    assert r.json()["preview_closed_idx"] == 1                 # the checkout is still the last dart
    assert cl.post("/visit/commit").status_code == 200
    assert st.game.is_over and _rows(cl)[-2:] == ["MISS", "D20"]


def test_a_bounce_out_before_the_checkout_goes_in_front_of_it(tmp_path):
    cl = _x01_on_40(tmp_path, D20)
    cl.post("/detect")
    st = cl.app.state.ctx.st
    assert cl.post("/review/bounce", json={}).status_code == 200
    assert _kinds(st) == ["BO", "dart"]
    cl.post("/visit/commit")
    assert st.game.is_over and _rows(cl)[-2:] == ["MISS", "D20"]


def test_finishing50_a_miss_before_the_finish_goes_in_front_of_it(tmp_path):
    cl = _mode_client(tmp_path, "finishing50", {}, BULL)
    assert cl.post("/detect").json()["preview_closed_idx"] == 0
    st = cl.app.state.ctx.st
    r = cl.post("/review/missed", json={})
    assert r.status_code == 200 and _kinds(st) == ["M", "dart"]
    assert r.json()["preview_visit_closed"] and r.json()["preview_closed_idx"] == 1


def test_checkout121_a_bounce_before_the_bust_goes_in_front_of_it(tmp_path):
    cl = _mode_client(tmp_path, "checkout", {"start": 50}, T20)
    d = cl.post("/detect").json()
    assert d["preview_visit_closed"] and d["preview_busted"]
    st = cl.app.state.ctx.st
    r = cl.post("/review/bounce", json={})
    assert r.status_code == 200 and _kinds(st) == ["BO", "dart"]
    assert r.json()["preview_busted"] and r.json()["preview_closed_idx"] == 1


def test_the_hub_hears_the_slot_a_miss_went_into(tmp_path):
    """Online the hub appends unless told the slot: a miss that went in before the checkout is
    sent with its slot, or the hub's visit would read D20 then MISS."""
    cl = _x01_on_40(tmp_path, D20)
    cl.post("/detect")
    calls = []
    import trainer.review_ops as ro
    real_port, real_turn = ro._port_call, ro.refuse_if_not_on_turn

    def port(ctx, gate, method, *args):
        if method == "on_hold_dart":
            label, _confirmed, *rest = args
            calls.append((label.get("score"), rest[0] if rest else None))
    ro._port_call, ro.refuse_if_not_on_turn = port, (lambda c: None)
    try:
        assert cl.post("/review/missed", json={}).status_code == 200
        assert cl.post("/review/remove", json={"idx": 0, "reason": "phantom"}).status_code == 200
        assert cl.post("/review/bounce", json={}).status_code == 200
    finally:
        ro._port_call, ro.refuse_if_not_on_turn = real_port, real_turn
    assert [c for c in calls if c[0] == "MISS"] == [("MISS", 0), ("MISS", 0)]


def test_wrong_checkout_then_add_first(tmp_path):
    """On 40 dart 1 is S20 read as D20 (a checkout). ➕ before correcting it is refused — with the
    way out in the words, never "pull the darts" alone (that would commit a wrong leg win)."""
    cl = _x01_on_40(tmp_path, D20)
    cl.post("/detect")
    st = cl.app.state.ctx.st
    r = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 50.0}})
    assert r.status_code == 409
    assert r.json()["detail"] == "dart 1 ended the game — correct it first, or pull the darts to finish"
    assert len(st.held) == 1
    assert cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 50.0}}
                   ).status_code == 200
    r = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 50.0}})
    assert r.status_code == 200 and len(st.held) == 2


# ── B1 · the rollback takes back its own dart ───────────────────────────────────────────────────

def test_rollback_removes_the_wrong_identical_row(tmp_path):
    """Two equal-looking rows: a refusal must take back the one it placed (by position), never the
    earlier one by dict equality."""
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException

    from trainer.review_ops import place_or_refuse
    first = {"source": "missed-board", "confirmed": None}
    st = SimpleNamespace(held=[first, {"source": "model"}], takeout_snapshot="snap", pull_owed=True)
    pipe = SimpleNamespace(preview=lambda: {"preview_visit_closed": True, "preview_closed_idx": 1})
    with pytest.raises(HTTPException):
        place_or_refuse(st, pipe, dict(first))              # equal to the first row, not it
    assert st.held[0] is first and len(st.held) == 2
    assert st.takeout_snapshot == "snap" and st.pull_owed is True


def test_rollback_ui_reachable(tmp_path):
    """x01 on 40: 💥 slot 1 → [BO]; D20 detected → [BO, D20]; 💥 slot 3. The card must stay a miss
    then the checkout — and the commit must count every dart it records."""
    cl = _x01_on_40(tmp_path, D20)
    st = cl.app.state.ctx.st
    assert cl.post("/review/bounce", json={}).status_code == 200
    cl.post("/detect")
    assert _kinds(st) == ["BO", "dart"]
    r = cl.post("/review/bounce", json={})
    assert r.status_code == 200 and _kinds(st) == ["BO", "BO", "dart"]
    assert cl.post("/visit/commit").status_code == 200
    assert st.game.is_over
    assert _rows(cl)[-3:] == ["MISS", "MISS", "D20"]


# ── S4 · a correction into a checkout ───────────────────────────────────────────────────────────

def test_correct_into_a_checkout_leaves_darts_past_it(tmp_path):
    """Card S20 S20 S20 on 40 (a bust in x01 keeps the visit open). Correcting dart 1 to D20 would
    end the visit at dart 1 with two darts after it: refused, the card unchanged, and the words
    say what to do. Nothing is lost and nothing past the end is counted."""
    cl = _x01_on_40(tmp_path, S20, S20, S20)
    for _ in range(3):
        cl.post("/detect")
    st = cl.app.state.ctx.st
    r = cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 166.0}})
    assert r.status_code == 409
    assert r.json()["detail"] == ("that makes dart 1 end the visit, but 2 more darts are on the "
                                  "card — remove those first (👻), then correct it")
    assert st.held[0]["confirmed"] == {"x": 0.0, "y": 50.0}
    for _ in range(2):
        cl.post("/review/remove", json={"idx": 1, "reason": "phantom"})
    assert cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 166.0}}
                   ).status_code == 200
    cl.post("/visit/commit")
    assert st.game.is_over and _rows(cl)[-1:] == ["D20"]


# ── 0.11.44 re-review: 👻 / 💥 on an earlier dart, a correction in place, the hub ───────────────

def _bust_card(tmp_path):
    """On 40: S20, D20, S20 — a bust (x01 keeps the visit open), nothing closes it."""
    cl = _x01_on_40(tmp_path, S20, D20, S20)
    for _ in range(3):
        cl.post("/detect")
    assert cl.app.state.pipe.preview()["preview_visit_closed"] is False
    return cl


def test_removing_an_earlier_dart_never_leaves_darts_past_a_new_closing_dart(tmp_path):
    cl = _bust_card(tmp_path)
    st = cl.app.state.ctx.st
    r = cl.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    assert r.status_code == 409
    # numbered as the player sees the card: the D20 is dart 2
    assert r.json()["detail"] == ("that makes dart 2 end the visit, but 1 more dart is on the card "
                                  "— remove those first (👻), then this one")
    assert len(st.held) == 3 and st.held[0]["confirmed"] == {"x": 0.0, "y": 50.0}


def test_a_bounce_out_of_an_earlier_dart_never_leaves_darts_past_a_new_closing_dart(tmp_path):
    cl = _bust_card(tmp_path)
    st = cl.app.state.ctx.st
    r = cl.post("/review/bounce", json={"idx": 0})
    assert r.status_code == 409 and "then this one" in r.json()["detail"]
    assert not st.held[0].get("bounce") and st.held[0]["confirmed"] == {"x": 0.0, "y": 50.0}


def test_a_correction_that_moves_nothing_is_never_refused(tmp_path):
    """A card that already has a dart past its closing dart (built by hand here; an auto-bounce is
    kept out of a closed visit by decide) — re-tapping the closing dart in place is allowed: the
    correction neither creates nor moves the closing dart."""
    cl = _x01_on_40(tmp_path, D20)
    cl.post("/detect")
    st = cl.app.state.ctx.st
    st.held.append({"frames": None, "proposed": None, "confirmed": None, "source": "auto-bounce",
                    "late_add": True, "bounce": True, "confidence": 1.0, "flight": None})
    r = cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 166.0}})
    assert r.status_code == 200, r.text


class _Port:
    def __init__(self, capable):
        self.capable, self.holds = capable, []

    def live(self):
        return True

    def public_status(self):
        return {"insert_before_win": self.capable} if self.capable is not None else {}

    def on_hold_dart(self, label, confirmed, idx=None):
        self.holds.append((label.get("score"), idx))

    def __getattr__(self, name):              # every other port hook: a no-op
        return lambda *a, **k: None


def _online(cl, capable):
    import trainer.review_ops as ro
    port = _Port(capable)
    cl.app.state.ctx.match_port = port
    real = ro.refuse_if_not_on_turn
    ro.refuse_if_not_on_turn = lambda c: None
    return port, (lambda: setattr(ro, "refuse_if_not_on_turn", real))


@pytest.mark.parametrize("idx", [None, 0])
@pytest.mark.parametrize("capable", [None, False])
def test_online_an_older_hub_never_hears_a_miss_in_front_of_the_win(tmp_path, capable, idx):
    """A hub before 0.11.44 refuses an insert in front of a leg / match win (its turn moved on the
    win), and the board would show a correct action as a dispute. Without the hub's word the
    board refuses it itself, says why, and records nothing — whether the miss was appended and
    moved in front of the win, or the request NAMED slot 0 (the FINAL position decides)."""
    cl = _x01_on_40(tmp_path, D20)
    cl.post("/detect")
    st = cl.app.state.ctx.st
    port, done = _online(cl, capable)
    try:
        r = cl.post("/review/missed", json={"idx": idx})
    finally:
        done()
        cl.app.state.ctx.match_port = None
    assert r.status_code == 409
    assert r.json()["detail"] == ("ocdarts.com cannot take a dart in front of the winning dart "
                                  "yet — pull the darts")
    assert len(st.held) == 1 and port.holds == []


def test_online_a_hub_that_takes_it_hears_the_slot(tmp_path):
    cl = _x01_on_40(tmp_path, D20)
    cl.post("/detect")
    st = cl.app.state.ctx.st
    port, done = _online(cl, True)
    try:
        assert cl.post("/review/missed", json={}).status_code == 200
    finally:
        done()
        cl.app.state.ctx.match_port = None
    assert _kinds(st) == ["M", "dart"] and port.holds == [("MISS", 0)]


# ── a preview that raises never loses the dart ─────────────────────────────────────────────────

def _card(st):
    return [(h.get("source"), h.get("bounce"), h.get("confirmed")) for h in st.held]


def _raising_after_first(cl):
    """The pipe's preview works for the check BEFORE the edit, then raises."""
    pipe = cl.app.state.pipe
    real, n = pipe.preview, {"k": 0}

    def flaky():
        n["k"] += 1
        if n["k"] > 1:
            raise RuntimeError("preview broke")
        return real()
    pipe.preview = flaky
    return lambda: setattr(pipe, "preview", real)


def test_remove_puts_the_dart_back_when_the_preview_raises(tmp_path):
    cl = _bust_card(tmp_path)
    st = cl.app.state.ctx.st
    before = _card(st)
    undo = _raising_after_first(cl)
    try:
        with pytest.raises(RuntimeError):
            TestClient(cl.app, raise_server_exceptions=True).post(
                "/review/remove", json={"idx": 0, "reason": "phantom"})
    finally:
        undo()
    assert _card(st) == before


def test_bounce_puts_the_dart_back_when_the_preview_raises(tmp_path):
    cl = _bust_card(tmp_path)
    st = cl.app.state.ctx.st
    before = _card(st)
    undo = _raising_after_first(cl)
    try:
        with pytest.raises(RuntimeError):
            TestClient(cl.app, raise_server_exceptions=True).post("/review/bounce", json={"idx": 0})
    finally:
        undo()
    assert _card(st) == before
