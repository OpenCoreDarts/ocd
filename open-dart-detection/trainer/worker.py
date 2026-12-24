"""The rig's own scoring loop.

Until 0.7.5x the browser was the scheduler: GET /poll ran gate.classify, the ONNX
propose and hold/commit/takeout, so a tablet that dozed stopped the BOARD from
scoring (three darts, all detected, none scored). This thread
is what makes the board autonomous; /poll became a reader.

Deliberately thin: it owns no decisions. Everything it does is pipe.decide_once(),
which is the code /poll used to run, so there is exactly one implementation of
scoring and the tests can drive it synchronously without a thread.
"""
import threading


class DecisionWorker:
    def __init__(self, ctx, pipe, interval: float = 0.4, kick=None):
        """kick: optional threading.Semaphore the monitor releases per queued event —
        wakes the tick early so a settled dart never waits out the blind interval
        (0..400ms of pure latency). None = periodic only."""
        self.ctx, self.pipe, self.interval = ctx, pipe, interval
        self._kick = kick
        self._stop = threading.Event()
        self._t = None

    def start(self):
        self._t = threading.Thread(target=self._run, name="decision-worker", daemon=True)
        self._t.start()

    def stop(self, timeout: float = 2.0):
        self._stop.set()
        if self._t:
            self._t.join(timeout)

    def _run(self):
        while True:
            if self._kick is not None:
                # Wakes instantly on a queued event; the timeout keeps the periodic
                # duties (dispute timeouts, fieldab, OTA swap) on the same cadence.
                self._kick.acquire(timeout=self.interval)
                if self._stop.is_set():
                    break
            elif self._stop.wait(self.interval):
                break
            try:
                self.ctx.maybe_apply_fieldab()
                self.ctx.maybe_swap_model()
                self.pipe.decide_once()
            except Exception as e:                      # a scoring bug must not kill the loop
                self.ctx.elog("worker_error", exc=repr(e)[:300])   # never raises (context.py)
                print("[worker] tick failed: %s" % e, flush=True)
