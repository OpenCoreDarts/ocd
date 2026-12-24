"""WLED segments: the strip is auto-divided evenly by the number of segments posted."""
from dataclasses import dataclass, field
from typing import TypeVar

T = TypeVar("T")

# WLED 0.14's ESP32 segment cap (what a "0.14.0" device reports; ocd-wled posts 2+
# zones). The strip is also never cut into more segments than it has LEDs: a zero-length
# segment made length-based effects (wipe, scan, ...) raise on every frame.
MAX_SEGMENTS = 32


def max_segments(led_count: int) -> int:
    return max(1, min(MAX_SEGMENTS, led_count))


@dataclass
class Segment:
    """A WLED segment. `col` holds only validated colours (parse_color) - up to 3
    entries of [r, g, b] or [r, g, b, w], each 0-255."""
    stop: int  # exclusive end; no default - the strip length belongs to the shim
    id: int = 0
    start: int = 0
    on: bool = True
    fx: int = 0  # Effect ID
    sx: int = 128  # Speed
    ix: int = 128  # Intensity
    col: list[list[int]] = field(default_factory=lambda: [[255, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]])
    bri: int = 255  # per-segment brightness 0-255 (WLED); master bri still applies

    @property
    def length(self) -> int:
        return self.stop - self.start

    def rgb(self, idx: int = 0) -> tuple[int, int, int]:
        c = self.col[idx] if idx < len(self.col) else [0, 0, 0]
        return (c[0], c[1], c[2]) if len(c) >= 3 else (0, 0, 0)


def clamp_int(value: object, lo: int, hi: int, current: T) -> "int | T":
    """One rule for every number a client sends (JSON state, segments, /win): parse it as an
    int and clamp it into [lo, hi]; anything that is not a number keeps `current`. Malformed
    LAN input used to clamp on some fields and raise a 500 on others."""
    # bool is an int subclass; int(True) is 1, which a numeric field already accepted.
    if isinstance(value, bool):
        parsed = int(value)
    elif isinstance(value, (int, float, str)):
        try:
            parsed = int(value)
        except ValueError:
            return current
    else:
        return current
    return max(lo, min(hi, parsed))


def parse_color(value: object, current: T) -> "list[int] | T":
    """One rule for every colour a client sends (segment `col` entries, POST /json/live):
    [r, g, b] or [r, g, b, w] numbers, each clamped to 0-255 (length kept), or a hex
    string "RRGGBB" / "RRGGBBWW" (optional "#"), as WLED's JSON API accepts. Anything else
    returns `current`. Raw client values used to reach the effect arithmetic and pixel
    buffer - e.g. col ["FF0000"] became ('F', 'F', '0') and froze the loop."""
    if isinstance(value, (list, tuple)) and 3 <= len(value):
        chans: list[int] = []
        for channel in value[:4]:
            # A bool is not a colour channel (True would otherwise become 1).
            if isinstance(channel, bool):
                return current
            parsed = clamp_int(channel, 0, 255, None)
            if not isinstance(parsed, int):
                return current
            chans.append(parsed)
        return chans
    if isinstance(value, str):
        h = value[1:] if value.startswith("#") else value
        if len(h) in (6, 8):
            try:
                return [int(h[i:i + 2], 16) for i in range(0, len(h), 2)]
            except ValueError:
                return current
    return current


def as_on(value: object) -> bool:
    """WLED `on`: a bool, or anything else meaning on unless it is the string "off"."""
    return value if isinstance(value, bool) else value != "off"


def auto_segment_ranges(num_segments: int, led_count: int) -> list[tuple[int, int]]:
    """Calculate evenly divided segment ranges"""
    seg_size = led_count // num_segments
    ranges = []
    for i in range(num_segments):
        start = i * seg_size
        stop = start + seg_size if i < num_segments - 1 else led_count
        ranges.append((start, stop))
    return ranges
