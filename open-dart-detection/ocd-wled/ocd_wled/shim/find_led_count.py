#!/usr/bin/env python3
"""
find_led_count.py - Find actual LED count via visual observation

Usage:
    sudo python3 -m ocd_wled.shim.find_led_count

Uses direct SPI control with color bands to quickly find your LED count.
Must run as root on Raspberry Pi 5.

Phases: 1) rough range (two red/blue splits), 2) three-colour bands until at most
PHASE3_LEDS candidates remain, 3) one colour per candidate LED, then a confirm loop and
the optional write of WLED_LED_COUNT into /etc/ocd-wled-shim.conf.
"""

import os
import shutil
import subprocess
import sys
from typing import Callable, Optional

RGB = tuple[int, int, int]

# Buffer size - large enough for most strips but not too large
BUFFER_SIZE = 200
# Phase 3 can tell apart this many LEDs, so phase 2 narrows the range to at most this
PHASE3_LEDS = 5

RED: RGB = (255, 0, 0)
YELLOW: RGB = (255, 255, 0)
GREEN: RGB = (0, 255, 0)
BLUE: RGB = (0, 0, 255)
PURPLE: RGB = (128, 0, 128)
DIM_WHITE: RGB = (10, 10, 10)
OFF: RGB = (0, 0, 0)

CONF_PATH = "/etc/ocd-wled-shim.conf"
_SHIM_UNIT = "ocd-wled-shim"
_DARTS_WLED = "darts-wled"
SYSTEMCTL_TIMEOUT_S = 60


class Strip:
    """The SPI strip, BUFFER_SIZE pixels long (longer than any strip we expect)."""

    def __init__(self, pixels):
        self.pixels = pixels

    @classmethod
    def open(cls) -> "Strip":
        # Imported here, not at module import: importing this file must work on a machine
        # without spidev; only running it needs the SPI device.
        from .driver import open_spi_pixels
        print("Initializing SPI LED control...")
        return cls(open_spi_pixels(BUFFER_SIZE, 0.5))

    def clear(self) -> None:
        self.pixels.fill(OFF)
        self.pixels.show()

    def show_two_colors(self, split_point: int, color1: RGB, color2: RGB) -> None:
        """Show color1 from 0 to split_point, color2 after"""
        px = self.pixels
        px.fill(OFF)
        for i in range(split_point):
            px[i] = color1
        for i in range(split_point, BUFFER_SIZE):
            px[i] = color2
        px.show()

    def show_three_bands(self, start: int, band_size: int, end: int) -> None:
        """Show RED/GREEN/BLUE bands of band_size from start; BLUE runs on to end, so the
        remainder of an uneven split is lit too (it used to stay dark)"""
        px = self.pixels
        px.fill(OFF)
        for i in range(start):
            px[i] = DIM_WHITE
        for i in range(start, start + band_size):
            px[i] = RED
        for i in range(start + band_size, start + 2 * band_size):
            px[i] = GREEN
        for i in range(start + 2 * band_size, min(end, BUFFER_SIZE)):
            px[i] = BLUE
        px.show()

    def show_individual(self, start: int) -> None:
        """Show PHASE3_LEDS individually colored LEDs starting at start"""
        px = self.pixels
        px.fill(OFF)
        for i in range(start):
            px[i] = DIM_WHITE
        for i, c in enumerate(PHASE3_COLORS):
            if start + i < BUFFER_SIZE:
                px[start + i] = c
        px.show()

    def confirm_count(self, count: int) -> None:
        """Light exactly count LEDs with last one bright white"""
        count = max(0, min(count, BUFFER_SIZE))
        px = self.pixels
        px.fill(OFF)
        for i in range(count - 1):
            px[i] = (0, 30, 0)
        if count > 0:
            px[count - 1] = (255, 255, 255)
        px.show()

    def celebrate(self, count: int) -> None:
        """All LEDs solid orange"""
        px = self.pixels
        px.fill(OFF)
        for i in range(min(count, BUFFER_SIZE)):
            px[i] = (255, 140, 0)
        px.show()


PHASE3_COLORS: list[RGB] = [RED, YELLOW, GREEN, BLUE, PURPLE]
PHASE3_ANSWERS = {"red": 0, "r": 0, "1": 0,
                  "yellow": 1, "y": 1, "2": 1,
                  "green": 2, "g": 2, "3": 2,
                  "blue": 3, "b": 3, "4": 3,
                  "purple": 4, "p": 4, "5": 4}


def _systemctl(*args: str, check: bool) -> subprocess.CompletedProcess:
    """systemctl by absolute path (resolved once per call via PATH lookup), with a timeout."""
    exe = shutil.which("systemctl")
    if exe is None:
        raise FileNotFoundError("systemctl not found - is this a systemd host?")
    return subprocess.run([exe, *args], check=check, timeout=SYSTEMCTL_TIMEOUT_S,
                          stderr=None if check else subprocess.DEVNULL)


def stop_services() -> bool:
    """Stop the shim and darts-wled so they release SPI."""
    try:
        _systemctl("stop", _SHIM_UNIT, _DARTS_WLED, check=False)
        return True
    except (OSError, subprocess.SubprocessError) as e:
        print(f"Could not stop {_SHIM_UNIT}/{_DARTS_WLED} ({e}); "
              "they may fight this tool for the strip")
        return False


def _write_led_count(count: int) -> None:
    """Replace or add WLED_LED_COUNT in the shim config. Other lines stay."""
    path = CONF_PATH
    try:
        with open(path) as f:
            raw = f.read()
    except FileNotFoundError:
        raw = ""
    lines = raw.splitlines(keepends=True)
    out = []
    found = False
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith("WLED_LED_COUNT="):
            ending = "\n" if line.endswith("\n") else ""
            out.append(f"WLED_LED_COUNT={count}{ending}")
            found = True
        else:
            out.append(line)
    if not found:
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
        out.append(f"WLED_LED_COUNT={count}\n")
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.writelines(out)
    os.replace(tmp, path)


def _unit_exists(name: str) -> bool:
    try:
        result = _systemctl("cat", name, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def apply_config(count: int) -> bool:
    """Write WLED_LED_COUNT into the shim config and restart the shim.

    darts-wled is restarted only when that unit exists. A missing unit is not
    an error: the EnvironmentFile the unit already reads would override a
    systemd drop-in.
    """
    try:
        _write_led_count(count)
        _systemctl("restart", _SHIM_UNIT, check=True)
        if _unit_exists(_DARTS_WLED):
            _systemctl("restart", _DARTS_WLED, check=False)
        return True
    except (OSError, subprocess.SubprocessError) as e:
        print(f"Error applying config: {e}")
        return False


def _heading(title: str) -> None:
    print()
    print(title)
    print("-" * 40)


def phase1_range(strip: Strip, ask: Callable[[str], str]) -> tuple[int, int]:
    """Two red/blue splits -> the [low, high) range the last LED is in."""
    _heading("PHASE 1: Finding range")
    strip.show_two_colors(100, RED, BLUE)
    print("\nRED = 0-99, BLUE = 100+")
    if ask("Is the END red or blue? (r/b): ").strip().lower() == 'r':
        low, high = 0, 100
    else:
        strip.show_two_colors(150, RED, BLUE)
        print("\nRED = 0-149, BLUE = 150+")
        if ask("Is the END red or blue? (r/b): ").strip().lower() == 'r':
            low, high = 100, 150
        else:
            low, high = 150, 200
    print(f"  → Range: {low}-{high}")
    return low, high


def phase2_narrow(strip: Strip, ask: Callable[[str], str], low: int, high: int) -> tuple[int, int]:
    """Three-colour bands until phase 3 can name the exact LED (it shows PHASE3_LEDS).
    This used to stop at 15, leaving up to 10 candidates phase 3 could not show."""
    _heading("PHASE 2: Narrowing down")
    while high - low > PHASE3_LEDS:
        band_size = (high - low) // 3
        strip.show_three_bands(low, band_size, high)

        print(f"\nRED={low}-{low+band_size-1}, GREEN={low+band_size}-{low+2*band_size-1}, BLUE={low+2*band_size}-{high-1}")
        print("What color is at the END?")
        print("  1. RED    2. GREEN    3. BLUE")
        choice = ask("Choice (1-3): ").strip()

        if choice == "1":
            high = low + band_size
        elif choice == "2":
            low = low + band_size
            high = low + band_size
        elif choice == "3":
            low = low + 2 * band_size
        else:
            print("Invalid, try again")
            continue

        print(f"  → Range: {low}-{high}")
    return low, high


def phase3_exact(strip: Strip, ask: Callable[[str], str], low: int) -> int:
    """One colour per candidate LED -> the LED count."""
    _heading("PHASE 3: Exact LED")
    strip.show_individual(low)
    print(f"\nRED={low}, YELLOW={low+1}, GREEN={low+2}, BLUE={low+3}, PURPLE={low+4}")
    prompt = "What color is the LAST LED? (red/yellow/green/blue/purple): "
    choice = ask(prompt).strip().lower()
    while choice not in PHASE3_ANSWERS:
        print("Invalid, try again")
        choice = ask(prompt).strip().lower()
    return low + PHASE3_ANSWERS[choice] + 1


def _adjusted(led_count: int, adj: str) -> int:
    """'+' / '-' / a count / a signed delta; anything else keeps the count (and says so)."""
    if adj == '+':
        return led_count + 1
    if adj == '-':
        return led_count - 1
    if adj.isdigit():
        return int(adj)
    try:
        return led_count + int(adj)
    except ValueError:
        print(f"Not understood: {adj!r} - use +, -, a number, or e.g. -3")
        return led_count


def confirm(strip: Strip, ask: Callable[[str], str], led_count: int) -> int:
    """Light the count with a white last LED until the user agrees."""
    _heading("CONFIRMING...")
    strip.confirm_count(led_count)
    print(f"\nTesting {led_count} LEDs - the LAST should be bright WHITE.")
    response = ask("Is the last LED bright white? (y/n): ").strip().lower()
    while response != 'y':
        adj = ask("More or fewer LEDs? (+/- or number to set directly): ").strip()
        led_count = max(1, min(_adjusted(led_count, adj), BUFFER_SIZE))
        strip.confirm_count(led_count)
        print(f"Testing {led_count} LEDs")
        response = ask("Is the last LED bright white? (y/n): ").strip().lower()
    return led_count


def offer_apply(ask: Callable[[str], str], led_count: int) -> None:
    """Write WLED_LED_COUNT into the shim config (or print how to)."""
    response = ask(f"Apply this to {_SHIM_UNIT} service? (y/n): ").strip().lower()
    if response == 'y':
        if apply_config(led_count):
            print()
            print("Configuration applied!")
            print(f"  - Wrote WLED_LED_COUNT={led_count} to {CONF_PATH}")
            print(f"  - Restarted {_SHIM_UNIT}")
            print()
            return
        print()
        print("Failed to apply. Run manually:")
    else:
        print()
        print(f"To apply later, set WLED_LED_COUNT in {CONF_PATH}:")
    print(f"  WLED_LED_COUNT={led_count}")
    print(f"  sudo systemctl restart {_SHIM_UNIT}")
    print()


def main(strip: Optional[Strip] = None, ask: Callable[[str], str] = input,
         opened: Optional[list] = None) -> int:
    """The interactive run; returns the LED count. `strip` and `ask` are for tests; the
    strip is opened only after the services are stopped, and appended to `opened` so the
    caller can blank it on Ctrl-C."""
    print("=" * 60)
    print("LED COUNT FINDER")
    print("=" * 60)
    print()
    print("This utility finds your exact LED count using color bands.")
    print("Look at the END of your strip and report what color you see.")
    print(f"This tool can measure at most {BUFFER_SIZE} LEDs.")
    print()

    print(f"Stopping {_SHIM_UNIT} and {_DARTS_WLED} services...")
    stop_services()

    strip = strip or Strip.open()
    if opened is not None:
        opened.append(strip)
    ask("Press Enter to start...")

    low, high = phase1_range(strip, ask)
    low, high = phase2_narrow(strip, ask, low, high)
    led_count = confirm(strip, ask, phase3_exact(strip, ask, low))

    strip.celebrate(led_count)
    print()
    print("=" * 60)
    print(f"YOUR LED COUNT: {led_count}")
    print("=" * 60)
    print()

    offer_apply(ask, led_count)
    return led_count


def cli() -> int:
    """Command-line entry: the exit code."""
    try:    # preflight, before main() stops the shim and darts-wled
        import spidev  # noqa: F401
    except ImportError:
        print("Error: python3-spidev is not installed")
        print("Install: sudo apt install python3-spidev")
        return 1
    opened: list = []
    try:
        main(opened=opened)
    except KeyboardInterrupt:
        print("\n\nCancelled.")
        for strip in opened:
            strip.clear()
    return 0


if __name__ == "__main__":
    sys.exit(cli())
