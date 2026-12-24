"""find_led_count.py driven end to end by a simulated person who can only see the strip.

The 'person' answers every prompt from what the LED at index truth-1 (the last LED of
a strip of `truth` LEDs) shows in the fake pixel buffer - nothing else."""
import os
import pathlib
import subprocess
import sys

import pytest


class _Seen:
    """The buffer Strip.open gets when the SPI opener is patched."""

    def __init__(self, n, brightness=1.0):
        self.n = n
        self.brightness = brightness
        self.buf = [(0, 0, 0)] * n
        self.show_count = 0

    def __len__(self):
        return self.n

    def __getitem__(self, i):
        return self.buf[i]

    def __setitem__(self, i, v):
        self.buf[i] = tuple(v)

    def fill(self, v):
        self.buf = [tuple(v)] * self.n

    def show(self):
        self.show_count += 1

NAMES = {(255, 0, 0): "red", (255, 255, 0): "yellow", (0, 255, 0): "green",
         (0, 0, 255): "blue", (128, 0, 128): "purple"}


@pytest.fixture
def flc(monkeypatch):
    from ocd_wled.shim import find_led_count as mod
    monkeypatch.setattr(mod, "stop_services", lambda: True)
    monkeypatch.setattr(mod, "apply_config", lambda n: pytest.fail("must not apply"))
    monkeypatch.setattr(
        "ocd_wled.shim.driver.open_spi_pixels",
        lambda led_count, brightness: _Seen(led_count, brightness),
    )
    return mod


def person(strip, truth, bad_first_phase3=False):
    asked = {"phase3": 0, "adjust": 0}

    def answer(prompt=""):
        last = strip.pixels.buf[truth - 1]
        if prompt.startswith("Press Enter"):
            return ""
        if "red or blue" in prompt:
            return {(255, 0, 0): "r", (0, 0, 255): "b"}[last]
        if prompt.startswith("Choice (1-3)"):
            return {(255, 0, 0): "1", (0, 255, 0): "2", (0, 0, 255): "3"}[last]
        if "LAST LED" in prompt:
            asked["phase3"] += 1
            if bad_first_phase3 and asked["phase3"] == 1:
                return "orange"
            return NAMES[last]
        if "bright white" in prompt:
            return "y" if last == (255, 255, 255) else "n"
        if prompt.startswith("More or fewer"):
            asked["adjust"] += 1
            return "+" if strip.pixels.buf[truth - 1] == (0, 0, 0) else "-"
        if prompt.startswith("Apply"):
            return "n"
        pytest.fail(f"unexpected prompt {prompt!r}")
    return answer, asked


@pytest.mark.parametrize("truth", range(1, 201))
def test_finds_every_strip_length_without_correction(flc, truth):
    strip = flc.Strip.open()
    answer, asked = person(strip, truth)
    assert flc.main(strip, ask=answer) == truth
    assert asked["adjust"] == 0          # phase 3 named the exact LED: no manual fixing


def test_invalid_phase3_answer_reprompts(flc):
    strip = flc.Strip.open()
    answer, asked = person(strip, 137, bad_first_phase3=True)
    assert flc.main(strip, ask=answer) == 137 and asked["phase3"] == 2


def test_main_opens_the_strip_only_after_stopping_the_services(flc, monkeypatch):
    order = []
    monkeypatch.setattr(flc, "stop_services", lambda: order.append("stop"))
    real_open = flc.Strip.open
    monkeypatch.setattr(flc.Strip, "open", classmethod(lambda cls: (order.append("open"), real_open())[1]))
    opened = []
    with pytest.raises(KeyboardInterrupt):
        def interrupt(prompt=""):
            raise KeyboardInterrupt
        flc.main(ask=interrupt, opened=opened)
    assert order == ["stop", "open"] and len(opened) == 1


def test_counts_are_clamped_to_the_buffer(flc):
    strip = flc.Strip.open()
    strip.confirm_count(500)
    assert strip.pixels.buf[flc.BUFFER_SIZE - 1] == (255, 255, 255)
    strip.celebrate(500)
    assert strip.pixels.buf[-1] == (255, 140, 0)


def test_unparseable_adjustment_says_so_and_keeps_the_count(flc, capsys):
    assert flc._adjusted(120, "lots") == 120
    assert "Not understood" in capsys.readouterr().out
    assert (flc._adjusted(120, "+"), flc._adjusted(120, "-3"), flc._adjusted(120, "97")) == (121, 117, 97)


def test_systemctl_by_absolute_path_with_a_timeout(flc, monkeypatch):
    monkeypatch.undo()                                           # the real stop_services
    calls = []
    monkeypatch.setattr(flc.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(flc.subprocess, "run", lambda argv, **kw: calls.append((argv, kw)))
    flc._systemctl("daemon-reload", check=True)
    argv, kw = calls[0]
    assert argv == ["/usr/bin/systemctl", "daemon-reload"] and kw["timeout"] == flc.SYSTEMCTL_TIMEOUT_S
    monkeypatch.setattr(flc.shutil, "which", lambda name: None)
    assert flc.stop_services() is False                          # no systemctl: said, not raised


def test_apply_config_writes_the_conffile_and_keeps_other_lines(flc, monkeypatch, tmp_path):
    monkeypatch.undo()
    conf = tmp_path / "ocd-wled-shim.conf"
    conf.write_text("# keep me\nWLED_LED_COUNT=158\nWLED_BRIGHTNESS=0.5\n")
    monkeypatch.setattr(flc, "CONF_PATH", str(conf))
    calls = []

    def fake_systemctl(*args, check):
        calls.append(args)
        class R:
            returncode = 0
        if args[:1] == ("cat",):
            R.returncode = 1
        return R()

    monkeypatch.setattr(flc, "_systemctl", fake_systemctl)
    assert flc.apply_config(120) is True
    text = conf.read_text()
    assert "WLED_LED_COUNT=120" in text
    assert "WLED_BRIGHTNESS=0.5" in text
    assert "# keep me" in text
    assert "WLED_LED_COUNT=158" not in text
    assert ("restart", "ocd-wled-shim") in calls
    assert ("restart", "darts-wled") not in calls
    assert not hasattr(flc, "OVERRIDE_DIR") or not (tmp_path / "override.conf").exists()


def test_apply_config_restarts_darts_wled_only_when_the_unit_exists(flc, monkeypatch, tmp_path):
    monkeypatch.undo()
    conf = tmp_path / "ocd-wled-shim.conf"
    conf.write_text("WLED_LED_COUNT=158\n")
    monkeypatch.setattr(flc, "CONF_PATH", str(conf))
    calls = []

    def fake_systemctl(*args, check):
        calls.append((args, check))
        class R:
            returncode = 0
        return R()

    monkeypatch.setattr(flc, "_systemctl", fake_systemctl)
    assert flc.apply_config(90) is True
    restarted = [args for args, _check in calls if args[:1] == ("restart",)]
    assert ("restart", "ocd-wled-shim") in restarted
    assert ("restart", "darts-wled") in restarted


def test_apply_config_reports_a_hung_systemctl(flc, monkeypatch, tmp_path, capsys):
    import subprocess
    monkeypatch.undo()                                           # the real apply_config
    conf = tmp_path / "ocd-wled-shim.conf"
    conf.write_text("WLED_LED_COUNT=158\nWLED_PORT=80\n")
    monkeypatch.setattr(flc, "CONF_PATH", str(conf))

    def hang(*a, **k):
        raise subprocess.TimeoutExpired("systemctl", 60)
    monkeypatch.setattr(flc, "_systemctl", hang)
    assert flc.apply_config(120) is False and "Error applying config" in capsys.readouterr().out
    assert "WLED_LED_COUNT=120" in conf.read_text()
    assert "WLED_PORT=80" in conf.read_text()


def test_main_says_the_measurable_count_is_capped(flc, capsys):
    strip = flc.Strip.open()
    answer, _asked = person(strip, 12)
    flc.main(strip, ask=answer)
    out = capsys.readouterr().out
    assert str(flc.BUFFER_SIZE) in out
    assert "at most" in out.lower() or "cannot measure" in out.lower() or "caps" in out.lower()


def test_imports_without_spidev_and_exits_before_stopping_services(tmp_path):
    """Importing must succeed with no SPI library. Running exits before it stops a service
    when spidev cannot be imported. A stub on PYTHONPATH stands in for a missing package,
    including on a host that has the real one."""
    root = str(pathlib.Path(__file__).resolve().parents[2])
    stub = tmp_path / "nostripes"
    stub.mkdir()
    (stub / "spidev.py").write_text("raise ImportError('spidev missing')\n")
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": root, "HOME": str(tmp_path)}
    imp = subprocess.run(
        [sys.executable, "-c", "import ocd_wled.shim.find_led_count; print('ok')"],
        capture_output=True, text=True, timeout=60, env=env)
    assert imp.returncode == 0 and imp.stdout.strip() == "ok", imp.stderr
    env["PYTHONPATH"] = str(stub) + os.pathsep + root
    run = subprocess.run(
        [sys.executable, "-m", "ocd_wled.shim.find_led_count"],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, env=env)
    assert run.returncode == 1 and "spidev" in run.stdout
    assert "Stopping" not in run.stdout
