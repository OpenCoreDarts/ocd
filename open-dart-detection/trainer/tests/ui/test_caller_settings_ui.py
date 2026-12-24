"""Caller controls on the board settings pane.

Drive ids and visible text only. Settings open from the leaderboard gear:
the start screen has no #settings.
"""
import json
from urllib.parse import urlparse

from playwright.sync_api import expect


def _origin(page) -> str:
    u = urlparse(page.url)
    return "%s://%s" % (u.scheme, u.netloc)


def _settings_post(response) -> bool:
    return response.request.method == "POST" and urlparse(response.url).path == "/caller/settings"


def _settings_get(response) -> bool:
    return response.request.method == "GET" and urlparse(response.url).path == "/caller/settings"


def _open(page):
    # From the start screen's Settings button (the Group tab's ⚙ opens a player's Player ID
    # screen); Settings closes back to the start screen.
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    # The GET is what fills the controls. Wait for it, then for the status it paints.
    with page.expect_response(_settings_get):
        page.click("#start-settings")
    expect(page.locator("#settings-pane")).to_be_visible()
    expect(page.locator("#caller-status")).not_to_be_empty()


def test_caller_mode_posts_and_survives_reload(ui):
    _open(ui)
    expect(ui.locator("#caller-mode")).to_have_value("off")
    with ui.expect_response(_settings_post) as posted:
        ui.select_option("#caller-mode", "tablet")
    resp = posted.value
    assert resp.ok, resp.text()
    assert resp.request.post_data_json == {"mode": "tablet"}
    ui.click("#settings-close")
    expect(ui.locator("#settings-pane")).to_be_hidden()

    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible", timeout=10_000)
    _open(ui)
    expect(ui.locator("#caller-mode")).to_have_value("tablet")
    got = ui.request.get(_origin(ui) + "/caller/settings")
    assert got.ok, got.text()
    assert got.json()["mode"] == "tablet"


def test_both_shows_the_echo_line_and_anything_else_hides_it(ui):
    _open(ui)
    echo = ui.locator("#caller-echo")
    expect(echo).to_be_hidden()
    with ui.expect_response(_settings_post) as posted:
        ui.select_option("#caller-mode", "both")
    assert posted.value.ok, posted.value.text()
    expect(echo).to_be_visible()
    expect(echo).to_have_text("Both: two speakers in one room echo")
    ui.click("#settings-close")
    _open(ui)
    expect(ui.locator("#caller-mode")).to_have_value("both")
    expect(ui.locator("#caller-echo")).to_be_visible()
    expect(ui.locator("#caller-echo")).to_have_text("Both: two speakers in one room echo")
    ui.select_option("#caller-mode", "tablet")
    expect(ui.locator("#caller-echo")).to_be_hidden()


def test_root_shows_the_422_and_is_not_saved(ui):
    _open(ui)
    box = ui.locator("#caller-pi-user")
    box.fill("root")
    box.dispatch_event("change")
    # The repaint puts the board's value back. The 422 text has to still be there.
    expect(box).to_have_value("")
    expect(ui.locator("#caller-msg")).to_have_text("That user cannot run the speaker")
    ui.click("#settings-close")
    _open(ui)
    expect(ui.locator("#caller-pi-user")).to_have_value("")
    expect(ui.locator("#caller-msg")).to_have_text("That user cannot run the speaker")


def test_status_says_voice_not_installed_when_the_pack_is_absent(ui):
    _open(ui)
    expect(ui.locator("#caller-status")).to_have_text("Voice not installed")


def test_status_names_the_sink_once_a_voice_and_a_speaker_exist(ui, tmp_path, monkeypatch):
    voice = tmp_path / "voice"
    voice.mkdir()
    (voice / "0.wav").write_bytes(b"0")
    monkeypatch.setenv("DT_VOICE_DIR", str(voice))
    _open(ui)
    expect(ui.locator("#caller-status")).to_have_text("Caller off")
    with ui.expect_response(_settings_get):
        ui.select_option("#caller-mode", "pi")
    expect(ui.locator("#caller-status")).to_have_text("No speaker found on the board")
    origin = _origin(ui)
    posted = ui.request.post(
        origin + "/caller/pi-status",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"running": True, "sink": "bluez_output.speaker", "error": None}),
    )
    assert posted.status == 204, posted.text()
    ui.click("#settings-close")
    _open(ui)
    expect(ui.locator("#caller-status")).to_have_text("bluez_output.speaker")


def test_tablet_mode_never_talks_about_the_pi_speaker(ui, tmp_path, monkeypatch):
    """Tablet mode said "No speaker found on the board" while the tablet
    called fine — the Pi's speaker is not part of Tablet mode."""
    voice = tmp_path / "voice"
    voice.mkdir()
    (voice / "0.wav").write_bytes(b"0")
    monkeypatch.setenv("DT_VOICE_DIR", str(voice))
    _open(ui)
    with ui.expect_response(_settings_get):
        ui.select_option("#caller-mode", "tablet")
    expect(ui.locator("#caller-status")).to_have_text("Calls play on this tablet")


def _two_voices(tmp_path, monkeypatch, keys=("ljspeech", "thorsten")):
    monkeypatch.delenv("DT_VOICE_DIR", raising=False)
    monkeypatch.setenv("DT_VOICES_DIR", str(tmp_path / "voices"))
    for key in keys:
        d = tmp_path / "voices" / key
        d.mkdir(parents=True)
        (d / "0.wav").write_bytes(b"0")


def test_the_voice_choice_shows_with_two_voices_and_is_saved(ui, tmp_path, monkeypatch):
    """A board with two voices offers the choice, and it survives a reload."""
    _two_voices(tmp_path, monkeypatch)
    _open(ui)
    expect(ui.locator("#caller-voice-row")).to_be_visible()
    expect(ui.locator("#caller-voice option")).to_have_text(["LJSpeech", "Thorsten"])
    expect(ui.locator("#caller-voice")).to_have_value("ljspeech")
    with ui.expect_response(_settings_post) as posted:
        ui.select_option("#caller-voice", "thorsten")
    assert posted.value.ok and posted.value.request.post_data_json == {"voice": "thorsten"}
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible", timeout=10_000)
    _open(ui)
    expect(ui.locator("#caller-voice")).to_have_value("thorsten")


def test_a_synthetic_voice_is_named_so_and_shows_its_line(ui, tmp_path, monkeypatch):
    """An AI voice reads "… (AI)" in the choice and, when chosen, its pack's line under it;
    a recorded voice shows no line."""
    import json
    _two_voices(tmp_path, monkeypatch, keys=("ljspeech", "vd-british-mc-1"))
    (tmp_path / "voices" / "vd-british-mc-1" / "pack.json").write_text(json.dumps({
        "format": 2, "display_name": "British MC 1", "ai_generated": True, "ext": "mp3",
        "ai_label": "AI voice (synthetic, <b>Qwen3-TTS</b>)"}))
    _open(ui)
    expect(ui.locator("#caller-voice option")).to_have_text(["LJSpeech", "British MC 1 (AI)"])
    expect(ui.locator("#caller-voice-ai")).to_be_hidden()
    with ui.expect_response(_settings_post):
        ui.select_option("#caller-voice", "vd-british-mc-1")
    expect(ui.locator("#caller-voice-ai")).to_be_visible()
    # the pack's text is text, never markup
    expect(ui.locator("#caller-voice-ai")).to_have_text("AI voice (synthetic, <b>Qwen3-TTS</b>)")
    assert ui.locator("#caller-voice-ai b").count() == 0


def test_one_voice_offers_no_choice(ui, tmp_path, monkeypatch):
    """With one voice installed there is nothing to choose."""
    _two_voices(tmp_path, monkeypatch, keys=("ljspeech",))
    _open(ui)
    expect(ui.locator("#caller-status")).to_have_text("Caller off")
    expect(ui.locator("#caller-voice-row")).to_be_hidden()
