"""Hardware-free import, LED count and brightness (ocd_wled.shim.driver)."""

import pytest

from ocd_wled.shim import api as m
from ocd_wled.shim import driver


def test_module_imports_without_hardware_or_signal_handlers():
    """Importing installs no signal handler (shutdown is uvicorn's -> lifespan)."""
    import signal
    assert not hasattr(m, "signal_handler")
    assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL


def test_led_count_is_per_instance(tmp_path, make_shim):
    a, b = make_shim(led_count=10), make_shim(led_count=60)
    assert (a.segments[0].stop, b.segments[0].stop) == (10, 60)
    b.set_state({"seg": [{}, {}, {}]})
    assert [(s.start, s.stop) for s in b.segments] == [(0, 20), (20, 40), (40, 60)]


def test_led_count_from_env(monkeypatch):
    monkeypatch.setenv("WLED_LED_COUNT", "138")
    assert m.led_count_from_env() == 138
    monkeypatch.delenv("WLED_LED_COUNT")
    assert m.led_count_from_env() == 158


def test_boot_bri_reports_effective_brightness(tmp_path, make_shim):
    assert make_shim(brightness=0.5).bri == 128            # env default only
    s = make_shim(presets={"config": {"brightness": 0.4}})
    assert s.pixels.brightness == 0.4 and s.bri == 102          # config wins, and is reported
    assert s.get_state()["bri"] == 102


@pytest.mark.parametrize("value,expected", [("0.5", 0.5), (0.4, 0.4), ("1", 1.0), (0, 0.0),
                                            ("80", 1.0), (-2, 0.0)])
def test_brightness_fraction_keeps_existing_meaning(value, expected, capsys):
    """0.0-1.0 values mean what they always did; out-of-range values clamp exactly as the
    SPI library already clamped them (80 was full brightness before too) - but loudly."""
    assert driver.brightness_fraction(value, "WLED_BRIGHTNESS") == expected
    warned = "WARNING" in capsys.readouterr().out
    assert warned == (not 0 <= float(value) <= 1)


def test_spi_encoding_of_a_known_pixel_list():
    """1 is SPI 110, 0 is 100, MSB first, three bytes per colour byte, GRB on the wire."""
    assert driver.encode_byte(0x00) == bytes.fromhex("924924")
    assert driver.encode_byte(0xFF) == bytes.fromhex("db6db6")
    assert driver.encode_byte(0x80) == bytes.fromhex("d24924")
    wire = driver.encode_pixels([(255, 0, 0)], brightness=1.0)
    assert wire[:9] == bytes.fromhex("924924db6db6924924")
    assert wire[9:] == b"\x00" * driver.LATCH_BYTES
    dim = driver.encode_pixels([(255, 0, 0)], brightness=0.0)
    assert dim[:9] == driver.encode_byte(0) * 3


def test_show_scales_on_the_wire_and_reads_stay_full():
    class _Spi:
        def __init__(self):
            self.chunks = []

        def writebytes2(self, data):
            self.chunks.append(bytes(data))

    spi = _Spi()
    px = driver.SpiPixels(spi, 1, brightness=0.0)
    px[0] = (255, 0, 0)
    px.show()
    assert px[0] == (255, 0, 0)
    assert spi.chunks[0][:9] == driver.encode_byte(0) * 3


def test_env_and_config_brightness(tmp_path, monkeypatch, make_shim):
    monkeypatch.setenv("WLED_BRIGHTNESS", "0.5")
    assert driver.brightness_from_env() == 0.5
    s = make_shim(presets={"config": {"brightness": 0.4}})
    assert s.pixels.brightness == 0.4 and s.bri == 102
    s = make_shim(presets={"config": {"brightness": 80}})
    assert s.pixels.brightness == 1.0 and s.bri == 255
