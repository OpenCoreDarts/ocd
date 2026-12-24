"""Named UI states the design harness can switch into via the real HTTP API."""
from __future__ import annotations

from typing import Any

import math
from dataclasses import dataclass, field

from fastapi.testclient import TestClient

from calibration.board_geometry import score_parts

# Canonical copy (trainer/tests/ui/test_visit_flow.py has the same search).
# Test-side dedup is a later cleanup.


def _mm(score: str) -> dict:
    """Board-mm point that score_parts() reads as `score`."""
    for r in (3, 10, 60, 103, 130, 166, 190):
        for deg in range(0, 360, 3):
            x = r * math.cos(math.radians(deg))
            y = r * math.sin(math.radians(deg))
            if score_parts(x, y)[0] == score:
                return {"x": x, "y": y}
    if score == "BULL":
        return {"x": 0.0, "y": 0.0}
    raise AssertionError("no point scores %s" % score)


_MM_CACHE: dict[str, dict] = {}


def mm(score: str) -> dict:
    hit = _MM_CACHE.get(score)
    if hit is None:
        hit = _mm(score)
        _MM_CACHE[score] = hit
    return hit


@dataclass
class Scenario:
    label: str
    mode: str | None = None
    config: dict = field(default_factory=dict)
    player: str = "Alice"
    visits: list[list[str]] = field(default_factory=list)
    held: list[str] = field(default_factory=list)
    pull: bool = True
    online: bool = False
    # False = fresh-install regime: ManualThrowSource, "no detection model yet" banner,
    # no Detect button. Default True — that is what real boards converge to.
    has_model: bool = True
    # Online paint fakes: fields merged over FakeOnlineBridge.public_status() — the turn line
    # (app/online_turn) is driven by exactly these (is_my_turn, slot, open_visit, …).
    online_status: dict = field(default_factory=dict)
    # Seeds st.throw_in_visit after the darts are placed — what the bridge does when the hub
    # still holds part of this board's visit after a restart.
    throw_in_visit: int | None = None
    # Pipeline-state attributes set last, for states only the cameras can produce (a wedged
    # dispute). Every name must already exist on the state: a typo raises, it does not paint a
    # normal page that looks like proof.
    state: dict = field(default_factory=dict)


# match501: starter_mode off + leg_starter 0 avoids the identity gate and bull-off.
# _SHORT: a 121 start so a bust / checkout is two darts away (online turn-line scenarios).
_MATCH501 = {
    "players": ["Alice", "Owen"],
    "legs_to_win": 3,
    "start": 501,
    "ranked": False,
    "starter_mode": "off",
    "leg_starter": 0,
}

_SHORT = {**_MATCH501, "start": 121, "legs_to_win": 2}


def _ov(seat: int, darts: list[str], **extra) -> dict:
    """The bridge's open_visit for a standing visit — the hub journal's darts, display-only."""
    out = []
    for sc in darts:
        p = mm(sc)
        out.append({"score": sc, "ring": "single", "sector": None, "x": p["x"], "y": p["y"]})
    return {"seat": seat, "darts": out, **extra}


# Visits-sheet history. No visit busts or finishes; six of A leave 205, of B 208.
_SHEET_A = [["S20", "S20", "S20"], ["S20", "S5", "S1"], ["T19", "S19", "S1"],
            ["S20", "S20", "S1"], ["S5", "S20", "S1"], ["T20", "S5", "S1"]]
_SHEET_B = [["S20", "S20", "S5"], ["T20", "S20", "S1"], ["S19", "S19", "S3"],
            ["S20", "S1", "S5"], ["S20", "S20", "S20"], ["S18", "S18", "S4"]]
_SHEET_C = [["S19", "S3", "S7"], ["T20", "S1", "S1"], ["S20", "S20", "S20"],
            ["S12", "S5", "S1"], ["T18", "S18", "S1"]]


def _alternate(*seats: list[list[str]]) -> list[list[str]]:
    """Seat-by-seat visit order (seat 0 starts): [a0, b0, c0, a1, b1, …]. A seat with fewer
    visits just stops, so the turn ends up on the first seat that ran short."""
    out: list[list[str]] = []
    for i in range(max(len(s) for s in seats)):
        for s in seats:
            if i < len(s):
                out.append(s[i])
    return out


SCENARIOS: dict[str, Scenario] = {
    "start": Scenario(label="New game"),
    "x01-solo-mid": Scenario(
        label="501 solo · mid",
        mode="x01",
        config={"start": 501},
        visits=[["T20", "T20", "T20"]],
        pull=True,
    ),
    "x01-solo-checkout": Scenario(
        label="501 solo · on a finish",
        mode="x01",
        config={"start": 170},
        visits=[["T20", "T20"]],
        pull=True,
    ),
    "match501-2p": Scenario(
        label="501 match · 2 players",
        mode="match501",
        config=dict(_MATCH501),
        visits=[["T20", "T20", "T20"]],
        pull=False,
    ),
    "match501-legwon": Scenario(
        label="501 match · leg won",
        mode="match501",
        config=dict(_MATCH501),
        visits=[
            ["T20", "T20", "T20"],  # Alice 321
            ["S1", "S1", "S1"],     # Owen
            ["T20", "T20", "T20"],  # Alice 141
            ["S1", "S1", "S1"],     # Owen
            ["T20", "T19", "D12"],  # Alice checkout
        ],
        pull=False,
    ),
    # The chalkboard needs history to be judged: four pulled visits each, one of them a bust
    # (Alice, 121 left, T20 T20 leaves 1), so "scored | left" and the bust row both show.
    "match501-chalk": Scenario(
        label="501 match · chalkboard with a bust",
        mode="match501",
        config={**_MATCH501, "start": 301},
        visits=[
            ["T20", "T20", "T20"],  # Alice 121
            ["S20", "S20", "S20"],  # Owen 241
            ["T20", "T20", "S1"],   # Alice busts, stays 121
            ["T20", "S20", "S20"],  # Owen 141
            ["S20", "S20", "S20"],  # Alice 61
            ["T19", "S19", "S5"],   # Owen 60
            ["S11", "S10", "S20"],  # Alice 20
            ["S20", "S20", "S10"],  # Owen 10
        ],
        pull=True,
    ),
    # More visits than the board has rows: the oldest leave at the top, the newest stay.
    "x01-solo-long": Scenario(
        label="501 solo · 14 visits",
        mode="x01",
        config={"start": 501},
        visits=[["S20", "S5", "S1"]] * 14,
        pull=True,
    ),
    "x01-3p": Scenario(
        label="501 · 3 players",
        mode="x01",
        config={"start": 501, "players": ["Alice", "Owen", "Carla"]},
        visits=[["T20", "T20", "T20"]],
        pull=False,
    ),
    # The lives cards + bar line, and Scram's side cards + target row
    "beat-score-3p": Scenario(
        label="Beat the Score · 3 players",
        mode="beat_score",
        config={"players": ["Alice", "Owen", "Carla"], "lives": 3},
        visits=[["T20", "S20", "S5"], ["S20", "S20", "S1"], ["T20", "T20", "S1"], ["S1"]],
        pull=False,
    ),
    "scram-2p": Scenario(
        label="Scram · 15–20 + Bull",
        mode="scram",
        config={"players": ["Alice", "Owen"], "targets": "cricket"},
        visits=[["S20", "S19", "S3"], ["T18", "S17", "25"], ["S18"]],
        pull=False,
    ),
    "scram-all20": Scenario(
        label="Scram · 1–20",
        mode="scram",
        config={"players": ["Alice", "Owen"], "targets": "all20"},
        visits=[["S20", "S19", "S18"], ["T17", "S16", "S1"], ["S12"]],
        pull=False,
    ),
    "scram-2v2": Scenario(
        label="Scram · 2v2 Teams",
        mode="scram",
        config={"players": ["Alice", "Carla", "Owen", "Dana"],
                "teams": [["Alice", "Carla"], ["Owen", "Dana"]]},
        visits=[["S20", "S19", "S18"], ["T17", "S16", "S1"]],
        pull=False,
    ),
    "cricket-2p": Scenario(
        label="Cricket · score",
        mode="cricket",
        config={"players": ["Alice", "Owen"], "variant": "score"},
        visits=[["T20", "T20", "S20"]],
        pull=False,
    ),
    "cricket-cutthroat": Scenario(
        label="Cricket · cut-throat",
        mode="cricket",
        config={"players": ["Alice", "Owen", "Carla"], "variant": "cutthroat"},
        visits=[["T20", "T19", "T18"]],
        pull=False,
    ),
    # Pressure: the info row Around the Clock shows only under Pressure
    "clock-pressure": Scenario(
        label="Around the Clock · Pressure",
        mode="around_the_clock",
        config={"players": ["Alice"], "pressure": True},
        visits=[["S1", "S2", "S5"], ["S9", "S9", "S9"]],
        pull=False,
    ),
    "atw-race": Scenario(
        label="Around the clock · race",
        mode="around_the_clock",
        config={"players": ["Alice", "Owen"], "bull_finish": True, "variant": "any"},
        visits=[["S1", "S1", "S2"]],
        pull=False,
    ),
    "held-review": Scenario(
        label="Batch review chrome",
        mode="x01",
        config={"start": 501},
        held=["T20", "T19"],
        pull=False,
    ),
    # The LONGEST copy the status box ever holds (layout work): the wedged-dispute
    # prompt, 104 characters, next to two held darts. Size the status box against this page —
    # if this fits, every other message does.
    "status-longest": Scenario(
        label="Status box · longest message",
        mode="x01",
        config={"start": 501},
        held=["T20", "T19"],
        pull=False,
        state={"disputed": True, "anchor_suspect": True},
    ),
    "game-over": Scenario(
        label="Game over",
        mode="x01",
        config={"start": 170},
        visits=[["T20", "T20", "BULL"]],
        pull=False,
    ),
    "online-bound": Scenario(
        label="Online match (paint fake)",
        mode="match501",
        config=dict(_MATCH501),
        visits=[["T20", "S5", "S1"]],
        pull=False,
        online=True,
    ),
    # ── Online turn line. Alice is seat 0 on THIS board. ──────────
    # Her own visit in progress: "Your turn", controls live.
    "online-your-turn": Scenario(
        label="Online · your turn",
        mode="match501",
        config=dict(_MATCH501),
        visits=[["T20", "T20", "T20"], ["S5", "S5", "S5"]],
        pull=True,
        held=["T20"],
        online=True,
        online_status={"is_my_turn": True, "slot": 0},
    ),
    # Owen mid-visit, one dart in: "Owen is throwing · dart 2 of 3", Alice's controls locked.
    "online-their-turn": Scenario(
        label="Online · opponent throwing",
        mode="match501",
        config=dict(_MATCH501),
        visits=[["T20", "T20", "T20"]],
        pull=True,
        online=True,
        online_status={"is_my_turn": False, "slot": 0, "open_visit": _ov(1, ["S20"])},
    ),
    # Owen's three darts stand, waiting for his pull: never "all good? just pull" to Alice.
    "online-their-check": Scenario(
        label="Online · opponent checking darts",
        mode="match501",
        config=dict(_MATCH501),
        visits=[["T20", "T20", "T20"], ["S20", "S20", "S20"]],
        pull=False,
        online=True,
        online_status={"is_my_turn": False, "slot": 0,
                       "open_visit": _ov(1, ["S20", "S20", "S20"])},
    ),
    # Owen on 121 throws T20 T20 (1 left) — a bust the waiting player must SEE.
    "online-their-bust": Scenario(
        label="Online · opponent busts",
        mode="match501",
        config=dict(_SHORT),
        visits=[["S1", "S1", "S1"], ["T20", "T20"]],
        pull=False,
        online=True,
        online_status={"is_my_turn": False, "slot": 0,
                       "open_visit": _ov(1, ["T20", "T20"], busted=True)},
    ),
    # Alice on 118 (Owen on 106) busts with T20 T20: the message must say 118, not 106.
    "online-my-bust": Scenario(
        label="Online · you bust",
        mode="match501",
        config=dict(_SHORT),
        visits=[["S1", "S1", "S1"], ["S5", "S5", "S5"]],
        pull=True,
        held=["T20", "T20"],
        online=True,
        online_status={"is_my_turn": True, "slot": 0},
    ),
    # Alice took leg 1 (T20 S11 BULL off 121); Owen starts leg 2 — legs 1–0 must read.
    "online-legs": Scenario(
        label="Online · after a leg",
        mode="match501",
        config=dict(_SHORT),
        visits=[["T20", "S11", "BULL"]],
        pull=True,
        online=True,
        online_status={"is_my_turn": False, "slot": 0},
    ),
    # Alice's checkout darts stand, not yet confirmed: she must hear "You win leg 1!" now,
    # and the line under it must agree with her card.
    "online-leg-won-review": Scenario(
        label="Online · you win the leg (in review)",
        mode="match501",
        config=dict(_SHORT),
        held=["T20", "S11", "BULL"],
        online=True,
        online_status={"is_my_turn": True, "slot": 0},
    ),
    # Alice pressed Confirm visit, darts still in the board: the line says pull.
    "online-after-confirm": Scenario(
        label="Online · visit confirmed, not pulled",
        mode="match501",
        config=dict(_MATCH501),
        visits=[["T20", "T20", "T20"]],
        pull=False,
        online=True,
        online_status={"is_my_turn": True, "slot": 0},
    ),
    # Alice's board restarted mid-visit: the hub counted dart 1 (S5), she threw two more.
    # The visit is FULL: slots S5(counted) S20 S20, the line says pull.
    "online-resumed-full": Scenario(
        label="Online · visit picked up part-way (full)",
        mode="match501",
        config=dict(_MATCH501),
        held=["S20", "S20"],
        online=True,
        throw_in_visit=1,
        online_status={"is_my_turn": True, "slot": 0, "resumed_darts": 1,
                       "open_visit": _ov(0, ["S5", "S20", "S20"])},
    ),
    # Owen's board went silent mid-match (contract field opponent_board).
    "online-opp-offline": Scenario(
        label="Online · opponent board offline",
        mode="match501",
        config=dict(_MATCH501),
        visits=[["T20", "T20", "T20"]],
        pull=True,
        online=True,
        online_status={"is_my_turn": False, "slot": 0,
                       "opponent_board": {"seated": True, "online": False, "last_seen": None}},
    ),
    # The first ~15 min of a real board's life: model not downloaded yet, manual taps,
    # the "🤖 no detection model yet" banner, NO Detect button.
    "no-model": Scenario(
        label="Fresh install (no model yet)",
        mode="x01",
        config={"start": 501},
        visits=[["T20", "T20", "T20"]],
        pull=True,
        has_model=False,
    ),
    "finishing50": Scenario(
        label="Finishing 50 · out 50",
        mode="finishing50",
    ),
    # S18 leaves 32 — the D16 setup. Remaining must be the oche-sized number, not
    # a tiny "32 left" under the round target. Held, not
    # committed: a pull mid-attempt is a miss on this ladder.
    "finishing50-rest": Scenario(
        label="Finishing 50 · 32 left",
        mode="finishing50",
        held=["S18"],
        pull=False,
    ),
    # a 31 left with one dart — no double finishes an odd number, so the empty
    # slot says NO OUT instead of a bare dash.
    "finishing50-noout": Scenario(
        label="Finishing 50 · no out",
        mode="finishing50",
        held=["S7", "S12"],
        pull=False,
    ),
    # The attempt on 50 failed with three darts in the board. Until the pull the
    # big number is what was left (50 - 40 = 10, under "-40"), the next number sits underneath.
    "finishing50-settled": Scenario(
        label="Finishing 50 · attempt over",
        mode="finishing50",
        held=["S19", "S20", "S1"],
        pull=False,
    ),
    # a two players — the status line needs "Rd N · M darts" too.
    "finishing50-2p": Scenario(
        label="Finishing 50 · 2 players",
        mode="finishing50",
        config={"players": ["Alice", "Owen"]},
        visits=[["S19", "S20", "S1"]],
        pull=True,
        held=["S2", "S8"],                 # Owen mid-visit, right cell was blank
    ),
    # ── The visits sheet ("whiteboard") and the chalk column.
    # Pair with the live controls on /__design (add a visit / a dart for a chosen seat).
    # Six pulled visits each, both above 170: Alice 205, Owen 208, Alice up.
    "match501-sheet": Scenario(
        label="Visits sheet · 501 match, 6 visits each",
        mode="match501",
        config=dict(_MATCH501),
        visits=_alternate(_SHEET_A, _SHEET_B),
        pull=True,
    ),
    # Seven each; Alice up on 120 (T20 S20 D20) with the checkout route showing, Owen 182.
    # The chalk "strikethrough at a checkout" report (point 4) is judged on this page.
    "match501-sheet-finish": Scenario(
        label="Visits sheet · 501 match, Alice on a finish",
        mode="match501",
        config=dict(_MATCH501),
        visits=_alternate(_SHEET_A + [["T20", "S20", "S5"]], _SHEET_B + [["S20", "S5", "S1"]]),
        pull=True,
    ),
    # Solo leg on 205: the chalk merges onto the score box in tall portrait. Add T20 live and the
    # preview crosses into a finish (145) — the checkout moment, mid-visit.
    "x01-solo-sheet": Scenario(
        label="Visits sheet · 501 solo on 205",
        mode="x01",
        config={"start": 501},
        visits=list(_SHEET_A),
        pull=True,
    ),
    # Five visits each in a three-player race: the sheet as wide as ONE of three cards.
    "x01-3p-sheet": Scenario(
        label="Visits sheet · 501 race, 3 players",
        mode="x01",
        config={"start": 501, "players": ["Alice", "Owen", "Carla"]},
        visits=_alternate(_SHEET_A[:5], _SHEET_B[:5], _SHEET_C),
        pull=True,
    ),
    # Online-bound, history on both seats, Owen (the OTHER board) to throw: open Alice's sheet,
    # then add Owen's visit live — the case that must not close it (point 3).
    "online-sheet": Scenario(
        label="Visits sheet · online, opponent to throw",
        mode="match501",
        config=dict(_MATCH501),
        visits=_alternate(_SHEET_A + [["S5", "S5", "S1"]], _SHEET_B),
        pull=True,
        online=True,
        online_status={"is_my_turn": False, "slot": 0},
    ),
}


class FakeOnlineBridge:
    """Paint-fidelity stand-in. live() is False so /game/new does not 409."""

    def __init__(self, overrides: dict | None = None):
        self.overrides = dict(overrides or {})
        self.pre_game = None        # the replica before the other board's standing darts (live control)

    def live(self) -> bool:
        return False

    def allows_scoring(self) -> bool:
        return True

    def is_my_turn(self):
        return True

    def public_status(self) -> dict:
        return {
            "bound": True,
            "match_id": "m-paint",
            "hub_status": "live",
            "is_my_turn": False,
            "name": "Alice",
            "play_url": "https://ocdarts.com/match/m-paint",
            "headless_game_ui": True,
            **self.overrides,
        }

    def join(self, *a, **k):
        return self.public_status()

    def leave(self):
        return {"bound": False}

    def void(self):
        return {"bound": False}

    def on_throw(self, *a, **k):
        pass

    def on_hold_dart(self, *a, **k):
        pass

    def on_visit_pull(self):
        pass

    def on_correct(self, *a, **k):
        pass

    def on_remove(self, *a, **k):
        pass

    def on_turn_signal(self, *a, **k):
        pass

    def on_state_changed(self):
        pass


def reset(client: TestClient) -> None:
    ctx = client.app.state.ctx
    ctx.match_port = None
    # Restore the model regime here, not per-scenario: reset() is what every switch
    # runs first, so no-model can never strand the harness in manual mode. Same swap
    # seam as the OTA hot-swap (context.py adopt_pending).
    from design.stub_rig import StubModelSource
    ctx.st.throw_source = StubModelSource()
    ctx.st.model_version = "design-stub"
    ctx.st.disputed = ctx.st.anchor_suspect = False     # Scenario.state may have set them
    r = client.post("/game/abandon", json={"reason": "design-reset"})
    if r.status_code >= 500:
        r.raise_for_status()


def _post(client: TestClient, path: str, body: dict | None = None) -> dict:
    r = client.post(path, json=body or {})
    if r.status_code >= 400:
        raise AssertionError("%s -> %s %s" % (path, r.status_code, r.text))
    return r.json() if r.content else {}


def _play_visits(client: TestClient, visits: list[list[str]], pull: bool) -> None:
    n = len(visits)
    for i, darts in enumerate(visits):
        for score in darts:
            _post(client, "/review/add", {"contact_mm": mm(score)})
        _post(client, "/visit/commit")
        more = i < n - 1
        if pull or more:
            _post(client, "/visit/new")


def apply_scenario(client: TestClient, name: str) -> dict:
    if name not in SCENARIOS:
        raise KeyError(name)
    sc = SCENARIOS[name]
    reset(client)
    if not sc.has_model:
        from trainer.throw_source import ManualThrowSource
        client.app.state.ctx.st.throw_source = ManualThrowSource()
        client.app.state.ctx.st.model_version = "unknown"
    if sc.online:
        client.app.state.ctx.match_port = FakeOnlineBridge(sc.online_status)
    if sc.mode:
        _post(client, "/game/new", {
            "mode": sc.mode,
            "player": sc.player,
            "config": sc.config,
        })
        if sc.visits:
            _play_visits(client, sc.visits, sc.pull)
        for score in sc.held:
            _post(client, "/review/add", {"contact_mm": mm(score)})
        if sc.throw_in_visit is not None:
            client.app.state.ctx.st.throw_in_visit = sc.throw_in_visit
        st = client.app.state.ctx.st
        for key, value in sc.state.items():
            if not hasattr(st, key):
                raise AttributeError("scenario %s: the pipeline state has no %r" % (name, key))
            setattr(st, key, value)
    return client.get("/status").json()


# ── Live controls (/__design/add-visit, /__design/add-dart) ────────────────────────────────
# A reviewer opens a visits sheet, then lands a visit for a chosen seat and watches whether the
# sheet stays open. Only the seat that is UP can throw: anything else is a 409 naming who is —
# never filler visits for the seats in between (those would close the sheet for the wrong reason).
# Darts go through the real routes, as _play_visits does; the default darts cannot bust or finish
# above 7 left.
LIVE_DEFAULT_DARTS = ["S5", "S1", "S1"]


class NotUp(Exception):
    """The chosen seat is not the one to throw."""


def _up(client: TestClient) -> tuple[dict, int]:
    """(status, seat to throw). A full visit still in the board is pulled first — on a real
    board the player pulls before the next one throws."""
    s = client.get("/status").json()
    if not s.get("mode") or not s.get("state"):
        raise NotUp("no game running — pick a scenario first")
    cap = int(s.get("visit_cap") or 3)
    if not s.get("held") and int(s.get("throw_in_visit") or 0) >= cap:
        _post(client, "/visit/new")
        s = client.get("/status").json()
    st = s["state"]
    seat = st.get("display_current") if s.get("held") else st.get("current")
    return s, int(seat or 0)


def _check_up(client: TestClient, seat: int) -> dict:
    s, up = _up(client)
    if s.get("is_over"):
        raise NotUp("the game is over")
    if seat != up:
        names = s["state"].get("players") or []
        who = names[up] if up < len(names) else "seat %d" % up
        raise NotUp("seat %d is not up — %s (seat %d) is to throw" % (seat, who, up))
    return s


def _standing(client: TestClient, seat: int) -> int | None:
    """Darts of `seat` standing on the hub for the OTHER board (live control), else None."""
    fb = _remote(client, seat)
    if fb is None or fb.pre_game is None:
        return None
    ov = fb.overrides.get("open_visit") or {}
    return len(ov.get("darts") or []) if ov.get("seat") == seat else None


def _fake_bridge(client: TestClient) -> "FakeOnlineBridge | None":
    mp = client.app.state.ctx.match_port
    return mp if isinstance(mp, FakeOnlineBridge) else None


def _remote(client: TestClient, seat: int) -> "FakeOnlineBridge | None":
    """The fake bridge when `seat` belongs to the OTHER board of an online scenario."""
    fb = _fake_bridge(client)
    if fb is None:
        return None
    return fb if int(fb.overrides.get("slot", 0)) != seat else None


def add_dart(client: TestClient, seat: int, dart: str = "S5") -> dict:
    """One dart for `seat`. Pass-the-board / own board: a HELD dart (batch review), what the
    cameras would add. Online, the other board: what the bridge does when its poll sees the
    hub's seq advance — the replica is rebuilt from the journal (replay_match applies EVERY
    throw_committed row, standing visit included), so the local game moves by one dart, and the
    dart also stands in open_visit (display). The replica before the first standing dart is kept,
    so add_visit can land the whole visit through the real routes."""
    n = _standing(client, seat)
    if n is None:
        _check_up(client, seat)
    elif n >= 3:
        raise NotUp("seat %d already has three darts standing — land the visit" % seat)
    fb = _remote(client, seat)
    if fb is not None:
        import copy
        from trainer.games.base import Throw
        from calibration.board_geometry import score_parts
        st = client.app.state.ctx.st
        if fb.pre_game is None:
            fb.pre_game = copy.deepcopy(st.game)
        p = mm(dart)
        sc, sector, ring = score_parts(p["x"], p["y"])
        throw = Throw(sc, sector, ring, p["x"], p["y"])
        lock = getattr(st, "scoring_lock", None)
        if lock is not None:
            with lock:
                st.game.apply_throw(throw)
        else:
            st.game.apply_throw(throw)
        ov: dict[str, Any] = dict(fb.overrides.get("open_visit") or {"seat": seat, "darts": []})
        if ov.get("seat") != seat:
            ov = {"seat": seat, "darts": []}
        prev: list = ov.get("darts") or []
        ov["darts"] = list(prev) + list(_ov(seat, [dart])["darts"])
        fb.overrides["open_visit"] = ov
        client.app.state.ctx.touch()            # the tab refetches only on a rev bump
    else:
        _post(client, "/review/add", {"contact_mm": mm(dart)})
    return client.get("/status").json()


def add_visit(client: TestClient, seat: int, darts: list[str] | None = None,
              pull: bool = True) -> dict:
    """A whole visit for `seat`: the darts (on top of any already held), confirm, and the pull.
    Online, the other board's visit lands as its pull does: the replica advances, the standing
    visit clears and the turn comes back to this board."""
    if _standing(client, seat) is None:
        _check_up(client, seat)
    s = client.get("/status").json()
    darts = list(darts or LIVE_DEFAULT_DARTS)
    fb = _remote(client, seat)
    if fb is not None and fb.pre_game is not None:
        # the standing darts are this visit's first darts: rewind the replica to before them and
        # land the whole visit through the routes (so the stats store — the chalk — has it too)
        standing = [d["score"] for d in (fb.overrides.get("open_visit") or {}).get("darts") or []]
        client.app.state.ctx.st.game = fb.pre_game
        fb.pre_game = None
        darts = (standing + darts)[:3]
        s = client.get("/status").json()
    room = int(s.get("visit_cap") or 3) - len(s.get("held") or [])
    for score in darts[:max(0, room)]:
        _post(client, "/review/add", {"contact_mm": mm(score)})
    _post(client, "/visit/commit")
    if pull:
        _post(client, "/visit/new")
    if fb is not None:
        fb.overrides.pop("open_visit", None)
    fbo = _fake_bridge(client)
    if fbo is not None:
        cur = client.get("/status").json().get("state") or {}
        fbo.overrides["is_my_turn"] = int(cur.get("current") or 0) == int(fbo.overrides.get("slot", 0))
        client.app.state.ctx.touch()
    return client.get("/status").json()
