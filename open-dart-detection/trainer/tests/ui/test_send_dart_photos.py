"""The settings row for sending dart photos."""
import pytest
from playwright.sync_api import expect

from trainer.central_client import NullCentral
from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve


class _Sub(NullCentral):
    configured = True

    def __init__(self, photo_free=False):
        self.photo_free = photo_free

    def known_capability(self, name):
        return name == "plane_a_v2" or (self.photo_free and name == "photo_free_global")

    def submit_throw(self, *a, **k):
        pass

    def post_highscore(self, *a, **k):
        pass

    def post_elo(self, *a, **k):
        pass

    def post_events(self, *a, **k):
        pass

    def post_feedback(self, *a, **k):
        pass

    def post_calibration(self, *a, **k):
        pass

    def pending(self):
        return 0

    def get_leaderboard(self, *a, **k):
        return None


def test_the_settings_row_offers_sending_dart_photos(tmp_path, page):
    app = create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1",
                     monitor=StubMonitor(), submitter=_Sub(),
                     batch_review=True, telemetry_start=False)
    gen = _serve(app)
    base = next(gen)
    try:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(base, wait_until="domcontentloaded")
        page.wait_for_selector("#start", state="visible", timeout=10_000)
        if page.locator("#user-pane").is_visible():
            page.click("#user-close")
        page.click("#start-settings")
        row = page.locator("#set-photos-row")
        expect(row).to_be_visible()
        expect(row).to_contain_text("Help improve detection (send dart photos)")
        expect(page.locator("#set-photos-hint")).to_contain_text(
            "Dart photos train the vision model and attach board photos to 180s.")
        box = page.locator("#set-photos")
        expect(box).to_be_checked()
        # the page says so at the tap; the board knows once the save is answered
        with page.expect_response(lambda r: r.url.endswith("/settings/photos") and r.request.method == "POST"):
            box.uncheck()
        expect(page.locator("#set-photos-hint")).to_contain_text(
            "Off: your 180s have no photo, and the accuracy heatmap stays on this board.")
        assert page.request.get(base + "/settings/photos").json()["send_dart_photos"] is False
    finally:
        gen.close()


NEEDS = "Your stats and the Board and Group lists work without them. Global needs them."
NOT_NEEDED = "Stats and leaderboards work without them. Please leave it on if you can: these photos help the detection get better."


@pytest.mark.parametrize("photo_free,said,unsaid", [(False, NEEDS, NOT_NEEDED), (True, NOT_NEEDED, NEEDS)])
def test_both_places_say_whether_global_needs_the_photos(tmp_path, page, photo_free, said, unsaid):
    app = create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1",
                     monitor=StubMonitor(), submitter=_Sub(photo_free),
                     batch_review=True, telemetry_start=False)
    gen = _serve(app)
    base = next(gen)
    try:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(base, wait_until="domcontentloaded")
        page.wait_for_selector("#start", state="visible", timeout=10_000)
        if page.locator("#user-pane").is_visible():
            page.click("#user-close")
        for hint, box in (("#home-photos-hint", "#home-photos"), ("#set-photos-hint", "#set-photos")):
            if hint == "#set-photos-hint":
                page.click("#start-settings")
            expect(page.locator(hint)).to_be_visible()
            expect(page.locator(hint)).to_contain_text(said)
            expect(page.locator(hint)).not_to_contain_text(unsaid)
            assert page.locator(hint).inner_text().split("\n")[1] == said
            expect(page.locator(box)).to_be_checked()
        page.locator("#set-photos").uncheck()
        expect(page.locator("#set-photos-hint")).to_contain_text(said)
        expect(page.locator("#set-photos-note")).to_have_text(
            "" if photo_free else "Scores may not appear on Global.")
    finally:
        gen.close()
