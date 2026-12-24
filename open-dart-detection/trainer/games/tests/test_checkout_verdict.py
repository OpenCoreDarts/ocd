"""Checkout darts carry `on_track`, not `hit`.

`hit` means the dart hit the target. Checkout's target is the remaining number, so a
setup dart is not a hit. `on_track` is True when the dart is the route's next dart or
still leaves a finish with the darts left; False on a bust, a miss, or a dart that
leaves no finish. A finishing double sends no `hit`; `on_track` is True so the
LED does not treat the remaining number as a missed segment.
"""
from trainer.games.base import Throw
from trainer.games.checkout import Checkout
from trainer.games.checkout_routes import CheckoutRoutes
from trainer.games.finish import checkout_route
from trainer.games.finishing50 import Finishing50


def _t(score, sector, ring):
    return Throw(score, sector, ring)


def _payload(evs, key):
    for e in evs:
        if key in e.payload:
            return e.payload[key]
    return None


def _hit(evs):
    return _payload(evs, "hit")


def _on_track(evs):
    return _payload(evs, "on_track")


def test_setup_dart_on_the_suggested_route_is_on_track_not_a_hit():
    g = Checkout(start=48)
    g.checkout_style = "d16"
    assert g.plan(3)[:2] == ["S16", "D16"]
    evs = g.apply_throw(_t("S16", 16, "single"))
    assert _on_track(evs) is True
    assert _hit(evs) is None
    assert g.remaining == 32


def test_off_route_dart_that_still_leaves_a_finish_is_on_track():
    g = Checkout(start=32)
    assert g.plan(3) == ["D16"]
    evs = g.apply_throw(_t("S8", 8, "single"))          # leaves 24, still D12
    assert checkout_route(24, 2) == ["D12"]
    assert _on_track(evs) is True
    assert _hit(evs) is None
    assert g.remaining == 24


def test_d10_on_40_is_on_track_and_not_a_hit():
    g = Checkout(start=40)
    evs = g.apply_throw(_t("D10", 10, "double"))        # leaves 20, still D10
    assert checkout_route(20, 2) == ["D10"]
    assert _on_track(evs) is True
    assert _hit(evs) is None
    assert g.remaining == 20


def test_dart_that_leaves_no_finish_is_not_on_track():
    g = Checkout(start=43)
    g.apply_throw(_t("S1", 1, "single"))                 # 42, two darts, still a finish
    evs = g.apply_throw(_t("S1", 1, "single"))          # 41 with one dart: no out
    assert checkout_route(41, 1) is None
    assert _on_track(evs) is False
    assert _hit(evs) is None
    assert g.remaining == 41


def test_bust_is_not_on_track():
    g = Checkout(start=40)
    evs = g.apply_throw(_t("T20", 20, "triple"))
    assert [e.type for e in evs][:1] == ["bust"]
    assert not any(e.type == "score_update" for e in evs)
    assert _on_track(evs) is False
    assert _hit(evs) is None


def test_miss_is_not_on_track():
    g = Checkout(start=32)
    evs = g.apply_throw(_t("MISS", None, "miss"))
    assert _on_track(evs) is False
    assert _hit(evs) is None
    assert g.remaining == 32


def test_finishing_double_is_on_track_and_not_a_hit():
    g = Checkout(start=32)
    evs = g.apply_throw(_t("D16", 16, "double"))
    assert _hit(evs) is None
    assert _on_track(evs) is True
    assert g.checkouts == 1


def test_finishing50_inherits_the_checkout_on_track_verdict():
    g = Finishing50.init({})
    evs = g.apply_throw(_t("S18", 18, "single"))        # 50 -> 32
    assert _on_track(evs) is True
    assert _hit(evs) is None
    evs = g.apply_throw(_t("S16", 16, "single"))        # 32 -> 16, D8 still on
    assert _on_track(evs) is True
    assert _hit(evs) is None
    evs = g.apply_throw(_t("D8", 8, "double"))
    assert _hit(evs) is None
    assert _on_track(evs) is True
    assert g.checkouts == 1


def test_checkout_121_setup_on_the_opening_route_is_on_track():
    g = Checkout.init({"start": 41, "rounds": 3})
    assert g.plan(3)[0] == "S1"
    evs = g.apply_throw(_t("S1", 1, "single"))
    assert _on_track(evs) is True
    assert _hit(evs) is None


def test_checkout_routes_still_reports_its_own_double_hit():
    g = CheckoutRoutes.init({"rounds": 1})
    evs = g.apply_throw(_t("D20", 20, "double"))
    assert _hit(evs) is True
    evs = g.apply_throw(_t("S10", 10, "single"))
    assert _hit(evs) is False
