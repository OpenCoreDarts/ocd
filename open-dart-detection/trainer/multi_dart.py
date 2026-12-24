"""Two darts in one detection: the rule, as pure functions (no I/O, no state but SizeTrack).

A dart that lands while the board is in its after-pull check is seen by that check (a dart-sized
change on a quiet board with no dart of the visit recorded) and by nothing else. The next
detection then holds two new darts and gives one position. The check now
remembers that change; `judge` flags the next detection when its change is clearly more than the
remembered one. The board never guesses the second dart: the caller shows a hint, stamps the
record `multi_dart_suspect` and logs it.

Everything is measured against the rig's own numbers: the remembered change IS that rig's
picture of the unrecorded dart, and "dart-sized" is a fraction of the rig's median dart once it
has seen some. Rates on three rigs' decision logs and why size alone raises no hint:

"""
from __future__ import annotations

import statistics
from collections import deque

from trainer import params


class SizeTrack:
    """The rig's own single-dart size: the median change (`inc`) of its recent recorded darts.
    Kept in memory for the life of the process; None until MIN_N darts were seen."""
    MIN_N = 20
    KEEP = 300

    def __init__(self):
        self._v: deque = deque(maxlen=self.KEEP)

    def add(self, inc) -> None:
        if inc is not None and inc > 0:
            self._v.append(float(inc))

    def median(self) -> float | None:
        return float(statistics.median(self._v)) if len(self._v) >= self.MIN_N else None


def drift_floor(median: float | None) -> float:
    """From what size a change seen by the after-pull check is remembered as a possible dart.
    Never under _REF_ADOPT_MAX: below that the check takes the change for the turn's light."""
    floor = float(params._REF_ADOPT_MAX)
    if median:
        floor = max(floor, float(median) * float(params._MULTI_DART_DRIFT_FRAC))
    return floor


def measures(inc, pending: dict | None, median: float | None) -> dict:
    """The numbers for every poll_throw row, so the rates can be read from the field."""
    drift = (pending or {}).get("drift")
    age = (pending or {}).get("age_s")
    return {"recheck_drift": drift,
            "recheck_ratio": (round(float(inc) / drift, 2) if drift and inc is not None else None),
            "recheck_age_s": (round(float(age), 2) if age is not None else None),
            "size_ratio": (round(float(inc) / median, 2) if median and inc is not None else None)}


def judge(inc, pending: dict | None, median: float | None, *,
          ratio: float | None = None, size_ratio: float | None = None,
          max_age_s: float | None = None) -> dict | None:
    """Does this detection very likely hold more than one new dart? None = no.

    recheck arm: the after-pull check remembered a dart-sized change (`pending`: drift, age_s) and
                 this detection's change is at least `ratio` times it. The same dart detected a
                 moment later reads about 1.0 and stays silent.
    size arm:    the change alone, against the rig's median dart. OFF unless size_ratio > 0: at 3x
                 it was wrong more often than right on all three rigs.
    """
    if inc is None:
        return None
    ratio = float(params._MULTI_DART_RATIO if ratio is None else ratio)
    size_ratio = float(params._MULTI_DART_SIZE_RATIO if size_ratio is None else size_ratio)
    max_age_s = float(params._MULTI_DART_MAX_AGE_S if max_age_s is None else max_age_s)
    m = measures(inc, pending, median)
    if pending and pending.get("drift"):
        age = pending.get("age_s")
        if (age is None or age <= max_age_s) and float(inc) >= ratio * float(pending["drift"]):
            return {"arm": "recheck", "inc": int(inc), "drift": int(pending["drift"]),
                    "ratio": m["recheck_ratio"], "age_s": m["recheck_age_s"],
                    "size_ratio": m["size_ratio"]}
    if size_ratio > 0 and median and float(inc) >= size_ratio * float(median):
        return {"arm": "size", "inc": int(inc), "drift": None, "ratio": None, "age_s": None,
                "size_ratio": m["size_ratio"]}
    return None
