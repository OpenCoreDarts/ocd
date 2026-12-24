"""Trainer event bus (SSE events): ring buffer + Last-Event-ID semantics.
This is NOT the decision log (ctx.elog) and NOT GameEvent/ui_events — see docs/EVENTS_API.md."""
import threading

from trainer.events import CONTRACT_V, RING_CAPACITY, EventBus


def test_publish_returns_envelope_with_monotonic_ids():
    bus = EventBus()
    a = bus.publish("game_start", {"mode": "count_up"})
    b = bus.publish("throw", {"score": "S20"})
    assert a["id"] == 1 and b["id"] == 2
    assert a["v"] == CONTRACT_V and a["type"] == "game_start"
    assert a["data"] == {"mode": "count_up"} and a["ts"] > 0


def test_publish_never_raises_on_bad_data():
    """An events bug must never cost a dart. Unserializable data is the bus's
    problem at DELIVERY time, not publish time — publish must swallow anything."""
    bus = EventBus()
    assert bus.publish("x", None) is not None            # data=None -> {}
    assert bus.publish("x", None)["data"] == {}


def test_since_first_connect_is_live_tail_only():
    """No Last-Event-ID (first connect) -> no replay and NO bus_reset
    (a first connect must not look like a restart)."""
    bus = EventBus()
    bus.publish("a", {})
    bus.publish("b", {})
    events, reason, tail_from = bus.since(None)
    assert events == [] and reason is None and tail_from == 2


def test_since_replays_from_known_id():
    bus = EventBus()
    bus.publish("a", {})
    bus.publish("b", {})
    bus.publish("c", {})
    events, reason, _ = bus.since("%s-1" % bus.epoch)
    assert reason is None and [e["type"] for e in events] == ["b", "c"]


def test_since_current_id_replays_nothing():
    bus = EventBus()
    bus.publish("a", {})
    events, reason, _ = bus.since("%s-1" % bus.epoch)
    assert events == [] and reason is None


def test_since_other_process_epoch_is_restart():
    """Ids are process-local; an id minted by a previous trainer process must trigger
    bus_reset('restart'), never a wrong replay."""
    bus = EventBus()
    bus.publish("a", {})
    events, reason, _ = bus.since("deadbeef-1")
    assert events == [] and reason == "restart"


def test_since_fallen_out_of_ring_is_stale():
    bus = EventBus(capacity=4)
    for i in range(10):
        bus.publish("e%d" % i, {})
    events, reason, _ = bus.since("%s-2" % bus.epoch)   # id 2 evicted (ring holds 7..10)
    assert events == [] and reason == "stale_id"


def test_since_garbage_header_is_stale():
    bus = EventBus()
    events, reason, _ = bus.since("not-a-real-id-????")
    assert events == [] and reason == "stale_id"


def test_ring_capacity_bounds_memory():
    bus = EventBus()
    for i in range(RING_CAPACITY + 50):
        bus.publish("e", {"i": i})
    _, evs = bus.snapshot()
    assert len(evs) == RING_CAPACITY
    assert evs[0]["data"]["i"] == 50                    # oldest 50 evicted


def test_wait_wakes_on_publish():
    bus = EventBus()
    got = []

    def waiter():
        got.extend(bus.wait(after_id=0, timeout=5.0))

    t = threading.Thread(target=waiter)
    t.start()
    bus.publish("hello", {})
    t.join(timeout=5.0)
    assert not t.is_alive() and got and got[0]["type"] == "hello"


def test_wait_times_out_empty():
    bus = EventBus()
    assert bus.wait(after_id=0, timeout=0.05) == []


def test_publish_does_not_raise_when_a_listener_loop_is_closed():
    import asyncio
    bus = EventBus()
    loop = asyncio.new_event_loop()
    wake = asyncio.Event()
    bus.listen(loop, wake)
    loop.close()
    ev = bus.publish("hello", {})
    assert ev is not None and ev["type"] == "hello"
    bus.unlisten(loop, wake)


def test_subscriber_cap():
    bus = EventBus()
    from trainer.events import MAX_SUBSCRIBERS
    assert all(bus.try_subscribe("127.0.0.1") for _ in range(MAX_SUBSCRIBERS))
    assert bus.try_subscribe("127.0.0.1") is False      # the ninth is refused
    bus.unsubscribe("127.0.0.1")
    assert bus.try_subscribe("127.0.0.1") is True


def test_lan_subscribers_leave_two_slots_for_loopback():
    bus = EventBus()
    from trainer.events import LOOPBACK_RESERVED, MAX_SUBSCRIBERS
    lan_cap = MAX_SUBSCRIBERS - LOOPBACK_RESERVED
    assert all(bus.try_subscribe("192.168.0.%d" % (10 + i)) for i in range(lan_cap))
    assert bus.try_subscribe("192.168.0.40") is False
    assert bus.try_subscribe("127.0.0.1") is True
    assert bus.try_subscribe("::1") is True
    assert bus.try_subscribe("127.0.0.1") is False


def test_one_address_cannot_take_every_subscriber_slot():
    bus = EventBus()
    from trainer.events import MAX_SUBSCRIBERS_PER_CLIENT
    a, b = "192.168.0.10", "192.168.0.11"
    assert all(bus.try_subscribe(a) for _ in range(MAX_SUBSCRIBERS_PER_CLIENT))
    assert bus.try_subscribe(a) is False
    assert bus.try_subscribe(b) is True
    bus.unsubscribe(a)
    assert bus.try_subscribe(a) is True


def test_loopback_subscribers_are_not_held_to_the_per_client_cap():
    bus = EventBus()
    from trainer.events import MAX_SUBSCRIBERS, MAX_SUBSCRIBERS_PER_CLIENT
    assert MAX_SUBSCRIBERS_PER_CLIENT < MAX_SUBSCRIBERS
    assert all(bus.try_subscribe("127.0.0.1") for _ in range(MAX_SUBSCRIBERS_PER_CLIENT + 1))
    assert bus.subscribers == MAX_SUBSCRIBERS_PER_CLIENT + 1
