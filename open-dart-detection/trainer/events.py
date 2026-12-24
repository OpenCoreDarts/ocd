"""Trainer event bus: the public, read-only stream consumers subscribe to via
GET /events — the extension seam sidecars (ocd-wled, later darts-voice) plug
into, the way darts-wled plugs into autodarts.

NAMING: this is neither the decision log (ctx.elog jsonl) nor
GameEvent/st.ui_events (UI toasts via /status). Public contract: docs/EVENTS_API.md.

Bus rules:
- ring buffer, process-local monotonic ids; `epoch` distinguishes processes so a
  reconnecting consumer can never be replayed another process's history
- publish() NEVER raises and never blocks on subscribers
"""
import os
import threading
import time
from collections import deque

CONTRACT_V = 1
RING_CAPACITY = 256
MAX_SUBSCRIBERS = 8      # LAN, few clients (bridge + curl + voice). Ninth connect -> 503.
MAX_SUBSCRIBERS_PER_CLIENT = 3  # one LAN address cannot take every slot
LOOPBACK_RESERVED = 2    # LAN clients leave these slots for the board itself

# GameEvent types forwarded verbatim onto the bus after a `throw`. score_update is
# deliberately absent — it is folded into throw.outcome.
FORWARDED_GAME_EVENTS = ("bust", "game_over", "leg_complete", "round_complete",
                         "target_change", "halved", "decider",
                         # the party shelf's own moments (EVENTS_API.md lists each payload)
                         "gotcha", "life_lost", "bar_set", "half_complete", "phase_change",
                         "step_back")

_SECTOR_RINGS = ("single", "double", "triple")


class EventBus:
    def __init__(self, capacity: int = RING_CAPACITY):
        self._buf = deque(maxlen=capacity)
        self._next_id = 1
        self._cond = threading.Condition()
        self.subscribers = 0
        self._held: list[str] = []          # client host of each live subscriber
        self._by_client: dict[str, int] = {}
        # SSE streams wait on an asyncio.Event, not a pool thread. Each entry is
        # (loop, event). publish wakes them with call_soon_threadsafe.
        self._async_waiters: list[tuple] = []
        # Process fingerprint inside every SSE id ("<epoch>-<n>"): after a trainer
        # restart old ids are meaningless, and this is what makes them detectably so.
        self.epoch = "%x%x" % (int(time.time() * 1000) & 0xFFFFFFFF, os.getpid())

    def publish(self, ev_type: str, data: dict | None = None):
        """Append one event and wake waiters. NEVER raises (an events bug must never
        cost a dart) — on any failure the event is dropped and None returned."""
        try:
            with self._cond:
                ev = {"id": self._next_id, "v": CONTRACT_V, "type": str(ev_type),
                      "ts": time.time(), "data": dict(data or {})}
                self._next_id += 1
                self._buf.append(ev)
                self._cond.notify_all()
                waiters = list(self._async_waiters)
            for loop, wake in waiters:
                try:
                    loop.call_soon_threadsafe(wake.set)
                except RuntimeError:
                    pass
            return ev
        except Exception:
            return None

    def since(self, last_event_id: str | None):
        """(events, reset_reason, tail_from) for a client's Last-Event-ID.

        - None (first connect): ([], None, newest) — live-tail only, no bus_reset.
        - "<this epoch>-<n>" still in the ring: (replay after n, None, newest).
        - anything else: ([], "restart"|"stale_id", newest) — the caller emits a
          synthetic bus_reset; the bus never invents history.
        All three computed under one lock so `tail_from` can't miss a concurrent publish."""
        with self._cond:
            newest = self._next_id - 1
            if last_event_id is None:
                return [], None, newest
            epoch, sep, ns = str(last_event_id).rpartition("-")
            try:
                n = int(ns)
            except ValueError:
                return [], "stale_id", newest
            if not sep or epoch != self.epoch:
                return [], "restart", newest
            oldest = self._buf[0]["id"] if self._buf else self._next_id
            if n > newest or n < oldest - 1:
                return [], "stale_id", newest
            return [e for e in self._buf if e["id"] > n], None, newest

    def wait(self, after_id: int, timeout: float):
        """Block until an event newer than after_id exists (or timeout); return the
        new events (possibly []). Callers other than the SSE stream use this."""
        with self._cond:
            self._cond.wait_for(lambda: self._next_id - 1 > after_id, timeout=timeout)
            return [e for e in self._buf if e["id"] > after_id]

    def after(self, after_id: int):
        """Events newer than after_id, without waiting."""
        with self._cond:
            return [e for e in self._buf if e["id"] > after_id]

    def listen(self, loop, wake) -> None:
        """Register an asyncio.Event the SSE stream waits on. Several loops may exist."""
        with self._cond:
            self._async_waiters.append((loop, wake))

    def unlisten(self, loop, wake) -> None:
        with self._cond:
            try:
                self._async_waiters.remove((loop, wake))
            except ValueError:
                pass

    def snapshot(self):
        """(epoch, all buffered events) — /events/recent and tests."""
        with self._cond:
            return self.epoch, list(self._buf)

    def try_subscribe(self, client: str | None = None) -> bool:
        host = (client or "").strip()
        with self._cond:
            if self.subscribers >= MAX_SUBSCRIBERS:
                return False
            # Loopback sidecars on the board itself share one address; only the global cap binds them.
            # Other addresses stop short of the reserved loopback slots.
            if not (host and _loopback(host)):
                if self.subscribers >= MAX_SUBSCRIBERS - LOOPBACK_RESERVED:
                    return False
                if host and self._by_client.get(host, 0) >= MAX_SUBSCRIBERS_PER_CLIENT:
                    return False
            self._held.append(host)
            self.subscribers = len(self._held)
            if host:
                self._by_client[host] = self._by_client.get(host, 0) + 1
            return True

    def unsubscribe(self, client: str | None = None):
        with self._cond:
            if not self._held:
                self.subscribers = 0
                return
            if client is None:
                host = self._held.pop()
            else:
                host = (client or "").strip()
                try:
                    self._held.remove(host)
                except ValueError:
                    host = self._held.pop()
            self.subscribers = len(self._held)
            if host:
                n = self._by_client.get(host, 0) - 1
                if n <= 0:
                    self._by_client.pop(host, None)
                else:
                    self._by_client[host] = n


def _loopback(host: str) -> bool:
    h = host.strip().lower()
    if h in ("::1", "localhost"):
        return True
    if h.startswith("127."):
        return True
    if h.startswith("::ffff:127."):
        return True
    return False


def geometric_hit(target, target_ring, sector, ring) -> bool:
    """The pinned geometric rule — the FALLBACK only; a game's own
    score_update `hit` bit always wins (derive_outcome). target: int 1..20 | "Bull"."""
    if target == "Bull":
        if target_ring == "double":
            return ring == "bull"                       # inner bull only
        return ring in ("bull", "25")
    if target_ring == "double":
        return ring == "double" and sector == target
    if target_ring in ("triple", "treble"):             # base.py comment says "treble"
        return ring == "triple" and sector == target
    # "segment" / None: any scoring ring on the sector
    return sector == target and ring in _SECTOR_RINGS


def derive_outcome(*, ring, sector, bounce, game_events=None,
                   pre_target=None, target_ring=None) -> str:
    """bounce | miss | bust | hit_target | scored — derived centrally so no
    game mode carries LED logic. game_events=None => dart_landed preview: no bust
    branch (game not applied yet), no hit bit — geometric fallback only."""
    if bounce:
        return "bounce"
    if ring == "miss":
        return "miss"
    if game_events is not None:
        for e in game_events:
            if e.type == "bust":
                return "bust"
        for e in game_events:
            if e.type == "score_update" and e.payload.get("hit") is not None:
                return "hit_target" if e.payload["hit"] else "scored"
    if pre_target is not None:
        return ("hit_target"
                if geometric_hit(pre_target, target_ring, sector, ring) else "scored")
    return "scored"
