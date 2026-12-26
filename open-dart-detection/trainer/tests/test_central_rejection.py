"""When central REFUSES a rig, the rig must say so. Silent data loss is the worst failure.

The case: a board enrolled, then DT_RIG_ID was changed to a friendly name. The
token stays bound to the id from enrollment, so `enforce_rig` 403s every write — while model
downloads keep working, because reads are not rig-bound.

The result was a rig that looked perfect. It played, it scored darts, it downloaded a new model, it
showed no error whatsoever — and central received nothing. Every heartbeat, every
event, every throw: refused, and dropped on the floor with a one-line log entry buried under a flood
of `GET /poll 200 OK`.

A 401/403 is not a network blip. It means central will refuse this rig FOREVER until a human fixes
it. It has to be latched and shouted, not retried into the void.
"""
import time

from trainer.central_client import Submitter, _explain, _is_rejection


class Resp:
    def __init__(self, status, detail=None):
        self.status_code = status
        self._detail = detail
        self.text = detail or ""

    def json(self):
        if self._detail is None:
            raise ValueError("no json")
        return {"detail": self._detail}


class HTTPErr(Exception):
    def __init__(self, resp):
        super().__init__("Client error '%s' for url ..." % resp.status_code)
        self.response = resp


BOUND = "this token may only write for rig 'rig-5e5e5e5e5e5e'"


def test_it_keeps_the_servers_explanation_not_httpxs_useless_one():
    """httpx says "Client error '403 Forbidden' for url ..." — which tells you nothing. Central
    replies with the actual answer. The rig had it in hand and threw it away."""
    msg = _explain(HTTPErr(Resp(403, BOUND)))
    assert "403" in msg and "rig-5e5e5e5e5e5e" in msg, msg


def test_403_and_401_are_rejections_5xx_and_timeouts_are_not():
    assert _is_rejection(HTTPErr(Resp(403)))
    assert _is_rejection(HTTPErr(Resp(401)))
    assert not _is_rejection(HTTPErr(Resp(500)))      # central having a bad day: retry, do not panic
    assert not _is_rejection(HTTPErr(Resp(503)))
    assert not _is_rejection(TimeoutError("offline"))  # a rig in a shed with bad wifi is FINE


class FakeClient:
    def __init__(self, exc=None):
        self.exc = exc
        self.calls = 0

    def post_health(self, payload):
        self.calls += 1
        if self.exc:
            raise self.exc
        return {"ok": True}


class FakeOutbox:
    def pending(self):
        return 0


def _submit_and_wait(sub, payload, until=None):
    """Wait only for *this* post_health thread — not every daemon in the process.

    Joining all daemons hangs the full suite once other tests leave long-lived
    workers (telemetry, hub-match outbox, …). FakeClient.calls is the latch.
    """
    n = getattr(sub.client, "calls", 0)
    sub.post_health(payload)                          # fire-and-forget: runs on a thread
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        # The call counter moves when the fake is CALLED; the worker sets the rejected latch only
        # after the call returns or raises. Returning on the counter alone raced it: CI's
        # test-trainer-full saw `assert ''` (0.11.56). A test that needs the latch
        # passes `until` and the wait lasts until the worker has written it.
        if getattr(sub.client, "calls", 0) > n and (until is None or until()):
            return
        time.sleep(0.005)
    raise AssertionError("post_health worker did not finish within 2s")


def test_a_403_LATCHES_so_the_ui_can_scream():
    """Without this the rig plays on, cheerfully binning every throw, and nobody finds out for 35
    minutes — which is exactly what happened."""
    sub = Submitter(FakeClient(HTTPErr(Resp(403, BOUND))), FakeOutbox(), auto_flush=False)
    before = sub.rejected
    assert before == ""
    _submit_and_wait(sub, {"rig_id": "seat-n2"}, until=lambda: sub.rejected)
    assert sub.rejected, "a 403 did not latch — the UI has no way to warn the player"
    assert "rig-5e5e5e5e5e5e" in sub.rejected, "the latch lost the server's explanation"


def test_a_transient_failure_does_NOT_latch():
    """A rig with flaky wifi must not permanently claim it is rejected. Only 401/403 mean that."""
    sub = Submitter(FakeClient(TimeoutError("wifi died")), FakeOutbox(), auto_flush=False)
    _submit_and_wait(sub, {"rig_id": "seat-n2"})
    assert sub.rejected == "", "a timeout was mistaken for a permanent rejection"


def test_a_later_success_CLEARS_the_latch():
    """Once the human fixes the rig id, the warning must go away by itself."""
    sub = Submitter(FakeClient(HTTPErr(Resp(403, BOUND))), FakeOutbox(), auto_flush=False)
    _submit_and_wait(sub, {"rig_id": "seat-n2"}, until=lambda: sub.rejected)
    assert sub.rejected

    sub.client = FakeClient()                         # identity fixed; central accepts us now
    _submit_and_wait(sub, {"rig_id": "rig-5e5e5e5e5e5e"}, until=lambda: sub.rejected == "")
    assert sub.rejected == "", "the rig kept claiming it was rejected after central accepted it"
