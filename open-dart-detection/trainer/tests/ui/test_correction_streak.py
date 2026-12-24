"""The Detection card's grid says how long this board has gone without a correction.

Two rows when a correction is on record (the count, then the day with its reason inside that
row), one row when none is, none on an empty board. Screenshots are written only when
OCD_SHOTS_DIR is set.
"""
import json
import os
from datetime import datetime, timedelta

from playwright.sync_api import expect

from trainer.stats.store import StatsStore

VIEWPORTS = ((800, 1280), (1280, 800), (412, 915))

PLACEMENT = [
    {"label": "Darts since the last correction", "detail": "", "value": "1284"},
    {
        "label": "Last correction",
        "detail": "Wrong placement — the score was right, the marker was off.",
        "value": "12 days ago",
    },
]
MOTION = [
    {"label": "Darts since the last correction", "detail": "", "value": "40"},
    {
        "label": "Last correction",
        "detail": "Missed dart — the board did not see it.",
        "value": "3 days ago",
    },
]
UNKNOWN = [
    {"label": "Darts since the last correction", "detail": "", "value": "—"},
    {
        "label": "Last correction",
        "detail": "Kind unknown — this board cannot tell.",
        "value": "12 days ago",
    },
]
NONE = [
    {"label": "Darts since the last correction", "detail": "", "value": "12"},
]


def _noon(days_ago):
    now = datetime.now().astimezone()
    day = (now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    return day.timestamp()


def _wipe(store):
    with store._lock:
        db = store._db
        db.execute("DELETE FROM throws")
        db.execute("DELETE FROM removed_darts")
        db.execute("DELETE FROM games")
        db.commit()


def _throw(store, ts, capture_id, **kw):
    proposal = kw.get("proposal", (0.0, 50.0))
    proposed = None if proposal is None else {"x": proposal[0], "y": proposal[1]}
    store.add_throw(
        "board", 1, 1, ts, kw.get("score", "S20"), kw.get("sector", 20), kw.get("ring", "single"),
        kw.get("x", 0.0), kw.get("y", 50.0), proposed, kw.get("source", "model"),
        kw.get("corrected", False), False, kw.get("context") or {"dart_origin": "detected"},
        capture_id=capture_id)


def _base(store):
    """A short count row, a medium one and a long one, all older than the correction on screen."""
    store.new_game("board", "501", {"players": ["ann"]}, "ann", "dev", _noon(40))
    _throw(store, _noon(40), "old-clean")
    _throw(store, _noon(30), "old-bounce",
           context={"dart_origin": "detected", "bounced_by_player": True})
    _throw(store, _noon(20), "old-false",
           context={"dart_origin": "auto_bounce", "auto_bounce_overturned": True})


def _cleans(store, n, ts):
    for i in range(n):
        _throw(store, ts, "clean-%d" % i)


def _open(page):
    if page.locator("#stats-close").is_visible():
        page.click("#stats-close")
    page.click("#show-stats")
    expect(page.locator("#stats-pane")).to_be_visible()


def _rows(page):
    return page.locator("[data-streak-row]").evaluate_all(
        """(rows) => rows.map((r) => {
          const label = r.querySelector('[data-det-label]')
          const text = [...label.childNodes].filter((n) => n.nodeType === 3)
            .map((n) => n.textContent).join('').trim()
          const detail = r.querySelector('[data-det-detail]')
          return {
            label: text,
            detail: detail ? detail.textContent.trim() : '',
            value: r.querySelector('[data-det-value]').textContent.trim(),
          }
        })""")


def _measure(page):
    return page.locator("#stats-detection").evaluate(
        """(card) => {
          const rows = [...card.querySelectorAll('[data-det-row]')]
          const box = (el) => el.getBoundingClientRect()
          const labels = rows.map((r) => r.querySelector('[data-det-label]'))
          const values = rows.map((r) => r.querySelector('[data-det-value]'))
          const over = (el) => el.scrollWidth - el.clientWidth
          const streak = rows.filter((r) => r.hasAttribute('data-streak-row'))
          const last = card.querySelector('[data-last-correction]')
          const detail = last ? last.querySelector('[data-det-detail]') : null
          let detailInside = null
          if (last && detail) {
            const rb = box(last)
            const db = box(detail)
            const vb = box(last.querySelector('[data-det-value]'))
            detailInside = db.top >= rb.top - 0.5 && db.bottom <= rb.bottom + 0.5
              && db.left >= rb.left - 0.5 && db.right <= rb.right + 0.5
              && db.top > vb.top + 4
          }
          return {
            labelX: labels.map((el) => box(el).x),
            valueRight: values.map((el) => box(el).right),
            heights: rows.map((r) => box(r).height),
            streak: rows.map((r) => r.hasAttribute('data-streak-row')),
            overflow: [over(card), ...labels.map(over), ...values.map(over),
              ...(detail ? [over(detail)] : [])],
            streakCount: streak.length,
            streakValues: streak.map((r) => r.querySelector('[data-det-value]').textContent.trim()),
            valueAlign: values.map((el) => getComputedStyle(el).textAlign),
            valueInset: rows.map((r) => box(r.querySelector('[data-det-value]')).top - box(r).top),
            detailInside,
          }
        }""")


def _spread(xs):
    return max(xs) - min(xs) if xs else 0


def _aligned(m, where, n_rows):
    assert _spread(m["labelX"]) <= 1, (where, m["labelX"])
    assert _spread(m["valueRight"]) <= 1, (where, m["valueRight"])
    assert all(v <= 0 for v in m["overflow"]), (where, m["overflow"])
    assert m["streakCount"] == n_rows, (where, m["streakCount"])
    assert all(m["streakValues"]), (where, m["streakValues"])
    assert all(a == "right" for a in m["valueAlign"]), (where, m["valueAlign"])
    assert _spread(m["valueInset"]) <= 1, (where, m["valueInset"])
    if n_rows == 2:
        assert m["detailInside"] is True, where
    else:
        assert m["detailInside"] is None, where


def _round(m):
    return {
        "labelX": [round(x, 1) for x in m["labelX"]],
        "valueRight": [round(x, 1) for x in m["valueRight"]],
        "heights": [round(h, 1) for h in m["heights"]],
        "valueInset": [round(x, 1) for x in m["valueInset"]],
        "streak": m["streak"],
        "streakValues": m["streakValues"],
    }


def _shot(page, state, w, h, shots):
    if not shots:
        return
    os.makedirs(shots, exist_ok=True)
    target = "#stats-body" if state == "empty" else "#stats-detection"
    page.locator(target).screenshot(path=os.path.join(shots, "%s-%dx%d.png" % (state, w, h)))


def test_the_board_view_shows_the_streak_on_the_this_board_card(ui, tmp_path):
    """The count and the last correction are rows of the Detection card, at three viewports."""
    store = StatsStore(str(tmp_path))
    shots = os.environ.get("OCD_SHOTS_DIR")
    now = datetime.now().timestamp()
    measured = {}

    def place():
        _wipe(store)
        _base(store)
        _throw(store, _noon(12), "event", y=58.0, corrected=True)
        _cleans(store, 1284, now)

    def motion():
        _wipe(store)
        _base(store)
        _throw(store, _noon(3), "event", y=70.0, proposal=None, source="manual-add",
               context={"dart_origin": "added_by_player"})
        _cleans(store, 40, now)

    def unknown():
        _wipe(store)
        _base(store)
        _throw(store, _noon(12), "event", proposal=None, corrected=True)

    def none_yet():
        _wipe(store)
        store.new_game("board", "501", {"players": ["ann"]}, "ann", "dev", _noon(2))
        _cleans(store, 12, now)

    def empty():
        _wipe(store)

    states = (
        ("placement", place, PLACEMENT),
        ("motion", motion, MOTION),
        ("unknown", unknown, UNKNOWN),
        ("none", none_yet, NONE),
        ("empty", empty, None),
    )
    for name, seed, want in states:
        seed()
        _open(ui)
        measured[name] = {}
        if want is None:
            expect(ui.locator("#stats-detection")).to_have_count(0)
            expect(ui.locator("[data-streak-row]")).to_have_count(0)
            expect(ui.locator("#stats-body")).to_contain_text("no throws on this board yet")
        else:
            expect(ui.locator("#stats-detection [data-streak-row]")).to_have_count(len(want))
            expect(ui.locator("#stats-detection [data-last-correction]")).to_have_count(
                1 if len(want) == 2 else 0)
            assert _rows(ui) == want, _rows(ui)
        for w, h in VIEWPORTS:
            ui.set_viewport_size({"width": w, "height": h})
            key = "%dx%d" % (w, h)
            if want is None:
                expect(ui.locator("#stats-body")).to_contain_text("no throws on this board yet")
            else:
                ui.locator("#stats-detection").scroll_into_view_if_needed()
                m = _measure(ui)
                _aligned(m, "%s %s" % (name, key), len(want))
                measured[name][key] = _round(m)
            _shot(ui, name, w, h, shots)
    if shots:
        with open(os.path.join(shots, "align.json"), "w", encoding="utf-8") as f:
            json.dump(measured, f)


def test_the_player_view_has_no_streak_sentence(ui, tmp_path):
    store = StatsStore(str(tmp_path))
    _base(store)
    _throw(store, _noon(12), "event", y=58.0, corrected=True)
    _cleans(store, 3, datetime.now().timestamp())
    _open(ui)
    expect(ui.locator("#stats-correction-streak")).to_be_visible()
    ui.select_option("#stats-player-sel", "ann")
    expect(ui.locator("#stats-title")).to_have_text("ann")
    expect(ui.locator("#stats-detection")).to_have_count(0)
    expect(ui.locator("#stats-correction-streak")).to_have_count(0)
    text = ui.locator("#stats-body").inner_text()
    assert "Darts since the last correction" not in text
    assert "the marker was off" not in text
