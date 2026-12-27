"""The strip goes dark after some quiet minutes without a game.

One countdown. `arm()` starts it when the strip shows its resting colour, `cancel()` stops it when
play begins. When it runs out the board is asked first: only a clear "nobody plays" darkens the
strip. A board that plays, or that cannot say, keeps its light and is asked again after another
quiet while. Light is what the cameras see by, so it must never change under an open game.

The callback can already be running when a game starts. The number that every arm and cancel moves
on tells it so: it compares under the same lock and does nothing when it is late."""
import threading
from typing import Callable, Optional

from ocd_wled.controller import LedSink
from ocd_wled.zones import OFF


class IdleOff:
    def __init__(self, ctl: LedSink, minutes: float, playing: Callable[[], Optional[bool]],
                 timer_factory=threading.Timer):
        """playing() answers True (a game is open), False (nobody plays) or None (unknown)."""
        self._ctl, self._seconds = ctl, minutes * 60.0
        self._playing, self._timer_factory = playing, timer_factory
        self._timer: Optional[threading.Timer] = None
        self._run = 0
        self._lock = threading.Lock()

    def arm(self) -> None:
        """(Re)start the countdown. Zero minutes: the light stays on."""
        with self._lock:
            self._stop()
            if self._seconds <= 0:
                return
            run = self._run
            self._timer = self._timer_factory(self._seconds, lambda: self._due(run))
            self._timer.daemon = True
            self._timer.start()

    def cancel(self) -> None:
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        self._run += 1
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _due(self, run: int) -> None:
        nobody_plays = self._playing() is False
        with self._lock:
            if run != self._run:
                return
            if nobody_plays:
                self._timer = None
                self._ctl.set_steady(OFF)
                return
        self.arm()
