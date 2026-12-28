"""Kind-1701 results: the verifier's checks on the signed result.

Vectors live in fixtures/pass_vectors.json (append-only). Named rows D, H and I are
copied verbatim. Rig ids are read from the fixture.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

import pytest

import trainer.ocd_verify as _verify_mod
from trainer import game_resume
from trainer import identity
from trainer.boards import board_key
from trainer.games.base import Game, Throw
from trainer.ocd_verify import (
    DELEGATION_GRACE_S,
    Replayed,
    ResultView,
    RulesError,
    SeatView,
    _posted_key,
    base_run,
    canonical_json,
    check_event,
    check_metric,
    check_vector,
    event_id,
    is_uint_str,
    parse_legs,
    replay_1701,
    replay_legs,
    replayed_metric,
    set_schnorr_verifier,
    token_throw,
    verify_result,
)
from trainer.pipeline.game_shapes import (
    SeatedCricket,
    has_player_metric,
    is_per_player_composite,
    is_ranked,
    is_seated_cricket,
    is_x01_finish,
    won_x01,
)
from trainer.tests._index_games import NINE, game, leg
from trainer.tests._vector_keys import identity_for_pubkey

@pytest.fixture(autouse=True)
def _no_schnorr_hook():
    set_schnorr_verifier(None)
    yield
    set_schnorr_verifier(None)


@pytest.fixture(autouse=True, scope="module")
def _schnorr_hook_stays_clear():
    yield
    assert _verify_mod._schnorr_verifier is None


FIXTURE = Path(__file__).parent / "fixtures" / "pass_vectors.json"
APPENDIX = Path(__file__).parent / "fixtures" / "delegation_appendix.json"
_APPENDIX_RESULTS = {"D solo": "D", "H ranked": "H", "I time unknown": "I"}
# One row per code the verifier returns, with the multiples each check needs.
_CODE_FLOOR = {
    "bad_tags": 2, "bad_legs": 2, "replay_mismatch": 3, "npub_mismatch": 1,
    "not_canonical": 1, "bad_event": 1, "bad_mp": 1, "seat_mismatch": 1,
    "name_reserved": 1, "rig_key_as_player": 1, "no_consent": 1, "wrong_venue": 1,
    "wrong_rig": 1, "outside_window": 1, "ended": 1, "too_late": 1,
}


def _obj(value: object) -> dict[str, object]:
    if type(value) is not dict:
        raise AssertionError("object")
    out: dict[str, object] = {}
    for key, val in value.items():
        if type(key) is not str:
            raise AssertionError("key")
        out[key] = val
    return out


def _load(path: Path) -> dict[str, object]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return _obj(raw)


def _rows(doc: dict[str, object], key: str) -> list[dict[str, object]]:
    raw = doc[key]
    if type(raw) is not list or len(raw) == 0:
        raise AssertionError(key)
    return [_obj(item) for item in raw]


def _str(row: dict[str, object], key: str) -> str:
    val = row[key]
    if type(val) is not str:
        raise AssertionError(key)
    return val


def _int(row: dict[str, object], key: str) -> int:
    val = row[key]
    if type(val) is not int or type(val) is bool:
        raise AssertionError(key)
    return val


def _event(row: dict[str, object]) -> dict[str, object]:
    return _obj(row["event"])


def _body(evt: dict[str, object]) -> dict[str, object]:
    raw = json.loads(_str(evt, "content"))
    return _obj(raw)


def _int_map(raw: object, what: str) -> dict[str, int] | None:
    if raw is None:
        return None
    src = _obj(raw)
    out: dict[str, int] = {}
    for key, val in src.items():
        if type(val) is not int or type(val) is bool:
            raise AssertionError(what)
        out[key] = val
    return out


def _str_map(raw: object, what: str) -> dict[str, str] | None:
    if raw is None:
        return None
    src = _obj(raw)
    out: dict[str, str] = {}
    for key, val in src.items():
        if type(val) is not str:
            raise AssertionError(what)
        out[key] = val
    return out


DOC = _load(FIXTURE)
_RESULTS = _rows(DOC, "results_1701")
_METRICS = _rows(DOC, "metrics")
_BY_NAME = {_str(r, "name"): r for r in _RESULTS}


def _by(name: str) -> dict[str, object]:
    row = _BY_NAME.get(name)
    if row is None:
        raise AssertionError(name)
    return row


def _verify(row: dict[str, object]) -> tuple[str, ResultView | None]:
    evt = _event(row)
    try:
        view = verify_result(
            evt, rig_id=_str(row, "rig_id"), receive_ts=_int(row, "receive_ts"),
            ends=_int_map(row.get("ends"), "ends"),
            known_passes=_str_map(row.get("known_passes"), "known_passes"),
        )
    except RulesError as e:
        return e.code, None
    return "ok", view


def _rig_ids() -> list[str]:
    found: list[str] = []
    for row in _RESULTS:
        rid = row.get("rig_id")
        if type(rid) is str and rid not in found:
            found.append(rid)
    if len(found) < 2:
        raise AssertionError("rig ids")
    return found


def _first_expiry(row: dict[str, object]) -> int:
    """The first embedded pass's expiration tag. The row's pass has one."""
    body = _body(_event(row))
    passes = body["passes"]
    if type(passes) is not list or len(passes) == 0:
        raise AssertionError("passes")
    pas = _obj(passes[0])
    tags = pas["tags"]
    if type(tags) is not list:
        raise AssertionError("tags")
    for tag in tags:
        if type(tag) is not list or len(tag) != 2:
            continue
        val = tag[1]
        if tag[0] == "expiration" and type(val) is str and is_uint_str(val):
            return int(val)
    raise AssertionError("expiration")


def _gid() -> str:
    expect = _obj(_by("D solo")["expect"])
    return _str(expect, "gid")


@pytest.mark.parametrize("row", _RESULTS, ids=[_str(r, "name") for r in _RESULTS])
def test_result_row(row: dict[str, object]) -> None:
    evt = _event(row)
    assert event_id(evt) == evt["id"]
    if row.get("expect") == "wrong_kind":
        with pytest.raises(RulesError) as ei:
            check_event(evt, kinds={1701})
        assert ei.value.code == "wrong_kind"
    else:
        check_event(evt, kinds={1701})
    check_vector("results_1701", row, document=DOC)
    expect = row["expect"]
    if type(expect) is not dict:
        return
    code, view = _verify(row)
    assert code == "ok"
    assert type(view) is ResultView
    assert view.event_id == evt["id"]
    assert view.pubkey == evt["pubkey"]
    assert view.ranked is _has_pair(evt["tags"], "rk", "1")
    assert view.time_unknown is _has_pair(evt["tags"], "tu", "1")


def test_every_refusal_code_has_its_rows() -> None:
    counts: dict[str, int] = {}
    for row in _RESULTS:
        expect = row["expect"]
        code = expect if type(expect) is str else "ok"
        if type(code) is not str:
            raise AssertionError(_str(row, "name"))
        counts[code] = counts.get(code, 0) + 1
    for code, floor in _CODE_FLOOR.items():
        assert counts.get(code, 0) >= floor, code
    assert counts.get("ok", 0) >= len(_APPENDIX_RESULTS)


def test_appendix_results_are_verbatim_and_ids_recompute() -> None:
    appendix = _load(APPENDIX)
    for name, letter in _APPENDIX_RESULTS.items():
        evt = _event(_by(name))
        assert evt == _obj(appendix[letter]), name
        assert event_id(evt) == evt["id"], name
        check_event(evt, kinds={1701})


def test_tu_mismatch_is_reported_before_a_wrong_cor() -> None:
    """The row breaks step 2 (tu tag) and step 4b (cor). Step 2 wins."""
    row = _by("order tu before cor")
    evt = _event(row)
    body = _body(evt)
    assert body["tu"] is True
    assert not _has_pair(evt["tags"], "tu", "1")
    assert body["cor"] == 1
    legs = body["legs"]
    assert type(legs) is list and "!" not in json.dumps(legs)
    assert _verify(row) == ("bad_tags", None)


def test_seat_name_is_compared_to_the_raw_tag() -> None:
    """PassView.name is stripped. Step 4 compares the pl name to the raw tag."""
    row = _by("npub name")
    evt = _event(row)
    body = _body(evt)
    pl = body["pl"]
    passes = body["passes"]
    assert type(pl) is list and type(passes) is list and len(pl) == 1 and len(passes) == 1
    seat_name = _obj(pl[0])["name"]
    raw = _raw_name(_obj(passes[0]))
    assert type(seat_name) is str and type(raw) is str
    assert raw != seat_name
    assert raw.strip() == seat_name
    assert _verify(row) == ("npub_mismatch", None)


def test_rig_binding_is_reported_before_the_name() -> None:
    row = _by("npub name")
    assert _verify(row)[0] == "npub_mismatch"
    home = _body(_event(row))["rig"]
    assert type(home) is str
    other = next(rid for rid in _rig_ids() if rid != home)
    with pytest.raises(RulesError) as ei:
        verify_result(_event(row), rig_id=other, receive_ts=_int(row, "receive_ts"))
    assert ei.value.code == "wrong_rig"


_WINDOW_ONLY = {
    "outside window": "before",
    "played after expiry": "expiry",
    "ended": "at_end",
    "played after ended": "after_ended",
    "ended after created": "ended_late",
    "created after receive": "created_late",
}


def _pass_created(row: dict[str, object]) -> int:
    body = _body(_event(row))
    passes = body["passes"]
    if type(passes) is not list or len(passes) == 0:
        raise AssertionError("passes")
    return _int(_obj(passes[0]), "created_at")


def _pass_id(row: dict[str, object]) -> str:
    body = _body(_event(row))
    pl = body["pl"]
    if type(pl) is not list or len(pl) == 0:
        raise AssertionError("pl")
    return _str(_obj(pl[0]), "pass")


def _window_flags(row: dict[str, object]) -> dict[str, bool]:
    """The six step 5 bounds, each as its own flag. 300 is the clock skew."""
    evt = _event(row)
    body = _body(evt)
    played = _int(body, "played_ts")
    ended = _int(body, "ended_ts")
    created = _int(evt, "created_at")
    receive = _int(row, "receive_ts")
    ends = _int_map(row.get("ends"), "ends")
    pid = _pass_id(row)
    at_end = ends is not None and pid in ends and played >= ends[pid]
    return {
        "before": played < _pass_created(row) - 300,
        "expiry": played > _first_expiry(row),
        "at_end": at_end,
        "after_ended": played > ended,
        "ended_late": ended > created + 300,
        "created_late": created > receive + 300,
    }


@pytest.mark.parametrize("name,only", list(_WINDOW_ONLY.items()))
def test_each_window_bound_breaks_one_check(name: str, only: str) -> None:
    """Deleting any one condition in ``_windows`` turns this row into a pass."""
    row = _by(name)
    hot = [key for key, on in _window_flags(row).items() if on]
    assert hot == [only], name
    code, view = _verify(row)
    assert view is None
    assert code == ("ended" if only == "at_end" else "outside_window")


def test_window_is_reported_before_grace() -> None:
    row = _by("outside window")
    assert _verify(row) == ("outside_window", None)
    late = _first_expiry(row) + DELEGATION_GRACE_S + 1
    with pytest.raises(RulesError) as ei:
        verify_result(_event(row), rig_id=_str(row, "rig_id"), receive_ts=late)
    assert ei.value.code == "outside_window"


def test_time_unknown_skips_the_window_and_still_checks_grace() -> None:
    row = _by("I time unknown")
    code, view = _verify(row)
    assert code == "ok" and type(view) is ResultView and view.time_unknown is True
    late = _first_expiry(row) + DELEGATION_GRACE_S + 1
    with pytest.raises(RulesError) as ei:
        verify_result(_event(row), rig_id=_str(row, "rig_id"), receive_ts=late)
    assert ei.value.code == "too_late"


def test_base_run_strips_stacked_suffixes_and_not_a_trailing_newline() -> None:
    gid = _gid()
    assert base_run(gid + "-p0-fin") == gid
    assert base_run(gid + "-l2-fin") == gid
    assert base_run(gid + "-p0-l2-fin") == gid
    newline = gid + "-p0-fin\n"
    assert base_run(newline) == newline
    # [0-9] does not match an Arabic digit, so the seat suffix stays and only -fin goes.
    # \d would have consumed the whole suffix. $ would have stripped the newline case.
    arabic = gid + "-p\u0660-fin"
    assert base_run(arabic) == gid + "-p\u0660"
    with pytest.raises(RulesError) as ei:
        base_run(None)
    assert ei.value.code == "bad_event"


def test_a_long_id_costs_no_more_than_its_length() -> None:
    begin = time.perf_counter()
    assert base_run("-p1" * 100_000 + "x") == "-p1" * 100_000 + "x"
    assert base_run("x" + "-p1-l2-fin" * 30_000) == "x"
    assert base_run("x-p" + "1" * 300_000) == "x"
    assert time.perf_counter() - begin < 2


@pytest.mark.parametrize("gid, ok", [
    ("r-1", True), ("a" * 128, True), ("pub-pi-session-10", True), ("r-final", True), ("cy-p", True),
    ("", False), ("a" * 129, False), ("r-1-p0", False), ("r-1-l2", False), ("r-1-fin", False), ("-p1", False),
])
def test_the_id_of_a_game_is_short_and_is_no_id_of_one_of_its_rows(gid: str, ok: bool) -> None:
    """`r-1-p0` names the row of seat 0 of the game `r-1`, so a game cannot have that id."""
    evt = game("board-a", gid, ["ann"], [leg(NINE)])
    if ok:
        assert verify_result(evt).gid == gid
        return
    with pytest.raises(RulesError) as ei:
        verify_result(evt)
    assert (ei.value.code, str(ei.value)) == ("bad_event", "gid")


@pytest.mark.parametrize("row", _METRICS, ids=[_str(r, "name") for r in _METRICS])
def test_metric_row(row: dict[str, object]) -> None:
    check_vector("metrics", row, document=DOC)


def test_replayed_metric_matches_the_board(monkeypatch: pytest.MonkeyPatch) -> None:
    """What score.py would post, from replay_game plus boards.board_key, equals replayed_metric."""
    bucket: list[object] = []
    _capture(monkeypatch, bucket)
    posted_by_result: dict[str, dict[tuple[str, str], float]] = {}
    for row in _METRICS:
        result = _str(row, "result")
        if result not in posted_by_result:
            bucket.clear()
            posted_by_result[result] = _board_posts(_by(result), bucket)
        code, view = _verify(_by(result))
        assert code == "ok" and type(view) is ResultView
        board, run = _str(row, "board_key"), _str(row, "run_id")
        got = replayed_metric(view, board, run)
        posted = posted_by_result[result].get((board, run))
        claimed = row["claimed"]
        assert type(claimed) is float
        if posted is None:
            assert got is None, _str(row, "name")
        else:
            assert type(got) is float and abs(got - posted) <= 1e-6, _str(row, "name")
        if _str(row, "expect") == "ok":
            assert posted is not None and abs(posted - claimed) <= 1e-6, _str(row, "name")
        elif posted is not None:
            assert abs(posted - claimed) > 1e-6, _str(row, "name")


def test_a_non_object_is_bad_event() -> None:
    with pytest.raises(RulesError) as ei:
        verify_result(["nope"])
    assert ei.value.code == "bad_event"


def _raw_name(pas: dict[str, object]) -> str:
    tags = pas["tags"]
    if type(tags) is not list:
        raise AssertionError("tags")
    for tag in tags:
        if type(tag) is list and len(tag) == 2 and tag[0] == "name" and type(tag[1]) is str:
            return tag[1]
    raise AssertionError("name")


def _capture(monkeypatch: pytest.MonkeyPatch, bucket: list[object]) -> None:
    """replay_game drops apply_throw's events. Keep them: match legs are posted from those."""
    real = game_resume._rebuild_game

    def wrapped(mode: str, config: dict[str, object]) -> object:
        game = real(mode, config)
        apply = getattr(game, "apply_throw")

        def wrapped_apply(t: Throw) -> object:
            evs = apply(t)
            if type(evs) is list:
                bucket.extend(evs)
            return evs

        setattr(game, "apply_throw", wrapped_apply)
        return game

    monkeypatch.setattr(game_resume, "_rebuild_game", wrapped)


def _board_posts(row: dict[str, object], bucket: list[object]) -> dict[tuple[str, str], float]:
    """The rows record_highscore and commit() would post for this finished game.

    x01 keys come from boards.board_key, the same call post_x01_finish makes. A
    straight checkout posts no x01_finish row. Match legs come from the leg events
    (the subs are reset before the game object is inspected). Unpinned and abandoned
    runs post nothing.
    """
    body = _body(_event(row))
    if body.get("rules") != "ocd-rules-1" or body.get("outcome") != "finished":
        return {}
    mode = body["mode"]
    mp = _obj(body["mp"])
    legs = body["legs"]
    pl = body["pl"]
    if type(mode) is not str or type(legs) is not list or type(pl) is not list or len(pl) < 1:
        raise AssertionError("shape")
    seats = len(pl)
    parsed = parse_legs(legs, seats)
    cfg: dict[str, object] = dict(mp)
    cfg["players"] = [str(i) for i in range(seats)]
    cfg["leg_starter"] = parsed[0].s
    if mode == "match501":
        ltw = cfg.get("legs_to_win")
        if type(ltw) is int and len(parsed) == 2 * ltw - 1:
            cfg["decider_starter"] = parsed[-1].s
    throws: list[dict[str, object]] = []
    round_idx = 0
    first = True
    for one_leg in parsed:
        for visit in one_leg.visits:
            if not first:
                round_idx += 1
            first = False
            for tok in visit.tokens:
                thrown = token_throw(tok)
                throws.append({
                    "score": thrown.score, "sector": thrown.sector, "ring": thrown.ring,
                    "round_idx": round_idx,
                })
    game = game_resume.replay_game(mode, cfg, throws)
    # replay_game pulls for the display target only. Step 4b is one more pull
    # while the game is still open (a catch-up race ends on that pull).
    over = getattr(game, "is_over", None)
    pull = getattr(game, "new_visit", None)
    if over is False and callable(pull):
        pull()
    if not isinstance(game, Game):
        raise AssertionError("game")
    posts: dict[tuple[str, str], float] = {}
    gid = _str(body, "gid")
    _leg_posts(game, bucket, gid, posts)
    if is_per_player_composite(game):
        if getattr(game, "base", game.name) == "x01":
            for i, sub in enumerate(game.games):
                if won_x01(sub):
                    start = getattr(sub, "start", None)
                    if type(start) is not int:
                        raise AssertionError("start")
                    _note_x01(posts, start, sub.out, sub.darts, sub.finish, "%s-p%d" % (gid, i),
                              getattr(sub, "double_in", False) is True)
        return posts
    if is_seated_cricket(game):
        _cricket_posts(game, gid, posts)
        return posts
    if is_ranked(game) and getattr(game, "result", None) is not None:
        return posts
    if is_x01_finish(game) and getattr(game, "won", False):
        start = getattr(game, "start", None)
        out_rule = getattr(game, "out", None)
        darts = getattr(game, "darts", None)
        if type(start) is not int or type(out_rule) is not str or type(darts) is not int:
            raise AssertionError("solo")
        _note_x01(posts, start, out_rule, darts, getattr(game, "finish", None), gid,
                  getattr(game, "double_in", False) is True)
    return posts


def _note_x01(posts: dict[tuple[str, str], float], start: int, out_rule: str, darts: int,
              finish: object, run: str, double_in: bool = False) -> None:
    # trainer/pipeline/score.py post_x01_finish: darts on the combo board, and the
    # checkout on x01_finish only when the out is double, the finish is non-zero,
    # and the game is not double-in.
    posts[(board_key(start, out_rule, double_in), run)] = float(darts)
    if out_rule == "double" and type(finish) is int and finish != 0 and not double_in:
        posts[("x01_finish", run + "-fin")] = float(finish)


def _leg_posts(game: Game, events: list[object], gid: str,
               posts: dict[tuple[str, str], float]) -> None:
    # commit() posts a won leg from leg_complete, or from game_over when the game is legged.
    if getattr(game, "legged", False) is not True:
        return
    players = getattr(game, "players", None)
    games = getattr(game, "games", None)
    if type(players) is not list or type(games) is not list:
        return
    names = [p for p in players if type(p) is str]
    if len(names) != len(players):
        return
    for ev in events:
        payload = getattr(ev, "payload", None)
        et = getattr(ev, "type", None)
        if type(payload) is not dict:
            continue
        if et != "leg_complete" and not (et == "game_over" and "winner" in payload):
            continue
        winner = payload.get("winner")
        if type(winner) is not str:
            continue
        raw_darts = payload.get("darts") or payload.get("leg_darts") or 0
        out_rule = payload.get("out", "double")
        leg = payload.get("leg", 0)
        if type(raw_darts) is not int or type(out_rule) is not str or type(leg) is not int:
            raise AssertionError("leg")
        try:
            wi = next(i for i, p in enumerate(names) if p.strip().lower() == winner.strip().lower())
        except StopIteration:
            continue
        if wi >= len(games):
            continue
        start = getattr(games[wi], "start", None)
        if type(start) is not int:
            raise AssertionError("leg start")
        double_in = getattr(games[wi], "double_in", False) is True
        _note_x01(posts, start, out_rule, raw_darts, payload.get("finish"), "%s-l%d" % (gid, leg),
                  double_in)


def _has_pair(tags: object, name: str, value: str) -> bool:
    if type(tags) is not list:
        raise AssertionError("tags")
    for tag in tags:
        if type(tag) is not list or len(tag) != 2:
            continue
        if tag[0] == name and tag[1] == value:
            return True
    return False


def _cricket_posts(game: SeatedCricket, gid: str, posts: dict[tuple[str, str], float]) -> None:
    # record_highscore's seated-cricket branch. Random and hidden post nothing.
    # Noscore posts a seat only when it closed. Cutthroat posts only the winner.
    if getattr(game, "targets_mode", "standard") != "standard":
        return
    variant = game.variant
    players = game.players
    closed = game.all_closed
    if not has_player_metric(game):
        return
    metric_of = game.player_metric
    n = len(players)
    winner = getattr(game, "_winner", None)
    for i in range(n):
        if variant == "noscore" and not closed(i):
            continue
        if variant == "cutthroat" and (n < 2 or winner != i):
            continue
        posts[("cricket", "%s-p%d" % (gid, i))] = float(metric_of(i))


def _loose(fn: Callable[..., object], *args: object, **kwargs: object) -> str:
    try:
        fn(*args, **kwargs)
    except RulesError as err:
        return err.code
    return "ok"


def _tag_list(evt: dict[str, object]) -> list[list[str]]:
    raw = evt["tags"]
    if type(raw) is not list:
        raise AssertionError("tags")
    out: list[list[str]] = []
    for tag in raw:
        if type(tag) is not list or len(tag) != 2:
            raise AssertionError("tag")
        if type(tag[0]) is not str or type(tag[1]) is not str:
            raise AssertionError("tag")
        out.append([tag[0], tag[1]])
    return out


def _copied(body: dict[str, object]) -> dict[str, object]:
    return _obj(json.loads(canonical_json(body)))


def _sign_like(src: dict[str, object], body: dict[str, object],
               tags: list[list[str]]) -> dict[str, object]:
    pk = src["pubkey"]
    if type(pk) is not str:
        raise AssertionError("pubkey")
    who = identity_for_pubkey(pk)
    unsigned: dict[str, object] = {
        "kind": src["kind"],
        "created_at": src["created_at"],
        "tags": tags,
        "content": canonical_json(body),
    }
    signed = _obj(identity.sign_event(who, unsigned))
    if event_id(signed) != signed["id"]:
        raise AssertionError("id")
    return signed


def _first_pid(body: dict[str, object]) -> str:
    pl = body["pl"]
    if type(pl) is not list or len(pl) == 0:
        raise AssertionError("pl")
    seat = _obj(pl[0])
    pid = seat.get("pass")
    if type(pid) is not str:
        raise AssertionError("pass")
    return pid


def _result_code(evt: dict[str, object], **extra: object) -> str:
    row = _by("D solo")
    kw: dict[str, object] = {
        "rig_id": _str(row, "rig_id"),
        "receive_ts": _int(row, "receive_ts"),
    }
    kw.update(extra)
    return _loose(verify_result, evt, **kw)


def _retarget(tags: list[list[str]], name: str, value: str) -> None:
    for tag in tags:
        if tag[0] == name:
            tag[1] = value
            return
    raise AssertionError(name)


def _edit_seat(body: dict[str, object], key: str, value: object) -> None:
    pl = body["pl"]
    if type(pl) is not list or len(pl) == 0:
        raise AssertionError("pl")
    seat = _obj(pl[0])
    seat[key] = value
    nxt: list[object] = [seat]
    for item in pl[1:]:
        nxt.append(item)
    body["pl"] = nxt


def test_one_broken_result_field_is_its_own_code() -> None:
    """Each input is accepted, or refused under another code, once that raise is gone."""
    src = _event(_by("D solo"))
    base = _body(src)
    assert _result_code(src) == "ok"

    def run(code: str, name: str) -> None:
        body = _copied(base)
        tags = _tag_list(src)
        if name == "wide tag":
            tags[0] = ["v", "1", "x"]
        elif name == "short tags":
            del tags[1:]
        elif name == "trailing tag":
            tags.append(["zz", "1"])
        elif name == "v":
            body["v"] = 2
        elif name == "gid":
            body["gid"] = "other"
        elif name == "mode":
            body["mode"] = "nope"
            _retarget(tags, "m", "nope")
        elif name == "tu":
            body["tu"] = 1
            tags.append(["tu", "1"])
        elif name == "extra":
            body["extra"] = 1
        elif name == "rig":
            body["rig"] = 1
        elif name == "played":
            ended = body["ended_ts"]
            if type(ended) is not int:
                raise AssertionError("ended")
            body["played_ts"] = True
            body["dur"] = ended - 1
        elif name == "empty pl":
            body["pl"] = []
            body["passes"] = []
        elif name == "seat":
            _edit_seat(body, "seat", 5)
        elif name == "pk":
            _edit_seat(body, "pk", "ab" * 32)
        elif name == "name":
            _edit_seat(body, "name", 1)
        elif name == "pass id":
            _edit_seat(body, "pass", "cd" * 32)
        elif name == "passes":
            passes = body["passes"]
            if type(passes) is not list or len(passes) != 1:
                raise AssertionError("passes")
            body["passes"] = [passes[0], passes[0]]
        elif name == "win":
            body["win"] = 5
        elif name == "legs":
            body["legs"] = "x"
        elif name == "rules":
            body["rules"] = "nope"
        elif name == "outcome":
            body["outcome"] = "nope"
        elif name == "cor":
            body["cor"] = -1
        elif name == "mp":
            body["rules"] = "ocd-unpinned-0"
            body["mode"] = "killer"
            body["mp"] = []
            _retarget(tags, "m", "killer")
        elif name == "mode tag":
            # The m tag stays x01. Agreeing both sides would skip this check.
            body["mode"] = "cricket"
        elif name == "pk shape":
            _edit_seat(body, "pk", "zz")
        elif name == "anon":
            body["pl"] = [{"seat": 0, "anon": False}]
            body["passes"] = []
        else:
            raise AssertionError(name)
        assert _result_code(_sign_like(src, body, tags)) == code, name

    run("bad_tags", "wide tag")
    run("bad_tags", "short tags")
    run("bad_tags", "trailing tag")
    run("bad_tags", "v")
    run("bad_tags", "gid")
    run("bad_mp", "mode")
    run("bad_event", "tu")
    run("bad_event", "extra")
    run("bad_event", "rig")
    run("bad_event", "played")
    run("bad_event", "empty pl")
    run("bad_event", "seat")
    run("npub_mismatch", "pk")
    run("bad_event", "name")
    run("bad_event", "pass id")
    run("bad_event", "passes")
    run("bad_event", "win")
    run("bad_event", "legs")
    run("bad_mp", "rules")
    run("bad_event", "outcome")
    run("bad_event", "cor")
    run("bad_event", "mp")
    run("bad_tags", "mode tag")
    run("bad_event", "pk shape")
    run("bad_event", "anon")


def test_an_open_end_is_not_an_end_and_bad_arguments_are_bad_event() -> None:
    src = _event(_by("D solo"))
    row = _by("D solo")
    pid = _first_pid(_body(src))
    assert _result_code(src) == "ok"
    open_ends: dict[str, int | None] = {pid: None}
    assert _result_code(src, ends=open_ends) == "ok"
    assert _result_code(src, ends={pid: True}) == "bad_event"
    assert _result_code(src, known_passes={pid: 1}) == "bad_event"
    assert _result_code(src, receive_ts=True) == "bad_event"
    assert _result_code(src, grace_s=1.5) == "bad_event"
    assert _loose(
        verify_result, src, rig_id=_str(row, "rig_id"),
        receive_ts=_int(row, "receive_ts"), grace_s=-1,
    ) == "bad_event"


def test_a_receipt_after_the_end_grace_is_too_late() -> None:
    """Expiry grace is equal-ok. The end is one second earlier, so the same receipt is late."""
    row = _by("I time unknown")
    evt = _event(row)
    pid = _first_pid(_body(evt))
    exp = _first_expiry(row)
    receive = exp + DELEGATION_GRACE_S
    assert _loose(
        verify_result, evt, rig_id=_str(row, "rig_id"), receive_ts=_int(row, "receive_ts"),
    ) == "ok"
    assert _loose(
        verify_result, evt, rig_id=_str(row, "rig_id"), receive_ts=receive,
        ends={pid: exp - 1},
    ) == "too_late"


def test_replay_1701_refuses_a_missing_field_and_a_string_pl() -> None:
    body = _body(_event(_by("D solo")))
    honest: dict[str, object] = {
        "mode": body["mode"], "mp": body["mp"], "pl": body["pl"], "legs": body["legs"],
    }
    replay_1701(honest)
    assert _loose(replay_1701, {}) == "bad_event"
    bad = dict(honest)
    bad["pl"] = "x"
    assert _loose(replay_1701, bad) == "bad_event"


def test_a_metric_string_that_round_trips_is_still_a_mismatch() -> None:
    code, view = _verify(_by("D solo"))
    assert code == "ok" and type(view) is ResultView
    got = replayed_metric(view, "x01", view.gid)
    assert type(got) is float
    text = repr(got)
    assert float(text) == got
    assert _loose(check_metric, view, "x01", view.gid, text) == "metric_mismatch"


def test_abandoned_with_a_correction_and_no_darts_is_bad_legs() -> None:
    row = _by("abandoned")
    src = _event(row)
    assert _loose(
        verify_result, src, rig_id=_str(row, "rig_id"), receive_ts=_int(row, "receive_ts"),
    ) == "ok"
    body = _body(src)
    assert body["win"] is None and body["legs"] == [] and body["cor"] == 0
    body["cor"] = 1
    signed = _sign_like(src, body, _tag_list(src))
    assert _loose(
        verify_result, signed, rig_id=_str(row, "rig_id"), receive_ts=_int(row, "receive_ts"),
    ) == "bad_legs"


# Starts the setup UI offers, both outs, with and without double-in.
_UI_STARTS = (170, 301, 501, 701)
_UI_OUTS = ("double", "straight")


def _seat(n: int) -> SeatView:
    return SeatView(seat=n, pk=None, pass_id=None, name=None, anon=True)


def _view(mode: str, gid: str, seats: int, replayed: Replayed) -> ResultView:
    return ResultView(
        event_id="a" * 64, pubkey="b" * 64, gid=gid, mode=mode, rules="ocd-rules-1",
        outcome="finished", played_ts=1, ended_ts=2, time_unknown=False, ranked=False,
        seats=tuple(_seat(i) for i in range(seats)), replayed=replayed,
    )


def test_posted_key_agrees_with_board_key() -> None:
    """The verifier's key and the board's key are the same string for every UI start."""
    for start in _UI_STARTS:
        for out in _UI_OUTS:
            for double_in in (False, True):
                assert _posted_key(start, out, double_in) == board_key(start, out, double_in)


def test_double_in_metric_is_the_double_in_board() -> None:
    """A double-in checkout posts on the double-in board, and not on x01_finish."""
    solo = replay_legs(
        "x01", {"start": 101, "double_out": True, "double_in": True}, 1,
        [{"s": 0, "t": "0:D20,S1,S20|0:D20"}],
    )
    assert solo.darts == [4] and solo.finish == [40]
    view = _view("x01", "r-di101", 1, solo)
    assert replayed_metric(view, "x01_101_di", "r-di101") == 4.0
    assert replayed_metric(view, "x01_101", "r-di101") is None
    assert replayed_metric(view, "x01", "r-di101") is None
    assert replayed_metric(view, "x01_finish", "r-di101-fin") is None

    dido = replay_legs(
        "x01", {"start": 501, "double_out": True, "double_in": True}, 1,
        [{"s": 0, "t": "0:D20,T20,T20|0:T20,T20,T20|0:T20,S1,T20|0:D20"}],
    )
    # The opening double scores, then the checkout is D20.
    assert dido.win == 0
    view501 = _view("x01", "r-dido", 1, dido)
    assert replayed_metric(view501, "x01_di", "r-dido") == float(dido.darts[0])
    assert replayed_metric(view501, "x01", "r-dido") is None
    assert replayed_metric(view501, "x01_finish", "r-dido-fin") is None

    race = replay_legs(
        "x01",
        {"start": 101, "double_out": True, "double_in": True, "catch_up": False},
        2,
        [{"s": 0, "t": "0:D20,S1,S20|1:D20,S1,S20|0:D20|1:0,0,0"}],
    )
    assert race.win == 0 and race.darts[0] == 4
    multi = _view("x01", "r-di2", 2, race)
    assert replayed_metric(multi, "x01_101_di", "r-di2-p0") == 4.0
    assert replayed_metric(multi, "x01_101", "r-di2-p0") is None
    assert replayed_metric(multi, "x01_finish", "r-di2-p0-fin") is None

    match = replay_legs(
        "match501",
        {"start": 101, "double_out": True, "double_in": True, "legs_to_win": 1},
        2,
        [{"s": 0, "t": "0:D20,S1,S20|1:D20,S1,S20|0:D20"}],
    )
    assert match.leg_rows is not None and match.leg_rows[0][0] == 0
    ranked = _view("match501", "r-dim", 2, match)
    assert replayed_metric(ranked, "x01_101_di", "r-dim-l1") == float(match.leg_rows[0][1])
    assert replayed_metric(ranked, "x01_101", "r-dim-l1") is None
    assert replayed_metric(ranked, "x01_finish", "r-dim-l1-fin") is None


def test_straight_in_still_posts_the_plain_board() -> None:
    """Without double-in the 501 double-out board stays x01, and a checkout stays on x01_finish."""
    solo = replay_legs(
        "x01", {"start": 501, "double_out": True}, 1,
        [{"s": 0, "t": "0:T20,T20,T20|0:T20,T20,T20|0:T20,T19,D12"}],
    )
    view = _view("x01", "r-plain", 1, solo)
    assert replayed_metric(view, "x01", "r-plain") == 9.0
    assert replayed_metric(view, "x01_di", "r-plain") is None
    assert replayed_metric(view, "x01_finish", "r-plain-fin") == 141.0
