"""A clock tests can move instead of sleeping on the real one.

`FakeClock(monkeypatch)` shifts `time.time()` AND `time.monotonic()` forward together by however
much the test `advance()`s — every module that reads the clock as `time.time()` / `time.monotonic()`
sees the same jump a real sleep would have produced, without the test waiting for it. Thread
timeouts are untouched (threading/queue bind their own monotonic at import), so nothing that
blocks on a lock or event is affected. Restored by monkeypatch at teardown.
"""
from __future__ import annotations

import time


class FakeClock:
    def __init__(self, monkeypatch):
        self.offset = 0.0
        real_time, real_mono = time.time, time.monotonic
        monkeypatch.setattr(time, "time", lambda: real_time() + self.offset)
        monkeypatch.setattr(time, "monotonic", lambda: real_mono() + self.offset)

    def advance(self, seconds: float) -> None:
        self.offset += float(seconds)
