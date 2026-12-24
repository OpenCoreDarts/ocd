"""Camera standby: when the cameras may sleep.

Pure — a clock and the facts the pipeline hands in, no cameras — so the rule is tested on its own.
The pipeline asks `tick()` from the decision loop and acts on its answer (CameraMonitor.sleep);
every wake trigger calls `touch()`.

Idle = no game in progress, no held visit, no calibration, no seated online match, and no lease.
A lease is something a browser holds open (the cameras pane, the calibration live view): each
request renews it for `lease_s`, so a closed tab can never keep the cameras awake. The timer is
`minutes` of continuous idle; 0 turns the timer off (the default until evening play confirms it — the
button still works)."""
from __future__ import annotations

import time
from typing import Callable

# what keeps the cameras awake, in the order the pipeline reports it
BUSY_REASONS = ("game", "held", "calibrating", "online")


class CameraStandby:
    def __init__(self, minutes: float = 0.0, lease_s: float = 30.0,
                 clock: Callable[[], float] = time.time):
        self.minutes = float(minutes or 0.0)
        self.lease_s = float(lease_s)
        self.clock = clock
        self.idle_since: float = clock()
        self.leases: dict[str, float] = {}

    @property
    def enabled(self) -> bool:
        return self.minutes > 0

    def touch(self, trigger: str = "") -> None:
        """Something wants the cameras: the idle clock starts over."""
        self.idle_since = self.clock()

    def lease(self, name: str) -> None:
        """A view that needs live frames renewed its hold (keeps them awake, never wakes them)."""
        self.leases[name] = self.clock()

    def drop_leases(self) -> None:
        """A sleep the player asked for ends every passive hold (sleep on demand)."""
        self.leases.clear()

    def live_leases(self) -> list[str]:
        now = self.clock()
        return sorted(n for n, t in self.leases.items() if now - t < self.lease_s)

    def idle_s(self) -> float:
        return max(0.0, self.clock() - self.idle_since)

    def sleep_in_s(self) -> float | None:
        """Seconds until the timer would put the cameras to sleep, None when the timer is off."""
        if not self.enabled:
            return None
        return max(0.0, self.minutes * 60.0 - self.idle_s())

    def tick(self, busy: str | None) -> bool:
        """One look from the decision loop. `busy` is the first BUSY_REASONS entry that holds, or
        None. True = the cameras should sleep now (the caller sleeps them and logs it)."""
        if busy is not None or self.live_leases():
            self.idle_since = self.clock()
            return False
        return self.enabled and self.idle_s() >= self.minutes * 60.0

    def refuse_sleep(self, busy: str | None) -> str | None:
        """Why a sleep the player asked for is refused, or None. A passive lease never refuses it."""
        return busy
