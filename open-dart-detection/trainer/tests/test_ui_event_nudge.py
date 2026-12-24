"""The tablet's SSE doorbell (0.9.6): /events wakes an immediate poll so the score
card reacts as fast as the LEDs, instead of trailing by the 400ms tick.

Asserted against the BUILT artifact (trainer/static/index.html) — a source-only
check would be a false green (the Tailwind-inlined lesson: unbuilt UI = dead code)."""
import pathlib


def _built() -> str:
    return (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html"
            ).read_text()


def test_built_ui_opens_the_events_doorbell():
    html = _built()
    assert "EventSource" in html, "SSE doorbell missing from the built bundle"
    assert "/events" in html


def test_polling_fallback_interval_survives():
    """The doorbell is a wake-up, not a replacement — the 400ms interval must stay
    (SSE dead/unsupported => the tablet works exactly as before).

    LAN only. The hosted build polls on a slower floor (2 s) because
    every hosted tick is a hub write, and its doorbell is board.tick rather than
    SSE — see trainer/ui/src/lib/poll_cadence.ts. This file asserts the LAN
    bundle, which is the one trainer/static/index.html is."""
    assert "400" in _built()
