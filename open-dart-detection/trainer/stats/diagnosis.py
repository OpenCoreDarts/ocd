"""The one diagnosis line under an X01 result: the player's weakest double, a finish they keep
starting another way than the board suggests when the board's way keeps a finish after a single
and theirs does not, or where their scoring darts sit against the treble they throw at.

No line is the default. A line is a claim about the player, so it is only made when the darts
carry it, and it always says how many darts it rests on.

Every threshold below is fixed from the seeded runs. A line names the weakest
double, a finish started another way, or where scoring darts sit against the treble.
Pure, no I/O: `recap.py` reads the games and hands them in.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict

from calibration.board_model import SECTOR_ORDER
from trainer.games.finish import checkout_route
from trainer.stats.scoring_aim import attribute, read_aim, scoring_darts
from trainer.stats.x01_metrics import checked_out, double_number, live

# --- (a) the weakest double ---
# Darts at ONE double before anything is said about it.
MIN_DARTS = 10
# Darts at the player's other doubles: the rate the weak one is compared with.
MIN_OTHER = 20
# The weak double's rate must be at most this share of the rate on the others ...
MAX_RATIO = 0.5
# ... and a gap that size must come up by chance less often than this, over ALL the doubles
# tested at once (the cut per double is ALPHA / number of doubles with MIN_DARTS).
ALPHA = 0.01
# Only the player's newest darts at a double are read: a weakness of last year is not today's.
DOUBLE_WINDOW = 500

# --- (b) a route played against the board's ---
# The same other number, on the same score, this many times ...
ROUTE_MIN = 5
# ... and in at least this share of the darts thrown on that score.
ROUTE_SHARE = 0.8
# A dart this many sectors from the board's target was not thrown at it (54 degrees or more).
ROUTE_APART = 3
# Only finishes above this, with three darts in hand: under it a single can be a chosen set-up.
ROUTE_MIN_LEFT = 100

# --- (c) the treble bias ---
# Only the player's newest scoring darts with a resting point are read.
BIAS_WINDOW = 800
# Only darts this close to the treble's centre are measured. The circle lies wholly on the scoring
# board for every treble (103 + 60 < 170), so a dart lost off the board's edge cannot tilt the
# mean; cut the same on every side, it can only pull the mean TOWARDS the centre.
BIAS_REACH_MM = 60.0
# Darts measured at that treble, and the games they come from, before anything is said.
BIAS_MIN_DARTS = 200
BIAS_MIN_GAMES = 8
# The offset must be at least this: half the height of the treble (99 to 107 mm), so the middle
# of the group sits on the wire or past it.
BIAS_MIN_MM = 5.0
# ... and FOR SURE past what the board itself can be off by: the mean less BIAS_SE standard errors
# must clear BIAS_BOARD_MM, the largest signed radial error measured on a board (3.7 mm).
# Gate chosen on seeded players with that board error added:
# a centred player on a 3.7 mm-off board gets a line in
# at most 0.75 % of runs, a true 7 mm offset is found in 63 % (23 % under the old "5 mm for sure"
# rule, which no real player cleared). The standard error is taken over GAMES, not darts: one odd
# session must not carry the claim.
BIAS_BOARD_MM = 3.7
BIAS_SE = 3.0
# A group further than this from the treble is not a treble group with an offset.
BIAS_MAX_MM = 20.0


def _double_label(ctx: dict) -> str | None:
    """'D16' from the game's stamp ("D16"; older rows and fixtures carry the number). The bull
    is left out: on 50 with darts in hand many players set up, so a dart there is not always a
    dart at the bull."""
    if not ctx.get("at_double"):
        return None
    dt = ctx.get("double_target")
    if dt is None:
        rb = ctx.get("remaining_before")
        dt = (rb // 2) if isinstance(rb, int) and rb % 2 == 0 else None
    n = double_number(dt)
    return None if n is None else "D%d" % n


def double_darts(throws) -> list[tuple[str, bool]]:
    """(double, hit) for every counted dart at a double, in the order thrown."""
    out = []
    for t in live(throws):
        ctx = t.get("context") or {}
        lab = _double_label(ctx)
        if lab is not None:
            out.append((lab, checked_out(ctx)))
    return out


def _tail(k: int, n: int, k_other: int, n_other: int) -> float:
    """Fisher's exact test, one side: the chance of `k` or fewer hits among these `n` darts if
    they and the other darts were hit at one and the same rate."""
    total, hits = n + n_other, k + k_other
    denom = math.comb(total, n)
    return sum(math.comb(hits, i) * math.comb(total - hits, n - i)
               for i in range(0, k + 1) if n - i <= total - hits) / denom


def double_drill(label: str | None) -> dict | None:
    """The practice a double gets: Checkout Routes on that double alone,
    10 visits, 30 darts. Own routes post to the custom board, never to the fixed-route leaderboard
    (games/checkout_routes.py). None for anything but D1..D20: no game drills the bull or a single."""
    lab = str(label or "")
    if not (lab[:1] == "D" and lab[1:].isdigit() and 1 <= int(lab[1:]) <= 20):
        return None
    return {"mode": "checkout_routes", "label": "Practise %s" % lab,
            "config": {"routes": ",".join([lab] * 3), "rounds": 10}}


def weakest_double(history, this_game) -> dict | None:
    """`history`: one list of darts per earlier game, newest first. `this_game`: its darts."""
    mine = {lab for lab, _hit in double_darts(this_game)}
    if not mine:
        return None
    window: list[tuple[str, bool]] = []
    games = 0
    for g in [this_game] + list(history):
        if len(window) >= DOUBLE_WINDOW:
            break
        dd = double_darts(g)
        if dd:
            games += 1
            window += dd[:DOUBLE_WINDOW - len(window)]
    n_by: Counter = Counter(lab for lab, _hit in window)
    k_by: Counter = Counter(lab for lab, hit in window if hit)
    n_all, k_all = len(window), sum(k_by.values())
    tested = [lab for lab, n in n_by.items() if n >= MIN_DARTS]
    best = None
    for lab in tested:
        n, k = n_by[lab], k_by[lab]
        n_o, k_o = n_all - n, k_all - k
        if lab not in mine or n_o < MIN_OTHER or k_o == 0:
            continue
        if k / n > MAX_RATIO * k_o / n_o:
            continue
        if _tail(k, n, k_o, n_o) > ALPHA / len(tested):
            continue
        key = (n, -k / n)
        if best is None or key > best[0]:
            best = (key, lab, k, n, k_o, n_o)
    if best is None:
        return None
    _key, lab, k, n, k_o, n_o = best
    where = "this game" if games == 1 else "over %d games" % games
    return {"kind": "weak_double", "double": lab, "hits": k, "darts": n,
            "other_hits": k_o, "other_darts": n_o, "games": games,
            "drill": double_drill(lab),
            "text": "%s: %d of %d darts %s. Other doubles: %d of %d."
                    % (lab, k, n, where, k_o, n_o)}


# --- (b) ---------------------------------------------------------------------------------------

def _apart(a: int, b: int) -> int:
    k = abs(SECTOR_ORDER.index(a) - SECTOR_ORDER.index(b))
    return min(k, 20 - k)


def _route_darts(throws) -> list[tuple[tuple[int, int, int], int | None]]:
    """((left, darts in hand, the board's treble), the OTHER number played or None) for every
    counted dart thrown where the board's finish starts on a treble with a dart to follow.

    The other number is the sector the dart landed in, single or treble, when that is at least
    ROUTE_APART sectors from the board's: a dart next to the board's target was thrown at it."""
    out = []
    for t in live(throws):
        ctx = t.get("context") or {}
        ir = ctx.get("intent_rule") or {}
        left, dl = ctx.get("remaining_before"), ctx.get("darts_left")
        if (ir.get("source") != "route" or ir.get("ring") != "triple"
                or ir.get("sector") not in SECTOR_ORDER
                or not isinstance(left, int) or not isinstance(dl, int) or dl < 2):
            continue
        sec = t.get("sector")
        other = None
        if (t.get("ring") in ("single", "triple") and sec in SECTOR_ORDER
                and _apart(sec, ir["sector"]) >= ROUTE_APART):
            other = sec
        out.append(((left, dl, ir["sector"]), other))
    return out


def _finish(left: int, darts: int = 2):
    """The board's own finish of `left` in `darts`, or None."""
    return checkout_route(left, darts) if left >= 2 else None


def board_route_is_better(left: int, darts_left: int, board: int, played: int) -> bool:
    """One objective case only, judged by the board's own solver: three darts in hand on more
    than ROUTE_MIN_LEFT (the first dart is thrown at a treble, never a set-up single), and the
    usual miss, the single of the same number, leaves a two-dart finish on the board's start
    and none on the player's. The player's treble must leave a finish too (it is a route, not a
    stray dart), and the board's treble must not need more darts than the player's.

    Everything else is taste and nothing is said: another double left (80: T20 D10 or T16 D16),
    a single that happens to leave the bull (70: T20 D5 or T10 D20), a set-up on a low score."""
    if darts_left != 3 or left <= ROUTE_MIN_LEFT:
        return False
    b_treble, p_treble = _finish(left - 3 * board), _finish(left - 3 * played)
    if not b_treble or not p_treble or len(b_treble) > len(p_treble):
        return False
    return bool(_finish(left - board)) and not _finish(left - played)


def off_route(history, this_game) -> dict | None:
    mine = {(key, other) for key, other in _route_darts(this_game) if other is not None}
    if not mine:
        return None
    by: dict = defaultdict(list)
    for g in [this_game] + list(history):
        for key, other in _route_darts(g):
            by[key].append(other)
    best = None
    for key, others in by.items():
        played, times = Counter(o for o in others if o is not None).most_common(1)[0] \
            if any(o is not None for o in others) else (None, 0)
        if played is None or (key, played) not in mine:
            continue
        if times < ROUTE_MIN or times / len(others) < ROUTE_SHARE:
            continue
        left, dl, board = key
        if not board_route_is_better(left, dl, board, played):
            continue
        cand = (times, left, played, board, len(others))
        if best is None or cand > best:
            best = cand
    if best is None:
        return None
    times, left, played, board, of = best
    # No drill: no mode starts on a chosen score without posting to another game's board.
    return {"kind": "route", "left": left, "played": played, "board": "T%d" % board,
            "times": times, "of": of, "drill": None,
            "text": "%d: you went for the %ds, %d of %d times. A single %d leaves no finish, "
                    "the board's %d does." % (left, played, times, of, played, board)}


# --- (c) ---------------------------------------------------------------------------------------

def _clustered(games: list[list[float]]) -> tuple[float, float]:
    """(mean, standard error) of every value in `games`, the games being what varies: a player
    is a few mm off one night and not the next, so darts of one game are not independent."""
    n = sum(len(g) for g in games)
    mean = sum(sum(g) for g in games) / n
    k = len(games)
    var = k / (k - 1.0) * sum(sum(v - mean for v in g) ** 2 for g in games) / (n * n)
    return mean, math.sqrt(var)


def _bias_passes(mean: float, se: float) -> bool:
    """The gate on one axis: the offset is `BIAS_MIN_MM` or more, and for sure past the board's own
    error (the mean less `BIAS_SE` standard errors still reaches `BIAS_BOARD_MM`). One function, so
    a seeded run can measure another rule."""
    return abs(mean) >= BIAS_MIN_MM and abs(mean) - BIAS_SE * se >= BIAS_BOARD_MM


def treble_bias(history, this_game) -> dict | None:
    """Where the player's scoring darts sit against the treble they score at, when that is
    clearly off. The treble is read from the darts (`scoring_aim`), never assumed; with two home
    trebles each dart is measured against its own. Board frame: x right, y up."""
    from trainer.stats.target_miss import measured      # here: target_miss imports this module
    window: list[tuple[int, dict]] = []
    for gi, g in enumerate([this_game] + list(history)):
        if len(window) >= BIAS_WINDOW:
            break
        # A reading the player let stand, never a tap (target_miss.measured): "your darts sit
        # 6 mm low" must not be measured from where a finger landed on the screen.
        pl = [t for t in scoring_darts(live(g)) if measured(t)]
        window += [(gi, t) for t in pl[:BIAS_WINDOW - len(window)]]
    if not window or window[0][0] != 0:
        return None                               # no scoring dart in this game
    darts = [t for _gi, t in window]
    aim = read_aim(darts)
    if aim["status"] != "clear":
        return None
    game_of = {id(t): gi for gi, t in window}
    att = attribute(darts, aim)
    best = None
    for h in aim["homes"]:
        per_x: dict = defaultdict(list)
        per_y: dict = defaultdict(list)
        for t in att["by_home"].get(h["number"]) or []:
            dx, dy = float(t["x_mm"]) - h["x"], float(t["y_mm"]) - h["y"]
            if math.hypot(dx, dy) <= BIAS_REACH_MM:
                per_x[game_of[id(t)]].append(dx)
                per_y[game_of[id(t)]].append(dy)
        n = sum(len(v) for v in per_x.values())
        if n < BIAS_MIN_DARTS or len(per_x) < BIAS_MIN_GAMES or 0 not in per_x:
            continue
        mx, sx = _clustered(list(per_x.values()))
        my, sy = _clustered(list(per_y.values()))
        if math.hypot(mx, my) > BIAS_MAX_MM:
            continue
        # Each axis is tested on its own; the line names the bigger one that passes. Picking the
        # bigger mean FIRST let a noisy sideways mean hide a clear vertical bias (the treble is
        # about 4x narrower radially, 8 mm against 32 mm, so the two axes are not alike).
        passing = [(m, e, w) for m, e, w in ((mx, sx, ("left", "right")), (my, sy, ("low", "high")))
                   if _bias_passes(m, e)]
        if not passing:
            continue
        mean, se, words = max(passing, key=lambda a: abs(a[0]))
        if best is None or n > best[0]:
            best = (n, h, mean, words[mean > 0], len(per_x))
    if best is None:
        return None
    n, h, mean, word, games = best
    mm = int(round(abs(mean)))
    num = int(h["number"])
    drill = {"mode": "treble20", "config": {} if num == 20 else {"target": num},
             "label": "Practise treble %d" % num}
    return {"kind": "treble_bias", "treble": h["label"], "direction": word, "mm": mm,
            "darts": n, "games": games, "drill": drill,
            "text": "Treble %d: your darts sit %d mm %s, over %d darts."
                    % (h["number"], mm, word, n)}


def diagnose(history, this_game) -> dict | None:
    """The one line for this game, or None. `history`: the player's earlier FINISHED x01 games,
    one list of that player's darts each, newest first. The weak double comes before the route:
    it rests on more darts. The treble bias comes last: once it is real it holds under every
    result, and first it would hide the two rare lines for good."""
    return (weakest_double(history, this_game) or off_route(history, this_game)
            or treble_bias(history, this_game))
