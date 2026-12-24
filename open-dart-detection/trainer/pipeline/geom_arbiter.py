"""Geometry arbitration.

On by default since 0.9.133 (trainer.params.GEOM_ARBITRATE); DT_GEOM_ARBITRATE=0 turns it off. When on, every game draws an arm from a seeded per-game draw: a HOLDBACK
share (DT_GEOM_ARB_HOLDBACK, default 0.15) of games is arm `a` and serves TipNet directly, so per-model
field stats stay clean; arm `b` serves geometry's point where it ANSWERED and TipNet everywhere else. The rule is
model.geometry_tip.estimate_arbiter (huber lines, else the tip-side refit; three lines with spread < 5 mm, or two lines crossing at
>= 20 deg with both tip ends within 15 mm).

Radial bias, automatic per calibration: geometry reads 1-4 mm INWARD on every calibration seen,
by an amount that differs per calibration. EVERY committed dart geometry answered is a sample — its raw point and
its final point (accepted = what was served, tapped = the tap). The bias is the radial shift that puts the most of
them in their TRUE bed (segment_bias): segment 0/1, no tap-distance noise, and no selection — accepts count, so it
is not learned from geometry's mistakes alone. (Learning from taps on geometry-served darts only over-corrects and
oscillates.) Replayed across boards, segment_bias matches the tap-median's gain (+5.39 vs +5.44 darts/100 on the test
half). How a calibration's bias starts, settles and is judged: docs/RADIAL_BIAS.md. No constant is ever set by hand.

Latency (parallel + deadline): `start()` is called BEFORE propose and runs the
huber estimator on its own un-niced thread; `finish()` is called after propose and waits for it until
DT_GEOM_ARB_DEADLINE_MS after the start. A miss serves TipNet (`timeout`), it never waits longer. The
score is right the first time — nothing is replaced after it was shown or announced.

Guard (a spread alarm): over the last N three-line estimates since the calibration last changed,
a share of spread >= 5 mm above the cap stands arbitration down (`guard`).

Arm d: arm c, and where geometry is silent the cameras' tip ends decide between the head and
themselves (`third_source`): the head is served only when a tip end lands in its field, else their median.
The tips cost nothing — every fitted line's end is already in the estimate — and a deadline miss has none.

`finish()` returns (served_mm, arb). The served point is what the board PROPOSES — it is stored as
model_contact_mm/proposed_mm, so a player's tap is still measured against what they saw
(model.data.label_gold_masks). TipNet's own point rides in arb["tipnet_mm"].
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import numpy as np
import threading
import statistics
import time
from collections import deque
from typing import Any, NamedTuple

from trainer.pipeline.geom_shadow import TIGHT_MM, shadow_row

_STATE = "geom_arb.json"
_BIAS = "geom_bias.json"
BIAS_KEEP = 2000                      # samples kept per calibration (newest)
BIAS_GRID = tuple(round(-6.0 + 0.1 * i, 1) for i in range(91))       # -6.0 … +3.0 mm
# How a calibration's bias starts, settles and is judged, and why each number: docs/RADIAL_BIAS.md §3-4.
BIAS_START_SHARE = 0.5                # share of the earlier calibrations' median a new one starts from
BIAS_AGREE_MM = 1.0                   # ...all of it when they are this close (and clean fits)
BIAS_PRIOR_CALS = 3                   # newest finished earlier calibrations that vote
BIAS_EFF_FULL = 60                    # informative darts at which a calibration's own estimate is all of it
BIAS_OWN_MIN_CAP = 20                 # own darts before its estimate counts at all
BIAS_CLEAN_FIT = 0.10                 # an agreeing calibration leaves at most this share of informative darts wrong
BIAS_LOPSIDED_MM = 1.25               # report only: opposite board halves this far apart (not a gate)
BIAS_HALF_MIN = 50                    # informative darts per half before the halves are compared
BIAS_SAVE_EVERY = 10                  # samples between saves of geom_bias.json and refreshes of the shape


class Fit(NamedTuple):
    bias: float                       # the shift that puts the most darts in their true ring
    informative: int                  # darts whose ring depends on the shift (the only evidence)
    left_wrong: int                   # informative darts still in the wrong ring at `bias`


def eff_full(bias_min_n: int) -> int:
    return max(1, min(BIAS_EFF_FULL, int(bias_min_n)))


def own_min(bias_min_n: int) -> int:
    """Below this many of its own darts a calibration's estimate is noise and counts for nothing."""
    return max(1, min(BIAS_OWN_MIN_CAP, int(bias_min_n) // 2))


BIAS_CLAMP = (-6.0, 3.0)              # mm; a broken calibration must not fling darts across the board
STATS_KEYS = ("enabled", "arm", "games", "proposals", "served_geom", "unanswered", "timeout", "guard",
              "no_geometry", "error", "ms_p50", "ms_max", "bias", "served_head", "head_agreed", "head_vetoed",
              "served_tip", "tip_backed", "tip_vetoed")

VISION_READINGS = ("off", "guided")     # = model.geometry_tip.VISION_VARIANTS (the trainer must boot without model)
VISION_REV = 2                          # = model.geometry_tip.VISION_REV (test_geom_arbiter keeps them equal)

# Patch seam (tests), else model.geometry_tip.estimate_arbiter resolved lazily at the first job: a slim board
# without the model package must still boot with the flag off.
estimate_arbiter = None


def _resolve_estimator():
    if estimate_arbiter is not None:
        return estimate_arbiter
    from model.geometry_tip import estimate_arbiter as _real
    return _real


_RADII = None


def _ring(r):
    """Ring index per radius, the bed_at boundaries (r <= edge): bull, 25, single_inner, triple, single_outer,
    double, miss."""
    global _RADII
    import numpy as np
    if _RADII is None:
        from calibration import board_model as bm
        _RADII = np.array([bm.INNER_BULL_MM, bm.OUTER_BULL_MM, bm.TRIPLE_INNER_MM, bm.TRIPLE_OUTER_MM,
                           bm.DOUBLE_INNER_MM, bm.DOUBLE_OUTER_MM])
    return np.searchsorted(_RADII, r, side="left")


def segment_bias(geom, true, grid=BIAS_GRID) -> float:
    return segment_fit(geom, true, grid).bias


def _served_r(r, b):
    """The radius the board SERVES for raw radius r under shift b (r' = r - b): the bull is never moved
    and an on-board point is never carried off the board — on tapped darts the shift was wrong all 22
    times at the bull and 78 of 88 at the outer double wire (0.9.136). The ONE copy of the rule: the fit
    scores what _radial_shift serves. Scalars or numpy arrays."""
    from calibration.board_model import DOUBLE_OUTER_MM, OUTER_BULL_MM
    rs = r - b
    keep = (r <= OUTER_BULL_MM) | ((r <= DOUBLE_OUTER_MM) & (rs > DOUBLE_OUTER_MM))
    return np.where(keep, r, rs)


def segment_fit(geom, true, grid=BIAS_GRID) -> Fit:
    """The radial shift that puts the most geometry points in their true ring, as served. A radial shift
    never changes the sector, so a dart counts as right when its served ring is its true ring and the
    sectors already agree (or the true ring has none: bull, 25, MISS). Ties: 0 if 0 is among the best,
    else the middle of the best. Darts mid-bed are right for every shift, so they never move it."""
    from calibration.board_model import sector_at
    G, T = np.asarray(geom, float).reshape(-1, 2), np.asarray(true, float).reshape(-1, 2)
    if not len(G):
        return Fit(0.0, 0, 0)
    rg, rt = np.hypot(G[:, 0], G[:, 1]), np.hypot(T[:, 0], T[:, 1])
    tr = _ring(rt)
    no_sector = (tr <= 1) | (tr == 6)
    sec_ok = no_sector | np.array([sector_at(*g) == sector_at(*t) for g, t in zip(G, T)])
    right = np.array([(_ring(_served_r(rg, b)) == tr) & sec_ok for b in grid])   # grid x darts
    counts = right.sum(axis=1)
    informative = right.any(axis=0) & ~right.all(axis=0)
    best = [b for b, c in zip(grid, counts) if c == counts.max()]
    b = 0.0 if 0.0 in best else float(best[len(best) // 2])
    return Fit(b, int(informative.sum()), int((informative & ~right[list(grid).index(b)]).sum()))


def _draw(seed: str, game: int) -> float:
    """Uniform in [0, 1) from (seed, game) — deterministic, unpredictable from the game index alone."""
    h = hashlib.sha256(("%s:%d" % (seed, game)).encode()).digest()
    return int.from_bytes(h[:8], "big") / 2.0 ** 64


def _radial_shift(pt: dict, bias_mm: float) -> dict:
    """r' = r - bias along the same direction (bias < 0 = geometry reads inward, so the point moves OUT),
    within _served_r's guards."""
    r = math.hypot(pt["x"], pt["y"])
    if r <= 0 or not bias_mm:
        return dict(pt)
    r2 = float(_served_r(r, bias_mm))
    if r2 == r:
        return dict(pt)
    return {"x": pt["x"] * r2 / r, "y": pt["y"] * r2 / r}


def witness_point(served_mm: dict, tipnet_mm: dict | None, tip_ends_mm: list, gate_mm: float) -> tuple:
    """The three-witness point for a TWO-line answer (Part 3): the served
    point averaged with the model's dot and with the mean of the cameras' tip ends, each only when within `gate_mm`
    of the served point. Returns ({x, y}, n_witnesses). Stamped beside the served point, never served: on 248
    replayed two-line answers it fixed 9 of 32 wrong darts and broke 2 of 216, chosen from forty rules, so the
    field decides."""
    T = np.array([float(served_mm["x"]), float(served_mm["y"])])
    pts = [T]
    if tipnet_mm and tipnet_mm.get("x") is not None:
        D = np.array([float(tipnet_mm["x"]), float(tipnet_mm["y"])])
        if np.linalg.norm(D - T) <= gate_mm:
            pts.append(D)
    ends = [np.asarray(t, float) for t in (tip_ends_mm or []) if t is not None]
    if ends:
        TE = np.mean(np.array(ends), axis=0)
        if np.linalg.norm(TE - T) <= gate_mm:
            pts.append(TE)
    m = np.mean(np.array(pts), axis=0)
    return {"x": float(m[0]), "y": float(m[1])}, len(pts)


def tip_set(est, phi: float, bias_mm: float) -> list:
    """The cameras' tip ends in board mm, each shifted by the calibration's radial bias like a geometry point:
    every fitted line's end (raw_tip_end_mm, gate or not), else the voting line's. Arm d's third source."""
    out = []
    for c in getattr(est, "cams", ()) or ():
        te = getattr(c, "raw_tip_end_mm", None)
        if te is None:
            te = getattr(c, "tip_end_mm", None)
        if te is None:
            continue
        te = np.asarray(te, float)
        if not np.isfinite(te).all():
            continue
        if phi:
            from model.infer import to_board_mm
            te = to_board_mm(te, phi)
        out.append(_radial_shift({"x": float(te[0]), "y": float(te[1])}, bias_mm))
    return out


def third_source(candidate_mm: dict, tips: list, agree_mm: float | None = None) -> tuple:
    """(served_mm, info) for a dart geometry did not answer. The candidate (the head's snapped point, or the dot) is
    served when at least one tip end lands in its field (`backed`); otherwise the coordinate-wise median of the tip
    ends, unless that is a MISS for an on-board candidate (a tip set cannot take a dart off the board) or, with
    `agree_mm`, the ends do not agree with each other (fewer than two within that distance of the median). Replayed on
    the holdout, mean of four seeds: 90.0 / 93.4 / 79.0 (game / accepted / corrected) against arm c's 87.2 / 91.9 /
    72.2, with the deadline drop 89.3 against 86.8 (arb_sim)."""
    from trainer.field_mass import MISS_FIELD, field_of
    info = {"tip_n": len(tips), "tips_mm": [{"x": round(t["x"], 2), "y": round(t["y"], 2)} for t in tips],
            "tip_backed": None}
    if not tips:
        return candidate_mm, info
    cf = field_of(float(candidate_mm["x"]), float(candidate_mm["y"]))
    fields = [field_of(t["x"], t["y"]) for t in tips]
    info["tip_fields"] = fields
    if cf in fields:
        info["tip_backed"] = True
        return candidate_mm, info
    info["tip_backed"] = False
    med = {"x": float(np.median([t["x"] for t in tips])), "y": float(np.median([t["y"] for t in tips]))}
    mf = field_of(med["x"], med["y"])
    info["tip_median_mm"] = med
    info["tip_field"] = mf
    if agree_mm is not None and len(tips) >= 2:
        # Tip ends that do not agree with each other say nothing: their coordinate-wise median can
        # land anywhere (one board: three ends 170 mm apart, median on the far side of the
        # board, the head's right field thrown away). On the checked rig's stamped darts a
        # scattered set was right 0 of 7 times against the dot's 5; an agreeing one 17 of 23
        # against 8. So the median is served only when two ends lie within `agree_mm` of it.
        near = sum(1 for t in tips if math.hypot(t["x"] - med["x"], t["y"] - med["y"]) <= float(agree_mm))
        info["tip_agree_n"] = near
        if near < 2:
            info["tip_vetoed"] = "scattered"
            return candidate_mm, info
    if mf == MISS_FIELD and cf != MISS_FIELD:
        info["tip_vetoed"] = "miss"
        return candidate_mm, info
    info["tip_served"] = True
    return med, info


class _Job:
    __slots__ = ("arm", "reason", "t0", "done", "est", "err", "ms", "phi", "thread", "cal_key", "late_arb", "lock",
                 "vision")

    def __init__(self, arm, reason=None, cal_key=None):
        self.arm, self.reason, self.cal_key = arm, reason, cal_key
        self.t0 = time.perf_counter()
        self.done = threading.Event()
        self.est = self.err = self.ms = self.phi = self.thread = None
        self.vision = "off"                  # the game's image reading (DT_GEOM_VISION_SHARE)
        self.late_arb = None                 # holdback: the stamp to fill when the estimate lands
        self.lock = threading.Lock()


class GeomArbiter:
    def __init__(self, out_dir: str, enabled: bool, geometry_fn, elog, holdback: float = 0.0,
                 deadline_ms: float = 150.0, guard_n: int = 40, guard_share: float = 0.30,
                 estimate_fn=None, seed: str | None = None, bias_min_n: int = 200,
                 head_share: float = 0.0, head_miss_min_mass: float = 0.5, witness_gate_mm: float = 6.0,
                 tip_share: float = 0.0, tip_agree_mm: float | None = None,
                 blob: str = "largest", vision_share: float = 0.0, tolerant: bool = False):
        self.enabled = bool(enabled)
        self.path = os.path.join(out_dir, _STATE)
        self.bias_path = os.path.join(out_dir, _BIAS)
        self.holdback = min(1.0, max(0.0, float(holdback)))
        # Arm c: arm b, and where geometry did not serve, the segment the model's heatmap
        # names (Proposal.raw["head"], trainer/field_mass.py) with the dot snapped into it. Simulated on
        # the holdout at 87.2 / 91.9 / 72.2 (game / accepted / corrected) against arm b's 86.6 / 91.8 /
        # 69.7.
        self.head_share = min(1.0 - self.holdback, max(0.0, float(head_share)))
        # Arm d: arm c, and the cameras' tip ends as the third source where geometry is silent —
        # the head only when a tip end backs its field, else the median tip end (third_source).
        # 0 = off.
        self.tip_share = min(1.0 - self.holdback - self.head_share, max(0.0, float(tip_share)))
        # A MISS from the head needs this much mass before it moves a dot that is ON the board out past the
        # ring (252 darts: the one head-served dart was a MISS at 0.46 on a dot at r = 88 mm,
        # served 83 mm away; the tap was single 14). Below it the dot is served, the reading stays stamped.
        self.head_miss_min_mass = float(head_miss_min_mass)
        self.tip_agree_mm = None if tip_agree_mm is None else float(tip_agree_mm)   # DT_GEOM_ARB_TIP_AGREE_MM
        self.witness_gate_mm = float(witness_gate_mm)       # witness_point's gate; shadow stamp on two-line answers
        self.bias_min_n = max(1, int(bias_min_n))
        self._bias = {"cals": {}}
        self._bias_cache = {}                # (kind, calibration) -> (contents signature, result)
        self._geometry_fn = geometry_fn
        self._elog = elog
        self._estimate_fn = estimate_fn
        self.blob = blob                    # DT_GEOM_BLOB: which diff patches the estimator fits (0.9.158)
        # The image reading, drawn per game and independently of the arm:
        # "guided" in this share of games, "off" (the
        # reading served since 0.9.134) in the rest. Its own draw, so the arm shares stay as they are.
        self.vision_share = min(1.0, max(0.0, float(vision_share)))
        self.tolerant = bool(tolerant)       # DT_GEOM_TOLERANT: the guided reading's second pass
        self.vision = "off"
        self.deadline_s = max(0.0, float(deadline_ms)) / 1000.0
        self.guard_share = float(guard_share)
        self._guard = deque(maxlen=max(1, int(guard_n)))
        self._guard_key = None
        self._lock = threading.Lock()
        self._ms = deque(maxlen=500)
        self.arm = None                      # None until the first game_new: no arm, no arbitration
        self.stats: dict[str, Any] = {k: 0 for k in STATS_KEYS}
        self.stats.update(enabled=self.enabled, arm=None, ms_p50=None, ms_max=None, vision=None,
                          # per reading, so a slower guided reading shows on /status and not only on central
                          vision_ms_p50={v: None for v in VISION_READINGS},
                          vision_timeouts={v: 0 for v in VISION_READINGS})
        self._ms_by = {v: deque(maxlen=500) for v in VISION_READINGS}
        self._state = {}
        if not self.enabled:
            return
        self._state = self._load()
        if seed and not self._state.get("seed"):
            self._state["seed"] = seed
        self._state.setdefault("seed", os.path.basename(os.path.abspath(out_dir)) or "rig")
        self._state.setdefault("games", 0)
        self.stats["games"] = self._state["games"]
        try:
            with open(self.bias_path) as fh:
                b = json.load(fh)
            self._bias = {"cals": dict(b.get("cals") or {})}          # an old file's "rig" list is dropped
        except FileNotFoundError:
            pass                             # first run: no bias learnt yet
        except (OSError, ValueError, TypeError, AttributeError) as e:
            print("[geom_arbiter] bias %s unreadable (%s) — starting with no learnt bias"
                  % (self.bias_path, e), flush=True)

    # -- arms ---------------------------------------------------------------------------------
    def _load(self) -> dict:
        """The persisted arm/seed state, or {} for a fresh one. Same protocol as
        sampling_ab.SamplingAB._load: missing is normal, corrupt says so."""
        try:
            with open(self.path) as fh:
                return json.load(fh)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            print("[geom_arbiter] state %s unreadable (%s) — starting fresh" % (self.path, e),
                  flush=True)
            return {}

    def _save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as fh:
                json.dump(self._state, fh)
            os.replace(tmp, self.path)
        except (OSError, TypeError, ValueError) as e:
            self._warn_save(self.path, e)    # a lost save must never take the board down

    def on_game_start(self) -> dict | None:
        if not self.enabled:
            return None
        game = self._state["games"]
        u = _draw(self._state["seed"], game)
        self.arm = ("a" if u < self.holdback else "c" if u < self.holdback + self.head_share
                    else "d" if u < self.holdback + self.head_share + self.tip_share else "b")
        self.vision = "guided" if _draw(self._state["seed"] + ":vision", game) < self.vision_share else "off"
        self._state["games"] += 1
        self._save()
        self.stats.update(arm=self.arm, games=self._state["games"], vision=self.vision)
        return {"arm": self.arm, "game": game, "holdback": self.holdback, "head_share": self.head_share,
                "tip_share": self.tip_share, "seed": self._state["seed"],
                "vision": self.vision, "vision_share": self.vision_share,
                "deadline_ms": round(self.deadline_s * 1000.0, 1)}

    def status(self) -> dict:
        """The counters plus the two rates the field cannot read off a replay: how often geometry
        answered in time, and how often the clock ran out."""
        s = dict(self.stats)
        s["vision_ms_p50"], s["vision_timeouts"] = dict(s["vision_ms_p50"]), dict(s["vision_timeouts"])
        n = s.get("proposals") or 0
        s["answer_rate"] = round(s["served_geom"] / n, 3) if n else None
        s["timeout_rate"] = round(s["timeout"] / n, 3) if n else None
        return s

    # -- radial bias, per calibration ---------------------------------------------------------
    @staticmethod
    def _sig(samples):
        return (len(samples), tuple(samples[0]), tuple(samples[-1])) if samples else (0,)

    def _cached(self, key, samples, fn, slack=0):
        """fn(samples), recomputed when the list's CONTENTS change (length, first, last sample: a list
        trimmed at BIAS_KEEP keeps its length) — or, with `slack`, only once it grew or rolled by that
        many samples since."""
        hit = self._bias_cache.get(key)
        sig = self._sig(samples)
        if hit is not None and (hit[0] == sig or (slack and abs(sig[0] - hit[0][0]) < slack
                                                  and hit[0][1:2] == sig[1:2])):
            return hit[1]
        out = fn(samples)
        self._bias_cache[key] = (sig, out)
        return out

    def _own(self, cal_key):
        return (self._bias["cals"].get(str(cal_key)) or []) if cal_key is not None else []

    def _fit(self, cal_key) -> Fit:
        return self._cached(("fit", str(cal_key)), self._own(cal_key),
                            lambda s: segment_fit([x[:2] for x in s], [x[2:] for x in s]))

    def bias_shape(self, cal_key) -> dict:
        """A REPORT, never a decision: the best shift per board half (by the dart's true point), the
        informative darts behind each, and the largest gap between opposite halves; `lopsided` is None
        until a pair of halves has BIAS_HALF_MIN informative darts each. At a few hundred darts a gap of
        1-1.5 mm is within chance (docs/RADIAL_BIAS.md §4) — read it with halves_n. Refreshed every
        BIAS_SAVE_EVERY samples (four fits)."""
        def shape(own):
            halves = {"top": lambda s: s[3] > 0, "bottom": lambda s: s[3] < 0,
                      "left": lambda s: s[2] < 0, "right": lambda s: s[2] > 0}
            fits = {name: segment_fit([s[:2] for s in own if sel(s)], [s[2:] for s in own if sel(s)])
                    for name, sel in halves.items()}
            gaps = [abs(fits[p].bias - fits[q].bias) for p, q in (("top", "bottom"), ("left", "right"))
                    if min(fits[p].informative, fits[q].informative) >= BIAS_HALF_MIN]
            spread = round(max(gaps), 2) if gaps else None
            return {"cal": cal_key, "halves_mm": {k: round(f.bias, 2) for k, f in fits.items()},
                    "halves_n": {k: f.informative for k, f in fits.items()}, "spread_mm": spread,
                    "lopsided": None if spread is None else spread >= BIAS_LOPSIDED_MM}
        return self._cached(("shape", str(cal_key)), self._own(cal_key), shape, slack=BIAS_SAVE_EVERY)

    def _prior(self, cal_key):
        """(median, share) that a new calibration starts from: the newest finished earlier calibrations —
        never the current one, never "None" (the unknown bucket earlier files may hold). The
        whole median when 2+ agree and are clean fits; else BIAS_START_SHARE of it. The shape (bias_shape) is
        not consulted: on real play no half-board gap was distinguishable from chance."""
        done = [k for k, v in self._bias["cals"].items()
                if k not in (str(cal_key), "None") and len(v) >= self.bias_min_n][-BIAS_PRIOR_CALS:]
        if not done:
            return 0.0, 0.0
        fits = [self._fit(k) for k in done]
        ests = [f.bias for f in fits]
        clean = all(f.informative and f.left_wrong <= BIAS_CLEAN_FIT * f.informative for f in fits)
        agree = len(ests) >= 2 and max(ests) - min(ests) <= BIAS_AGREE_MM and clean
        return statistics.median(ests), (1.0 if agree else BIAS_START_SHARE)

    def bias_status(self, cal_key) -> dict:
        if cal_key is None:                   # the "unknown" calibration: no shift, nothing learned
            return {"cal": None, "bias_mm": 0.0, "source": "unknown", "n": 0, "n_eff": 0}
        n = len(self._own(cal_key))
        own = self._fit(cal_key)
        full = eff_full(self.bias_min_n)
        if n >= self.bias_min_n and own.informative >= full:
            b, src = own.bias, "calibration"
        else:
            prior, share = self._prior(cal_key)
            start = share * prior
            counts = n >= own_min(self.bias_min_n)
            w = min(1.0, own.informative / float(full)) if counts else 0.0
            b = start + w * (own.bias - start)
            src = "settling" if (start or counts) else "none"
        b = min(BIAS_CLAMP[1], max(BIAS_CLAMP[0], float(b)))
        return {"cal": cal_key, "bias_mm": round(b, 2), "source": src, "n": n, "n_eff": own.informative}

    def learn_bias(self, arb, confirmed, default_cal=None) -> bool:
        """One sample per COMMITTED dart geometry answered (served, or would have in a holdback game): its raw
        point and its final point, accepted or tapped. Filed under the calibration the dart was THROWN under
        (`arb["cal"]`, stamped by finish/holdback; `default_cal` only for records without it); an unknown
        calibration learns nothing."""
        if not self.enabled or not arb or not confirmed:
            return False
        cal_key = arb["cal"] if "cal" in arb else default_cal
        if arb.get("estimator") == "step3":
            answered = True
            g = arb.get("step3_raw_mm")
        else:
            answered = (arb.get("reason") == "answered"
                        or (arb.get("reason") == "holdback" and arb.get("would_answer")))
            g = arb.get("geom_mm")
        if cal_key is None or not answered or not g:
            return False
        smp = [round(float(g["x"]), 2), round(float(g["y"]), 2),
               round(float(confirmed["x"]), 2), round(float(confirmed["y"]), 2)]
        with self._lock:
            lst = self._bias["cals"].setdefault(str(cal_key), [])
            lst.append(smp)
            del lst[:-BIAS_KEEP]
            n_own = len(lst)
        # an SD card is not a log device: every BIAS_SAVE_EVERY samples, and each one near the threshold
        if n_own % BIAS_SAVE_EVERY == 0 or self.bias_min_n - BIAS_SAVE_EVERY <= n_own <= self.bias_min_n:
            with self._lock:
                self._save_bias()
        self.stats["bias"] = dict(self.bias_status(cal_key), shape=self.bias_shape(cal_key))
        return True

    def _save_bias(self):
        try:
            tmp = self.bias_path + ".tmp"
            with open(tmp, "w") as fh:
                json.dump(self._bias, fh)
            os.replace(tmp, self.bias_path)
        except (OSError, TypeError, ValueError) as e:
            self._warn_save(self.bias_path, e)   # a lost save costs samples, never the board

    def _warn_save(self, path, err):
        """Say once per process that the arm/bias state is not persisting: a read-only or full
        SD otherwise loses every sample silently while the board looks fine."""
        if not getattr(self, "_save_warned", False):
            self._save_warned = True
            print("[geom_arbiter] could not save %s (%s) — state lives in memory only until "
                  "the next restart; further failures are not repeated" % (path, err), flush=True)

    # -- guard --------------------------------------------------------------------------------
    def _note_estimate(self, est, cal_key):
        if est is None or getattr(est, "n_lines", 0) != 3 or est.spread_mm is None:
            return
        with self._lock:
            if cal_key != self._guard_key:
                return                       # a late result from before a recalibration
            self._guard.append(float(est.spread_mm) >= TIGHT_MM)

    def _guard_tripped(self, cal_key) -> bool:
        with self._lock:
            if cal_key != self._guard_key:
                self._guard.clear()
                self._guard_key = cal_key
            n = len(self._guard)
            return n == self._guard.maxlen and sum(self._guard) / n > self.guard_share

    # -- decide path --------------------------------------------------------------------------
    def start(self, frames, prev_frames, cal_key=None):
        """Call BEFORE propose. None when the arbiter is off (the caller does nothing at all)."""
        if not self.enabled:
            return None
        if self.arm is None:
            return _Job("a", "off", cal_key)          # no game drawn yet: today's board, nothing computed
        arm = self.arm

        def job_for(reason):
            # every dart of a game carries the game's reading, also one that never reached the estimator,
            # or the A/B would count a guided game's guard / no-geometry darts as "off"
            j = _Job(arm, reason, cal_key)
            j.vision = self.vision
            return j

        if arm == "b" and self._guard_tripped(cal_key):
            return job_for("guard")
        try:
            geom = self._geometry_fn()
        except Exception:
            geom = None
        if geom is None or prev_frames is None:
            return job_for("no_geometry")
        Hc, Ud, phi = geom
        try:
            est_fn = self._estimate_fn or _resolve_estimator()
        except ImportError:                  # on by default now: a slim install scores with TipNet
            return job_for("no_geometry")
        job = job_for(None)
        job.phi = phi
        # only a non-default reading is named, so an estimator that predates the switch still runs; the
        # guided reading gets the deadline, so its second pass starts only where it can finish in time
        est_kw = ({"vision": job.vision, "deadline": job.t0 + self.deadline_s,
                   "tolerant_pass": self.tolerant}
                  if job.vision != "off" else {})

        def run():
            try:
                job.est = est_fn(frames, prev_frames, Hc, Ud, cams=(0, 1, 2), blob=self.blob, **est_kw)
            except Exception as e:  # noqa: BLE001 — reported by finish(), never raised into the decide
                job.err = "%s: %s" % (type(e).__name__, e)
            job.ms = (time.perf_counter() - job.t0) * 1000.0
            self._note_estimate(job.est, cal_key)
            with job.lock:
                job.done.set()
                late = job.late_arb
            if late is not None:
                (self._fill_late if late.get("reason") == "timeout" else self._fill_holdback)(job, late)

        job.thread = threading.Thread(target=run, daemon=True, name="geom-arb")
        job.thread.start()
        return job

    def _fill_holdback(self, job, arb):
        if job.err is not None or job.est is None:
            return
        row = shadow_row(job.est, arb.get("tipnet_mm"), job.phi or 0.0, None, job.ms, blob=self.blob)
        answered = getattr(job.est, "answered", None)
        arb.update(geom_mm=row["geom_mm"], spread_mm=row["spread_mm"], n_lines=row["n_lines"], ms=row["ms"],
                   cal=job.cal_key,
                   would_answer=bool(row["answered"] if answered is None else answered) and row["geom_mm"] is not None)

    def _fill_late(self, job, arb):
        """A TIMED-OUT estimate, stamped when it lands: how long it really took and what it would have
        said. Observation only — what was served is untouched. It answers whether a longer deadline
        would place the darts geometry missed (the no-position M's) before one is built."""
        answered, geom_mm, n_lines = False, None, None
        if job.err is None and job.est is not None:
            row = shadow_row(job.est, arb.get("tipnet_mm"), job.phi or 0.0, None, job.ms, blob=self.blob)
            a = getattr(job.est, "answered", None)
            answered = bool(row["answered"] if a is None else a) and row["geom_mm"] is not None
            geom_mm, n_lines = (row["geom_mm"] if answered else None), row["n_lines"]
        arb.update(late_ms=round(float(job.ms), 1), late_answered=answered, late_geom_mm=geom_mm,
                   late_n_lines=n_lines,
                   # the late answer came from the shift-tolerant second pass (0.11.16)
                   late_tolerant=bool(getattr(job.est, "tolerant", False)))
        self._elog("geom_late", late_ms=arb["late_ms"], late_answered=answered, late_geom_mm=geom_mm,
                   late_n_lines=n_lines, deadline_ms=round(self.deadline_s * 1000.0, 1), vision=job.vision)

    def _settle(self, job, arb, tipnet_mm, head):
        """What is served when geometry did not: the dot, or in arm c the dot snapped into the field the
        head names, or in arm d that candidate when a camera's tip end backs it, else the tip ends' median
        (third_source). `label_source` says which; the head's reading is stamped whenever there is one.

        The tip stamp is a shadow on every arm: arms a/b/c compute the same tips_mm/tip_backed
        against the arm-c candidate and stamp what arm d would have done as tip_would_serve/tip_would_veto,
        serving nothing new. Only arm d games used to carry tips, so a tips-vs-head reading
        had a quarter of the games to draw on. /status counts stay arm d's."""
        cand_c = self._head_candidate(job, arb, tipnet_mm, head)
        if job.arm in ("c", "d") and cand_c is not tipnet_mm:
            arb["label_source"] = "head"
            self.stats["served_head"] += 1
            served = dict(cand_c)
        else:
            arb["label_source"] = "dot"
            served = tipnet_mm
        if cand_c is None:
            return served
        est = job.est if job.done.is_set() and job.err is None else None   # a late or failed estimate has no tips
        tips = tip_set(est, job.phi or 0.0, self.bias_status(job.cal_key)["bias_mm"]) if est is not None else []
        tip_served, info = third_source(cand_c, tips, self.tip_agree_mm)
        if job.arm != "d":
            arb.update({{"tip_served": "tip_would_serve", "tip_vetoed": "tip_would_veto"}.get(k, k): v
                        for k, v in info.items()})
            return served
        arb.update(info)
        if info.get("tip_backed"):
            self.stats["tip_backed"] += 1
        if info.get("tip_vetoed"):
            self.stats["tip_vetoed"] += 1
        if info.get("tip_served"):
            if arb["label_source"] == "head":
                self.stats["served_head"] -= 1          # the head was named but not served
            arb["label_source"] = "tip"
            self.stats["served_tip"] += 1
            return tip_served
        return served

    def _head_candidate(self, job, arb, tipnet_mm, head):
        """Arm c's candidate for a silent dart, computed on EVERY arm (the head is stamped whenever there is
        one): the head's snapped point where the head names a field the dot is not in and is not a doubtful
        MISS, else the dot itself (the same object, so callers can tell). Serves nothing; the counters
        head_agreed/head_vetoed stay arm c/d's."""
        if head:
            arb.update(head_field=head.get("field"), head_name=head.get("name"), head_mass=head.get("mass"))
        if not head or not head.get("snapped_mm") or not tipnet_mm:
            return tipnet_mm
        counted = job.arm in ("c", "d")
        from trainer.field_mass import MISS_FIELD, field_of
        if field_of(float(tipnet_mm["x"]), float(tipnet_mm["y"])) == head["field"]:
            if counted:
                self.stats["head_agreed"] += 1
            return tipnet_mm
        if head["field"] == MISS_FIELD and float(head.get("mass") or 0.0) < self.head_miss_min_mass:
            arb["head_vetoed"] = "miss_low_mass"      # a doubtful MISS does not take a dart off the board
            if counted:
                self.stats["head_vetoed"] += 1
            return tipnet_mm
        return dict(head["snapped_mm"])

    def refiner_context(self, job) -> tuple:
        """(estimate, tip ends in board mm) for the wire refiner: the estimate when it landed in time
        and without error, else (None, []). The tips are shifted by the calibration's radial bias, the
        same set third_source reads."""
        if job is None or job.thread is None or not job.done.is_set() or job.err is not None or job.est is None:
            return None, []
        return job.est, tip_set(job.est, job.phi or 0.0, self.bias_status(job.cal_key)["bias_mm"])

    def finish(self, job, tipnet_mm, head=None):
        """Call AFTER propose. (served_mm, arb). served_mm is tipnet_mm unless geometry answered in time,
        or, in arm c, the head's field where geometry did not (`head` = Proposal.raw["head"])."""
        if job is None:
            return tipnet_mm, None
        self.stats["proposals"] += 1
        arb = {"arm": job.arm, "estimator": "tipnet", "reason": job.reason, "tipnet_mm": tipnet_mm,
               "geom_mm": None, "spread_mm": None, "n_lines": None, "ms": None,
               # Which diff patches the geometry fitted (DT_GEOM_BLOB). 0.9.158 changed it mid-window without a
               # stamp, so that window splits by install time; from here the row says.
               "blob": self.blob,
               # which image reading the game drew; `guided` says the third line came from the search
               "vision": job.vision,
               # which revision of that reading (model.geometry_tip.VISION_REV; 2 = with the
               # shift-tolerant pass, 0.11.16): the A/B reads guided games apart by it. Only a guided
               # game runs the pass, so an "off" game is revision 1 whatever DT_GEOM_TOLERANT says
               # (0.11.16-0.11.17 stamped 2 on off games of a rig with the pass on: read off as one)
               "vision_rev": VISION_REV if self.tolerant and job.vision == "guided" else 1}
        if job.arm == "a" and job.thread is not None:
            # HOLDBACK: TipNet serves NOW, nothing waits. The estimate fills the stamp when it lands (long before
            # the visit commits), and only these stamps teach the radial bias.
            arb["reason"] = "holdback"
            served = self._settle(job, arb, tipnet_mm, head)
            with job.lock:
                job.late_arb = arb
                ready = job.done.is_set()
            if ready:
                self._fill_holdback(job, arb)
            return served, arb
        if job.thread is None:
            if job.reason in ("guard", "no_geometry"):
                self.stats[job.reason] += 1
            return self._settle(job, arb, tipnet_mm, head), arb
        left = self.deadline_s - (time.perf_counter() - job.t0)
        if not job.done.wait(max(0.0, left)):
            arb["reason"] = "timeout"
            self.stats["timeout"] += 1
            if job.vision in self.stats["vision_timeouts"]:
                self.stats["vision_timeouts"][job.vision] += 1
            served = self._settle(job, arb, tipnet_mm, head)
            self._elog("geom_arb", **arb)
            with job.lock:                    # stamp the estimate when it lands (_fill_late)
                job.late_arb = arb
                ready = job.done.is_set()
            if ready:
                self._fill_late(job, arb)
            return served, arb
        if job.err is not None:
            arb["reason"] = "error"
            self.stats["error"] += 1
            self._elog("error", where="geom_arb", err=job.err)
            return self._settle(job, arb, tipnet_mm, head), arb
        self._ms.append(job.ms)
        self.stats["ms_p50"] = round(sorted(self._ms)[len(self._ms) // 2], 1)
        by = self._ms_by.get(job.vision)
        if by is not None:
            by.append(job.ms)
            self.stats["vision_ms_p50"][job.vision] = round(sorted(by)[len(by) // 2], 1)
        self.stats["ms_max"] = round(max(self._ms), 1)
        row = shadow_row(job.est, tipnet_mm, job.phi or 0.0, None, job.ms, blob=self.blob)
        answered = getattr(job.est, "answered", None)
        row["answered"] = row["answered"] if answered is None else bool(answered)   # the estimator's own rule
        row["rule"] = getattr(job.est, "rule", None)
        bs = self.bias_status(job.cal_key)
        arb.update(geom_mm=row["geom_mm"], spread_mm=row["spread_mm"], n_lines=row["n_lines"],
                   ms=row["ms"], bias_mm=bs["bias_mm"], bias_source=bs["source"], cal=job.cal_key)
        if getattr(job.est, "guided", False):
            arb["guided"] = True              # the third line came from the guided search
        if getattr(job.est, "tolerant", False):
            arb["tolerant"] = True            # answered by the shift-tolerant second pass
        if getattr(job.est, "tolerant_skipped", False):
            arb["tolerant_skipped"] = True    # the second pass could not have finished by the deadline
        if row["answered"] and row["geom_mm"] is not None:
            arb.update(estimator="geom", reason="answered", rule=row["rule"], label_source="geom")
            if head:
                arb.update(head_field=head.get("field"), head_name=head.get("name"), head_mass=head.get("mass"))
            self.stats["served_geom"] += 1
            served = _radial_shift(row["geom_mm"], bs["bias_mm"])
            if row["rule"] == "two":
                ends = []
                for c in getattr(job.est, "cams", ()):
                    te = getattr(c, "tip_end_mm", None)
                    if te is None:
                        continue
                    if job.phi:
                        from model.infer import to_board_mm
                        te = to_board_mm(np.asarray(te, float), job.phi)
                    ends.append(te)
                w, n = witness_point(served, tipnet_mm, ends, self.witness_gate_mm)
                arb.update(witness_mm=w, witness_n=n, witness_gate_mm=self.witness_gate_mm)
        else:
            arb["reason"] = "unanswered"
            self.stats["unanswered"] += 1
            served = self._settle(job, arb, tipnet_mm, head)
        self._elog("geom_arb", **{**row, "estimator": arb["estimator"], "reason": arb["reason"],
                                  "arm": job.arm, "label_source": arb["label_source"]})
        return served, arb
