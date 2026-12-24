"""Settings Backup: a late GET /backup must not wipe a folder typed while it was in flight.

The pane opens and starts that GET without waiting. Export then posts whatever is in
#backup-dir. If the GET lands after the type, the stored empty dir used to replace the
typed folder and the export was refused with "set a backup folder first".
"""
from urllib.parse import urlparse

from playwright.sync_api import expect


def _backup_get(response) -> bool:
    return response.request.method == "GET" and urlparse(response.url).path == "/backup"


def test_a_typed_backup_folder_survives_a_late_load(ui, tmp_path):
    dest = tmp_path / "late-load-backups"
    dest.mkdir()
    held = []

    def hold_get(route):
        if route.request.method == "GET" and urlparse(route.request.url).path == "/backup":
            held.append(route)
            return
        route.continue_()

    ui.route("**/backup", hold_get)
    ui.click("#start-settings")
    ui.wait_for_selector("#settings-pane", state="visible")
    for _ in range(80):
        if held:
            break
        ui.wait_for_timeout(50)
    assert held, "Settings never asked GET /backup"

    folder = str(dest)
    ui.locator("#backup-dir").fill(folder)
    daily = ui.locator("#backup-daily")
    daily_was = daily.is_checked()
    if daily_was:
        daily.uncheck()
    else:
        daily.check()

    with ui.expect_response(_backup_get):
        held[0].continue_()

    expect(ui.locator("#backup-dir")).to_have_value(folder)
    if daily_was:
        expect(daily).not_to_be_checked()
    else:
        expect(daily).to_be_checked()

    ui.click("#backup-export")
    expect(ui.locator("#backup-msg")).to_contain_text("wrote", timeout=15_000)
