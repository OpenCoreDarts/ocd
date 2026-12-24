"""Hardware configuration and the SPI strip.

WS2812 on the Pi's SPI (GPIO10 / Pin 19, /dev/spidev0.0). spidev is imported when
the strip is opened, not at module import, so the shim imports - and is tested -
on a host with no SPI device.

Each data bit is three SPI bits at 2.4 MHz (one WS2812 bit time): 1 is 110, 0 is
100. Eight symbols are 24 bits, three bytes. Wire order is GRB. A run of zero
bytes after the pixels is the reset gap. Brightness is applied only while
encoding for the wire; a read returns the colour that was written, so effect
tests stay on the colour buffer.
"""
import os
from typing import Protocol, Sequence

SPI_HZ = 2_400_000
# 120 zero bytes is 960 SPI bits, 400 µs at 2.4 MHz, above the WS2812 reset.
LATCH_BYTES = 120
_WRITE_CHUNK = 4096


class PixelBuffer(Protocol):
    """What the shim uses of the strip (tests pass a list-backed fake)."""
    brightness: float

    def __getitem__(self, i: int) -> tuple[int, int, int]: ...
    def __setitem__(self, i: int, rgb: tuple[int, int, int]) -> None: ...
    def __len__(self) -> int: ...
    def fill(self, rgb: tuple[int, int, int]) -> None: ...
    def show(self) -> None: ...


# WLED_LED_COUNT is what find_led_count writes into /etc/ocd-wled-shim.conf.
DEFAULT_LED_COUNT = 158
DEFAULT_BRIGHTNESS = 0.5  # 0.0-1.0; presets.json config.brightness overrides it
DEFAULT_PORT = 80
DEFAULT_BIND = "127.0.0.1"


def brightness_fraction(value, source: str) -> float:
    """A 0.0-1.0 brightness from env/config. Out-of-range values are clamped exactly as
    the previous library already clamped them (so WLED_BRIGHTNESS=80 still means full, as it
    always did), but now with a warning: 80 was almost certainly meant on WLED's 0-255
    scale, which this setting is not."""
    b = float(value)
    if not 0.0 <= b <= 1.0:
        clamped = min(max(b, 0.0), 1.0)
        hint = f" For bri {b:g}/255 write {round(b / 255, 2)}." if 1.0 < b <= 255 else ""
        print(f"WARNING: {source}={value} is outside 0.0-1.0 (it is a fraction, not WLED's "
              f"0-255 bri); using {clamped}.{hint}")
        return clamped
    return b


def led_count_from_env() -> int:
    return int(os.environ.get("WLED_LED_COUNT", DEFAULT_LED_COUNT))


def brightness_from_env() -> float:
    return brightness_fraction(os.environ.get("WLED_BRIGHTNESS", DEFAULT_BRIGHTNESS), "WLED_BRIGHTNESS")


def port_from_env() -> int:
    return int(os.environ.get("WLED_PORT", DEFAULT_PORT))


def bind_from_env() -> str:
    """Address HTTP and DDP listen on. Loopback by default: the bridge and
    darts-wled reach the shim on localhost. Set WLED_BIND=0.0.0.0 to open it
    to the LAN for a real WLED app."""
    raw = os.environ.get("WLED_BIND", DEFAULT_BIND).strip()
    return raw or DEFAULT_BIND


def encode_byte(value: int) -> bytes:
    """One colour byte as three SPI bytes. MSB first; 1 -> 110, 0 -> 100."""
    byte = int(value) & 0xFF
    packed = 0
    for shift in range(7, -1, -1):
        symbol = 0b110 if (byte >> shift) & 1 else 0b100
        packed = (packed << 3) | symbol
    return packed.to_bytes(3, "big")


def _scale(channel: int, brightness: float) -> int:
    return int(channel * brightness) & 0xFF


def encode_pixels(pixels: Sequence[tuple[int, int, int]], brightness: float) -> bytes:
    """GRB wire bytes for these pixels, then the reset gap. `brightness` scales channels here."""
    out = bytearray()
    for red, green, blue in pixels:
        out += encode_byte(_scale(green, brightness))
        out += encode_byte(_scale(red, brightness))
        out += encode_byte(_scale(blue, brightness))
    out += b"\x00" * LATCH_BYTES
    return bytes(out)


class SpiPixels:
    """A PixelBuffer over an open spidev device. Reads are the colours that were written."""

    def __init__(self, spi, n: int, brightness: float = 1.0):
        self._spi = spi
        self.n = n
        self.brightness = brightness
        self.buf = [(0, 0, 0)] * n

    def __len__(self) -> int:
        return self.n

    def __getitem__(self, i: int) -> tuple[int, int, int]:
        return self.buf[i]

    def __setitem__(self, i: int, rgb: tuple[int, int, int]) -> None:
        self.buf[i] = (int(rgb[0]), int(rgb[1]), int(rgb[2]))

    def fill(self, rgb: tuple[int, int, int]) -> None:
        colour = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
        self.buf = [colour] * self.n

    def show(self) -> None:
        payload = encode_pixels(self.buf, self.brightness)
        write2 = getattr(self._spi, "writebytes2", None)
        if write2 is not None:
            write2(payload)
            return
        for start in range(0, len(payload), _WRITE_CHUNK):
            self._spi.writebytes(list(payload[start:start + _WRITE_CHUNK]))


def open_spi_pixels(led_count: int, brightness: float) -> PixelBuffer:
    """Open /dev/spidev0.0. spidev is imported here so a host without it can still import the package."""
    import spidev
    spi = spidev.SpiDev()
    spi.open(0, 0)
    spi.max_speed_hz = SPI_HZ
    spi.mode = 0
    return SpiPixels(spi, led_count, brightness)
