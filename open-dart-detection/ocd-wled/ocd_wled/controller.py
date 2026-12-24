"""Owns the WLED endpoint. Posts are fire-and-forget (1 s timeout, log + continue —
a dead light must never stall event consumption).

Two verbs:
- set_steady(state): the persistent color for the CURRENT phase (ready/waiting/idle).
  Applied immediately — unless a flash is mid-revert, in which case the pending
  revert lands on the NEW steady (a verdict flash for dart 3 must not be clobbered
  by visit_full arriving milliseconds later).
- flash(state, revert_s): a transient moment; ONE revert timer, restarted on every
  flash (dart 2's flash must never be overwritten by dart 1's delayed revert). A
  superseded timer whose callback is already running is recognised by its generation
  and does nothing — Timer.cancel() cannot stop a callback that has started.

cancel_all() on SSE disconnect keeps a stale celebration from fighting darts-wled
after an ocd-dartswitch mode flip; the steady is NOT re-applied on cancel."""
import http.client
import json
import threading
import urllib.request
from typing import Any, Callable, Optional, Protocol

State = dict[str, Any]          # a WLED /json/state payload


class LedSink(Protocol):
    """What the state machine needs from a light driver: a test double is enough."""

    def set_steady(self, state: State, *, preempt: bool = False) -> None: ...

    def flash(self, state: State, revert_s: float, *, hold: bool = False) -> None: ...


class LedController:
    def __init__(self, wled_url: str, post_fn: Optional[Callable[[State], None]] = None,
                 timer_factory=threading.Timer):
        self.wled_url = wled_url.rstrip("/")
        self._post = post_fn or self._http_post
        self._timer_factory = timer_factory
        self._timer = None
        self._hold_flash = False            # True for celebrations (rainbow); verdict flashes may be preempted on takeout
        self._gen = 0                       # bumps on every flash/cancel; a revert must match it
        self._steady: Optional[State] = None
        self._lock = threading.Lock()

    def _http_post(self, state: State) -> None:
        req = urllib.request.Request(self.wled_url + "/json/state",
                                     data=json.dumps(state).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=1.0) as r:
            r.read()

    def apply(self, state: State) -> None:
        """Fire-and-forget: a dead or unreachable light is logged and skipped - it must
        never stall event consumption. Only network failures are swallowed (URLError,
        TimeoutError and socket errors are all OSError; plus a malformed HTTP reply); any
        other exception is a bug and propagates."""
        try:
            self._post(state)
        except (OSError, http.client.HTTPException) as e:
            print("[ocd-wled] wled post failed: %s" % e, flush=True)

    def set_steady(self, state: State, *, preempt: bool = False) -> None:
        with self._lock:
            self._steady = state
            pending = self._timer is not None
            if preempt and pending and not self._hold_flash:
                # Takeout opens the next visit inside the trainer's post-pull suppress window:
                # do not let a leftover verdict flash (e.g. a review-edited throw) delay the
                # next player's color flip past that window. Celebrations
                # (`hold=True`, rainbow) are never cut short.
                self._timer.cancel()
                self._timer = None
                self._gen += 1
                pending = False
        if not pending:
            self.apply(state)

    def flash(self, state: State, revert_s: float, *, hold: bool = False) -> None:
        """Show `state` now; after revert_s the current steady returns."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._gen += 1
            self._hold_flash = bool(hold)
            gen = self._gen
            t = self._timer_factory(revert_s, lambda: self._revert(gen))
            t.daemon = True
            self._timer = t
        self.apply(state)
        t.start()

    def _revert(self, gen: int) -> None:
        with self._lock:
            if gen != self._gen:           # superseded by a later flash or a cancel
                return
            self._timer = None
            self._hold_flash = False
            s = self._steady
        if s is not None:
            self.apply(s)

    def cancel_all(self) -> None:
        with self._lock:
            self._gen += 1
            self._hold_flash = False
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
