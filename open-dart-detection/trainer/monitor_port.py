"""The camera monitor's interface, as the trainer core uses it (MonitorPort), and the inert base
every stand-in monitor builds on (MonitorBase).

The real implementation is trainer.monitor.CameraMonitor. Before this module the interface was
undeclared: ~25 hasattr/getattr probes across pipeline/, routes/, context.py and server.py, each
silently doing nothing when a method was missing — so a renamed method would have switched a
production behaviour off without a single error. Core now calls the port directly; "no monitor"
is `ctx.monitor is None` and nothing else.

A test or design-harness monitor subclasses MonitorBase and overrides only what its scenario
drives. MonitorBase's answers are the "nothing is happening" ones the probes used to fall back to.
`test_monitor_port.py` pins that CameraMonitor, MonitorBase and the conftest StubMonitor all
carry the whole port."""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class MonitorPort(Protocol):
    """What the trainer core asks of a camera monitor (trainer.monitor.CameraMonitor)."""

    # live motion readings
    @property
    def motion(self) -> int: ...                       # current motion count (px)
    @property
    def peak_since_ref(self) -> int | None: ...        # peak motion since the last reset_peak
    last_peak: int                                     # peak of the last settled burst

    # the settle -> decide hand-off
    def poll_event(self): ...                          # frames of the next settle, or None
    def poll_event_bundle(self) -> dict | None: ...    # {frames, flight, peak, landed_at} or None
    def pop_near_misses(self) -> list: ...
    def pop_flight(self): ...
    def spec_frames(self): ...                         # (frames, key) during a settle, or None
    def release_cooldown(self, emit_ref, *, keep_s: float | None = None): ...
    def release_pull_cooldown(self, emit_ref) -> float | None: ...
    def suppress(self, seconds: float) -> None: ...
    def reset_peak(self) -> None: ...
    def reset_states(self) -> None: ...
    def states(self) -> list: ...

    # frames
    def snapshot(self) -> dict: ...
    def latest(self, c: int = 0) -> dict: ...
    def recent_board(self): ...
    def calibration_frames(self, n: int = 30, timeout_s: float = 6.0,
                           period_s: float = 0.01) -> dict: ...
    def debug_jpeg(self, cam: int | None = None): ...

    # health + the decision log
    def fps(self) -> dict: ...
    def camera_health(self) -> dict: ...
    def settle_stats(self) -> dict: ...
    def signals(self, emitted: bool) -> dict: ...

    # wiring + lifecycle
    def set_composite(self, Hc, order=(0, 1, 2)) -> None: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...

    # camera standby
    @property
    def camera_state(self) -> str: ...                 # on | asleep | waking | failed
    def sleep(self, reason: str = "timer") -> bool: ...
    def wake(self, trigger: str = "request") -> bool: ...
    def wait_ready(self, timeout_s: float | None = None) -> str: ...
    def wake_info(self) -> dict: ...


class MonitorBase:
    """An inert MonitorPort: a quiet board, no frames, no settles, no FSM. Stand-ins subclass it."""
    motion: Any = 0
    last_peak: Any = 0
    peak_since_ref: Any = None

    def poll_event(self):
        return None

    def poll_event_bundle(self):
        # The bundle is poll_event plus what the settle knew (flight, peak, landed_at); a
        # monitor that only scripts poll_event gets a bundle with none of those.
        ev = self.poll_event()
        return None if ev is None else {"frames": ev}

    def pop_near_misses(self) -> list:
        return []

    def pop_flight(self):
        return None

    def spec_frames(self):
        return None

    def release_cooldown(self, emit_ref, *, keep_s=None):
        return "no_fsm"                    # there is no motion FSM to hand a cooldown back to

    def release_pull_cooldown(self, emit_ref):
        return None                        # nothing handed back, so no window to guard

    def suppress(self, seconds) -> None:
        pass

    def reset_peak(self) -> None:
        pass

    def reset_states(self) -> None:
        pass

    def states(self) -> list:
        return []

    def snapshot(self) -> dict:
        return {}

    def latest(self, c=0) -> dict:
        return {}

    def recent_board(self):
        return None

    def calibration_frames(self, n=30, timeout_s=6.0, period_s=0.01) -> dict:
        return self.snapshot()

    def debug_jpeg(self, cam=None):
        return None

    def fps(self) -> dict:
        return {}

    def camera_health(self) -> dict:
        return {}

    def settle_stats(self) -> dict:
        return {}

    def signals(self, emitted) -> dict:
        return {}

    def set_composite(self, Hc, order=(0, 1, 2)) -> None:
        pass

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    # standby: a stand-in never sleeps, so every test and tool sees today's always-on cameras
    on_wake_done = None

    @property
    def camera_state(self) -> str:
        return "on"

    def sleep(self, reason: str = "timer") -> bool:
        return False

    def wake(self, trigger: str = "request") -> bool:
        return False

    def wait_ready(self, timeout_s: float | None = None) -> str:
        return "on"

    def wake_info(self) -> dict:
        return {}
