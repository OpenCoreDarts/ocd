"""The 102 WLED effects - one render function per effect id (EFFECTS)."""
import math
import random
from typing import Any, Callable

from .segments import Segment

RGB = tuple[int, int, int]
# fn(px, seg, ss, frame, cols) - see the contract above the effect bodies
Effect = Callable[[Any, Segment, dict[str, Any], int, tuple[RGB, RGB, RGB]], None]

# WLED Effect List - index = effect ID (WLED API compatible)
# All 102 effects (0-101) are fully implemented
WLED_EFFECT_LIST = [
    "solid",             # 0
    "blink",             # 1
    "breathe",           # 2
    "wipe",              # 3
    "wipe random",       # 4 - rainbow for darts-wled
    "random colors",     # 5 - rainbow for darts-wled
    "sweep",             # 6
    "dynamic",           # 7
    "colorloop",         # 8
    "rainbow",           # 9
    "scan",              # 10
    "scan dual",         # 11
    "fade",              # 12
    "theater",           # 13
    "theater rainbow",   # 14
    "running",           # 15
    "saw",               # 16
    "twinkle",           # 17
    "dissolve",          # 18
    "dissolve rnd",      # 19
    "sparkle",           # 20
    "sparkle dark",      # 21
    "sparkle+",          # 22
    "strobe",            # 23
    "strobe rainbow",    # 24
    "strobe mega",       # 25
    "blink rainbow",     # 26
    "android",           # 27
    "chase",             # 28
    "chase random",      # 29
    "chase rainbow",     # 30
    "chase flash",       # 31
    "chase flash rnd",   # 32
    "rainbow runner",    # 33
    "colorful",          # 34
    "traffic light",     # 35
    "sweep random",      # 36
    "running 2",         # 37
    "aurora",            # 38
    "stream",            # 39
    "scanner",           # 40
    "lighthouse",        # 41
    "fireworks",         # 42
    "rain",              # 43
    "merry christmas",   # 44
    "fire flicker",      # 45
    "gradient",          # 46
    "loading",           # 47
    "police",            # 48
    "police all",        # 49
    "two dots",          # 50
    "two areas",         # 51
    "circus",            # 52
    "halloween",         # 53
    "tri chase",         # 54
    "tri wipe",          # 55
    "tri fade",          # 56
    "lightning",         # 57
    "icu",               # 58
    "multi comet",       # 59
    "scanner dual",      # 60
    "stream 2",          # 61
    "oscillate",         # 62
    "pride 2015",        # 63
    "juggle",            # 64
    "palette",           # 65
    "fire 2012",         # 66
    "colorwaves",        # 67
    "bpm",               # 68
    "fill noise",        # 69
    "noise 1",           # 70
    "noise 2",           # 71
    "noise 3",           # 72
    "noise 4",           # 73
    "colortwinkles",     # 74
    "lake",              # 75
    "meteor",            # 76
    "meteor smooth",     # 77
    "railway",           # 78
    "ripple",            # 79
    "twinklefox",        # 80
    "twinklecat",        # 81
    "halloween eyes",    # 82
    "solid pattern",     # 83
    "solid pattern tri", # 84
    "spots",             # 85
    "spots fade",        # 86
    "glitter",           # 87
    "candle",            # 88
    "fireworks starburst", # 89
    "fireworks 1d",      # 90
    "bouncing balls",    # 91
    "sinelon",           # 92
    "sinelon dual",      # 93
    "sinelon rainbow",   # 94
    "popcorn",           # 95
    "drip",              # 96
    "plasma",            # 97
    "percent",           # 98
    "ripple rainbow",    # 99
    "heartbeat",         # 100
    "pacifica",          # 101
]

# Each effect is `fn(px, seg, ss, frame, cols)`: px = the pixel buffer, seg = the
# Segment, ss = that segment's persistent state dict, frame = the loop's frame counter,
# cols = (primary, secondary, tertiary) RGB tuples. It writes px[seg.start:seg.stop]
# and returns; the loop applies per-segment bri and calls show(). These bodies were
# moved verbatim out of the old if/elif chain in _effect_loop - tests/golden_effects.json
# pins their output frame by frame, so change an effect only on purpose.

def new_segment_state() -> dict[str, Any]:
    """Fresh per-segment effect state, created the first time a segment renders (any
    effect). The keys belong to the effects below; the two random seeds are drawn here,
    once per segment, and the golden pins that RNG order."""
    return {
        'breathe_val': 0,
        'breathe_dir': 1,
        'meteor_pos': 0,
        'ripple_pos': [],
        'bounce_pos': [random.random() for _ in range(3)],
        'bounce_vel': [random.uniform(0.5, 2) for _ in range(3)],
        'popcorn_pos': [],
        'drip_pos': [],
        'sinelon_pos': 0,
    }


def _wheel(pos):
    """Generate rainbow colors (0-255). After the wheel() example of Adafruit_CircuitPython_NeoPixel (MIT, see NOTICE)."""
    pos = pos % 256
    if pos < 85:
        return (pos * 3, 255 - pos * 3, 0)
    elif pos < 170:
        pos -= 85
        return (255 - pos * 3, 0, pos * 3)
    else:
        pos -= 170
        return (0, pos * 3, 255 - pos * 3)


def set_range(px, start: int, stop: int, r: int, g: int, b: int):
    """Set a range of pixels to same color (no show)"""
    for i in range(start, stop):
        px[i] = (r, g, b)


def _fx_solid(px, seg, ss, frame, cols):
    """SOLID (0)"""
    r, g, b = cols[0]
    start, stop = seg.start, seg.stop
    set_range(px, start, stop, r, g, b)


def _fx_blink(px, seg, ss, frame, cols):
    """BLINK (1)"""
    r, g, b = cols[0]
    start, stop = seg.start, seg.stop
    if frame % 2 == 0:
        set_range(px, start, stop, r, g, b)
    else:
        set_range(px, start, stop, 0, 0, 0)


def _fx_breathe(px, seg, ss, frame, cols):
    """BREATHE (2)"""
    r, g, b = cols[0]
    start, stop = seg.start, seg.stop
    ss['breathe_val'] += ss['breathe_dir'] * (seg.sx / 50)
    if ss['breathe_val'] >= 255:
        ss['breathe_val'] = 255
        ss['breathe_dir'] = -1
    elif ss['breathe_val'] <= 0:
        ss['breathe_val'] = 0
        ss['breathe_dir'] = 1
    scale = ss['breathe_val'] / 255.0
    set_range(px, start, stop, int(r * scale), int(g * scale), int(b * scale))


def _fx_wipe(px, seg, ss, frame, cols):
    """WIPE (3)"""
    r, g, b = cols[0]
    start, length = seg.start, seg.length
    pos = frame % (length * 2)
    for i in range(length):
        idx = start + i
        if pos < length:
            px[idx] = (r, g, b) if i <= pos else (0, 0, 0)
        else:
            px[idx] = (0, 0, 0) if i <= (pos - length) else (r, g, b)


def _fx_rainbow(px, seg, ss, frame, cols):
    """RAINBOW (4, 5, 9). 4 = "wipe random" and 5 = "random colors" in WLED, but
    darts-wled sends 4/5 for its rainbow (game won, match won, 180) - all three are rainbow."""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        px[idx] = _wheel((frame * 3 + i * 256 // length) % 256)


def _fx_sweep(px, seg, ss, frame, cols):
    """SWEEP (6)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    pos = int((math.sin(frame * 0.05) + 1) * length / 2)
    set_range(px, start, stop, 0, 0, 0)
    for i in range(max(0, pos - 5), min(length, pos + 5)):
        fade = 1 - abs(i - pos) / 5
        px[start + i] = (int(r * fade), int(g * fade), int(b * fade))


def _fx_dynamic(px, seg, ss, frame, cols):
    """DYNAMIC (7)"""
    start, length = seg.start, seg.length
    if frame % 5 == 0:
        for i in range(length):
            idx = start + i
            if random.random() < 0.1:
                px[idx] = _wheel(random.randint(0, 255))
            else:
                curr = px[idx]
                px[idx] = (max(0, curr[0] - 5), max(0, curr[1] - 5), max(0, curr[2] - 5))


def _fx_colorloop(px, seg, ss, frame, cols):
    """COLORLOOP (8)"""
    start, stop = seg.start, seg.stop
    color = _wheel(frame % 256)
    set_range(px, start, stop, color[0], color[1], color[2])


def _fx_scan(px, seg, ss, frame, cols):
    """SCAN (10)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    pos = frame % (length * 2)
    if pos < length:
        px[start + pos] = (r, g, b)
    else:
        px[start + length * 2 - pos - 1] = (r, g, b)


def _fx_scan_dual(px, seg, ss, frame, cols):
    """SCAN DUAL (11)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    pos = frame % length
    px[start + pos] = (r, g, b)
    px[start + length - 1 - pos] = (r2, g2, b2) if (r2 or g2 or b2) else (r, g, b)


def _fx_fade(px, seg, ss, frame, cols):
    """FADE (12)"""
    r, g, b = cols[0]
    start, stop = seg.start, seg.stop
    phase = (frame * seg.sx // 50) % 512
    if phase < 256:
        scale = phase / 255.0
    else:
        scale = (511 - phase) / 255.0
    set_range(px, start, stop, int(r * scale), int(g * scale), int(b * scale))


def _fx_theater(px, seg, ss, frame, cols):
    """THEATER (13)"""
    r, g, b = cols[0]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        if (i + frame) % 3 == 0:
            px[idx] = (r, g, b)
        else:
            px[idx] = (0, 0, 0)


def _fx_theater_rainbow(px, seg, ss, frame, cols):
    """THEATER RAINBOW (14)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        if (i + frame) % 3 == 0:
            px[idx] = _wheel((frame * 2 + i) % 256)
        else:
            px[idx] = (0, 0, 0)


def _fx_running(px, seg, ss, frame, cols):
    """RUNNING (15)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        wave = (i + frame) % 16
        if wave < 8:
            px[idx] = (r, g, b)
        else:
            px[idx] = (r2, g2, b2) if (r2 or g2 or b2) else (0, 0, 0)


def _fx_saw(px, seg, ss, frame, cols):
    """SAW (16)"""
    r, g, b = cols[0]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        saw = ((i + frame) * 256 // length) % 256
        scale = saw / 255.0
        px[idx] = (int(r * scale), int(g * scale), int(b * scale))


def _fx_twinkle(px, seg, ss, frame, cols):
    """TWINKLE (17)"""
    r, g, b = cols[0]
    start, length = seg.start, seg.length
    if frame % 3 == 0:
        for i in range(length):
            idx = start + i
            if random.random() < 0.05:
                px[idx] = (r, g, b)
            else:
                curr = px[idx]
                px[idx] = (max(0, curr[0] - 20), max(0, curr[1] - 20), max(0, curr[2] - 20))


def _fx_dissolve(px, seg, ss, frame, cols):
    """DISSOLVE (18)"""
    r, g, b = cols[0]
    start, length = seg.start, seg.length
    target = (r, g, b) if (frame // 50) % 2 == 0 else (0, 0, 0)
    for i in range(length):
        idx = start + i
        if random.random() < 0.05:
            px[idx] = target


def _fx_dissolve_rnd(px, seg, ss, frame, cols):
    """DISSOLVE RND (19)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        if random.random() < 0.03:
            px[idx] = _wheel(random.randint(0, 255))
        elif random.random() < 0.02:
            px[idx] = (0, 0, 0)


def _fx_sparkle(px, seg, ss, frame, cols):
    """SPARKLE (20)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    for _ in range(max(1, seg.ix // 50)):
        px[start + random.randint(0, length - 1)] = (r, g, b)


def _fx_sparkle_dark(px, seg, ss, frame, cols):
    """SPARKLE DARK (21)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, r, g, b)
    for _ in range(max(1, seg.ix // 50)):
        px[start + random.randint(0, length - 1)] = (0, 0, 0)


def _fx_sparkle_plus(px, seg, ss, frame, cols):
    """SPARKLE+ (22)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, r // 4, g // 4, b // 4)
    for _ in range(max(1, seg.ix // 30)):
        px[start + random.randint(0, length - 1)] = (r, g, b)


def _fx_strobe(px, seg, ss, frame, cols):
    """STROBE (23)"""
    start, stop = seg.start, seg.stop
    if frame % 2 == 0:
        set_range(px, start, stop, 255, 255, 255)
    else:
        set_range(px, start, stop, 0, 0, 0)


def _fx_strobe_rainbow(px, seg, ss, frame, cols):
    """STROBE RAINBOW (24)"""
    start, stop = seg.start, seg.stop
    if frame % 2 == 0:
        c = _wheel(frame % 256)
        set_range(px, start, stop, c[0], c[1], c[2])
    else:
        set_range(px, start, stop, 0, 0, 0)


def _fx_strobe_mega(px, seg, ss, frame, cols):
    """STROBE MEGA (25)"""
    start, stop = seg.start, seg.stop
    if frame % 4 < 2:
        set_range(px, start, stop, 255, 255, 255)
    else:
        set_range(px, start, stop, 0, 0, 0)


def _fx_blink_rainbow(px, seg, ss, frame, cols):
    """BLINK RAINBOW (26)"""
    start, stop = seg.start, seg.stop
    if frame % 2 == 0:
        c = _wheel((frame * 10) % 256)
        set_range(px, start, stop, c[0], c[1], c[2])
    else:
        set_range(px, start, stop, 0, 0, 0)


def _fx_android(px, seg, ss, frame, cols):
    """ANDROID (27)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    width = length // 4
    pos = frame % (length + width)
    for i in range(width):
        rel_idx = pos - i
        if 0 <= rel_idx < length:
            fade = (width - i) / width
            px[start + rel_idx] = (int(r * fade), int(g * fade), int(b * fade))


def _fx_chase(px, seg, ss, frame, cols):
    """CHASE (28)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        if (i + frame) % 6 < 3:
            px[idx] = (r, g, b)
        else:
            px[idx] = (r2, g2, b2) if (r2 or g2 or b2) else (0, 0, 0)


def _fx_chase_random(px, seg, ss, frame, cols):
    """CHASE RANDOM (29)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        if (i + frame) % 6 < 3:
            px[idx] = _wheel(random.randint(0, 255))
        else:
            px[idx] = (0, 0, 0)


def _fx_chase_rainbow(px, seg, ss, frame, cols):
    """CHASE RAINBOW (30)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        if (i + frame) % 6 < 3:
            px[idx] = _wheel((frame + i * 256 // length) % 256)
        else:
            px[idx] = (0, 0, 0)


def _fx_chase_flash(px, seg, ss, frame, cols):
    """CHASE FLASH (31)"""
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    chunk_size = length // 3
    pos = (frame // 2) % 3
    if frame % 2 == 0:
        for i in range(pos * chunk_size, min((pos + 1) * chunk_size, length)):
            px[start + i] = (255, 255, 255)


def _fx_chase_flash_rnd(px, seg, ss, frame, cols):
    """CHASE FLASH RND (32)"""
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    if frame % 4 < 2:
        chunk_size = length // 3
        pos = random.randint(0, 2)
        for i in range(pos * chunk_size, min((pos + 1) * chunk_size, length)):
            px[start + i] = _wheel(random.randint(0, 255))


def _fx_rainbow_runner(px, seg, ss, frame, cols):
    """RAINBOW RUNNER (33)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        hue = (frame * 5 + i * 256 // length) % 256
        if (i + frame) % 8 < 4:
            px[idx] = _wheel(hue)
        else:
            px[idx] = (0, 0, 0)


def _fx_colorful(px, seg, ss, frame, cols):
    """COLORFUL (34)"""
    start, length = seg.start, seg.length
    colors = [(255, 0, 0), (255, 165, 0), (255, 255, 0), (0, 255, 0), (0, 0, 255), (75, 0, 130), (238, 130, 238)]
    chunk_size = max(1, length // len(colors))
    for i in range(length):
        idx = start + i
        color_idx = ((i // chunk_size) + frame // 10) % len(colors)
        px[idx] = colors[color_idx]


def _fx_traffic_light(px, seg, ss, frame, cols):
    """TRAFFIC LIGHT (35)"""
    start, stop = seg.start, seg.stop
    colors = [(255, 0, 0), (255, 255, 0), (0, 255, 0)]
    color_idx = (frame // 30) % 3
    c = colors[color_idx]
    set_range(px, start, stop, c[0], c[1], c[2])


def _fx_sweep_random(px, seg, ss, frame, cols):
    """SWEEP RANDOM (36)"""
    start, length = seg.start, seg.length
    pos = frame % (length * 2)
    for i in range(length):
        idx = start + i
        if pos < length:
            if i == pos:
                px[idx] = _wheel(random.randint(0, 255))
        else:
            if i == length * 2 - pos - 1:
                px[idx] = (0, 0, 0)


def _fx_running_2(px, seg, ss, frame, cols):
    """RUNNING 2 (37)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        wave = (i + frame) % 8
        colors = [(r, g, b), (r2, g2, b2) if (r2 or g2 or b2) else (0, 128, 0), (r, g, b), (0, 0, 0)]
        px[idx] = colors[wave // 2] if wave < 8 else (0, 0, 0)


def _fx_aurora(px, seg, ss, frame, cols):
    """AURORA (38)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        hue = (frame + i * 2) % 256
        px[idx] = _wheel(hue)


def _fx_stream(px, seg, ss, frame, cols):
    """STREAM (39)"""
    start, length = seg.start, seg.length
    for i in range(length - 1, 0, -1):
        px[start + i] = px[start + i - 1]
    if frame % 5 == 0:
        px[start] = _wheel(random.randint(0, 255))


def _fx_scanner(px, seg, ss, frame, cols):
    """SCANNER (40)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    pos = int((math.sin(frame * 0.1) + 1) * (length - 1) / 2)
    for i in range(max(0, pos - 3), min(length, pos + 4)):
        fade = 1 - abs(i - pos) / 4
        px[start + i] = (int(r * fade), int(g * fade), int(b * fade))


def _fx_lighthouse(px, seg, ss, frame, cols):
    """LIGHTHOUSE (41)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    pos = frame % length
    for i in range(min(10, length)):
        rel_idx = (pos + i) % length
        fade = (10 - i) / 10
        px[start + rel_idx] = (int(r * fade), int(g * fade), int(b * fade))


def _fx_fireworks(px, seg, ss, frame, cols):
    """FIREWORKS (42)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        curr = px[idx]
        px[idx] = (max(0, curr[0] - 15), max(0, curr[1] - 15), max(0, curr[2] - 15))
    if random.random() < 0.1 and length > 10:
        center = random.randint(5, length - 5)
        color = _wheel(random.randint(0, 255))
        for j in range(-4, 5):
            if 0 <= center + j < length:
                px[start + center + j] = color


def _fx_rain(px, seg, ss, frame, cols):
    """RAIN (43)"""
    r, g, b = cols[0]
    start, length = seg.start, seg.length
    for i in range(length - 1, 0, -1):
        px[start + i] = px[start + i - 1]
    if random.random() < 0.2:
        px[start] = (r, g, b)
    else:
        px[start] = (0, 0, 0)


def _fx_merry_christmas(px, seg, ss, frame, cols):
    """MERRY CHRISTMAS (44)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        if (i + frame // 10) % 4 < 2:
            px[idx] = (255, 0, 0)
        else:
            px[idx] = (0, 255, 0)


def _fx_fire_flicker(px, seg, ss, frame, cols):
    """FIRE FLICKER (45)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        f = random.randint(0, seg.ix)
        px[idx] = (min(255, 200 + f // 3), max(0, 80 - f // 2), 0)


def _fx_gradient(px, seg, ss, frame, cols):
    """GRADIENT (46)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        ratio = i / length if length > 0 else 0
        gr = int(r + (r2 - r) * ratio)
        gg = int(g + (g2 - g) * ratio)
        gb = int(b + (b2 - b) * ratio)
        px[idx] = (gr, gg, gb)


def _fx_loading(px, seg, ss, frame, cols):
    """LOADING (47)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, r // 8, g // 8, b // 8)
    chunk = length // 4
    pos = frame % length
    for i in range(chunk):
        px[start + (pos + i) % length] = (r, g, b)


def _fx_police(px, seg, ss, frame, cols):
    """POLICE (48)"""
    start, length = seg.start, seg.length
    half = length // 2
    if (frame // 5) % 2 == 0:
        for i in range(half):
            px[start + i] = (255, 0, 0)
        for i in range(half, length):
            px[start + i] = (0, 0, 255)
    else:
        for i in range(half):
            px[start + i] = (0, 0, 255)
        for i in range(half, length):
            px[start + i] = (255, 0, 0)


def _fx_police_all(px, seg, ss, frame, cols):
    """POLICE ALL (49)"""
    start, stop = seg.start, seg.stop
    if (frame // 5) % 2 == 0:
        set_range(px, start, stop, 255, 0, 0)
    else:
        set_range(px, start, stop, 0, 0, 255)


def _fx_two_dots(px, seg, ss, frame, cols):
    """TWO DOTS (50)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    pos1 = frame % length
    pos2 = (length - 1 - frame) % length
    px[start + pos1] = (r, g, b)
    px[start + pos2] = (r2, g2, b2) if (r2 or g2 or b2) else (r, g, b)


def _fx_two_areas(px, seg, ss, frame, cols):
    """TWO AREAS (51)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, length = seg.start, seg.length
    half = length // 2
    phase = (frame * seg.sx // 50) % 512
    scale1 = phase / 255.0 if phase < 256 else (511 - phase) / 255.0
    scale2 = 1 - scale1
    for i in range(half):
        px[start + i] = (int(r * scale1), int(g * scale1), int(b * scale1))
    for i in range(half, length):
        px[start + i] = (int(r2 * scale2), int(g2 * scale2), int(b2 * scale2))


def _fx_circus(px, seg, ss, frame, cols):
    """CIRCUS (52)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        pos = (i + frame) % 12
        if pos < 4:
            px[idx] = (255, 0, 0)
        elif pos < 8:
            px[idx] = (255, 255, 255)
        else:
            px[idx] = (0, 0, 255)


def _fx_halloween(px, seg, ss, frame, cols):
    """HALLOWEEN (53)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        if (i + frame // 5) % 3 == 0:
            px[idx] = (255, 100, 0)
        elif (i + frame // 5) % 3 == 1:
            px[idx] = (128, 0, 128)
        else:
            px[idx] = (0, 0, 0)


def _fx_tri_chase(px, seg, ss, frame, cols):
    """TRI CHASE (54)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    r3, g3, b3 = cols[2]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        pos = (i + frame) % 9
        if pos < 3:
            px[idx] = (r, g, b)
        elif pos < 6:
            px[idx] = (r2, g2, b2) if (r2 or g2 or b2) else (0, 128, 0)
        else:
            px[idx] = (r3, g3, b3) if (r3 or g3 or b3) else (0, 0, 128)


def _fx_tri_wipe(px, seg, ss, frame, cols):
    """TRI WIPE (55)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    r3, g3, b3 = cols[2]
    start, length = seg.start, seg.length
    colors = [(r, g, b), (r2, g2, b2) if (r2 or g2 or b2) else (0, 255, 0), (r3, g3, b3) if (r3 or g3 or b3) else (0, 0, 255)]
    phase = frame % (length * 3)
    color_idx = phase // length if length > 0 else 0
    pos = phase % length if length > 0 else 0
    for i in range(length):
        if i <= pos:
            px[start + i] = colors[color_idx % 3]


def _fx_tri_fade(px, seg, ss, frame, cols):
    """TRI FADE (56)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    r3, g3, b3 = cols[2]
    start, stop = seg.start, seg.stop
    colors = [(r, g, b), (r2, g2, b2) if (r2 or g2 or b2) else (0, 255, 0), (r3, g3, b3) if (r3 or g3 or b3) else (0, 0, 255)]
    phase = frame % 300
    color_idx = phase // 100
    fade = (phase % 100) / 100.0
    c1 = colors[color_idx]
    c2 = colors[(color_idx + 1) % 3]
    cr = int(c1[0] * (1 - fade) + c2[0] * fade)
    cg = int(c1[1] * (1 - fade) + c2[1] * fade)
    cb = int(c1[2] * (1 - fade) + c2[2] * fade)
    set_range(px, start, stop, cr, cg, cb)


def _fx_lightning(px, seg, ss, frame, cols):
    """LIGHTNING (57)"""
    start, stop = seg.start, seg.stop
    if random.random() < 0.03:
        set_range(px, start, stop, 255, 255, 255)
    else:
        set_range(px, start, stop, 0, 0, 0)


def _fx_icu(px, seg, ss, frame, cols):
    """ICU (58)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    eye_pos = int((math.sin(frame * 0.1) + 1) * max(1, length - 10) / 2)
    if eye_pos < length:
        px[start + eye_pos] = (r, g, b)
    if eye_pos + 8 < length:
        px[start + eye_pos + 8] = (r, g, b)


def _fx_multi_comet(px, seg, ss, frame, cols):
    """MULTI COMET (59)"""
    start, length = seg.start, seg.length
    if 'comet_pos' not in ss:
        ss['comet_pos'] = [0, length // 3, length * 2 // 3]
    comet_pos = ss['comet_pos']
    for i in range(length):
        idx = start + i
        curr = px[idx]
        px[idx] = (max(0, curr[0] - 20), max(0, curr[1] - 20), max(0, curr[2] - 20))
    for cidx in range(len(comet_pos)):
        comet_pos[cidx] = (comet_pos[cidx] + 1) % length
        px[start + comet_pos[cidx]] = _wheel((cidx * 85 + frame) % 256)
    ss['comet_pos'] = comet_pos


def _fx_scanner_dual(px, seg, ss, frame, cols):
    """SCANNER DUAL (60)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    pos1 = int((math.sin(frame * 0.1) + 1) * (length - 1) / 2)
    pos2 = int((math.sin(frame * 0.1 + math.pi) + 1) * (length - 1) / 2)
    for i in range(max(0, pos1 - 2), min(length, pos1 + 3)):
        px[start + i] = (r, g, b)
    for i in range(max(0, pos2 - 2), min(length, pos2 + 3)):
        px[start + i] = (r2, g2, b2) if (r2 or g2 or b2) else (r, g, b)


def _fx_stream_2(px, seg, ss, frame, cols):
    """STREAM 2 (61)"""
    start, length = seg.start, seg.length
    for i in range(length - 1, 0, -1):
        px[start + i] = px[start + i - 1]
    hue = (frame * 3) % 256
    px[start] = _wheel(hue)


def _fx_oscillate(px, seg, ss, frame, cols):
    """OSCILLATE (62)"""
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    for chunk in range(3):
        offset = chunk * length // 3
        pos = int((math.sin(frame * 0.1 + chunk * 2.1) + 1) * (length // 3 - 1) / 2)
        if offset + pos < length:
            px[start + offset + pos] = _wheel((chunk * 85) % 256)


def _fx_pride_2015(px, seg, ss, frame, cols):
    """PRIDE 2015 (63)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        hue = (frame + i * 256 // length) % 256
        bright = 128 + int(127 * math.sin((frame + i) * 0.1))
        color = _wheel(hue)
        scale = bright / 255.0
        px[idx] = (int(color[0] * scale), int(color[1] * scale), int(color[2] * scale))


def _fx_juggle(px, seg, ss, frame, cols):
    """JUGGLE (64)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        curr = px[idx]
        px[idx] = (max(0, curr[0] - 10), max(0, curr[1] - 10), max(0, curr[2] - 10))
    for i in range(8):
        pos = int((math.sin(frame * 0.05 * (i + 1)) + 1) * (length - 1) / 2)
        if pos < length:
            px[start + pos] = _wheel(i * 32)


def _fx_palette(px, seg, ss, frame, cols):
    """PALETTE (65)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        px[idx] = _wheel((i * 256 // length + frame) % 256)


def _fx_fire_2012(px, seg, ss, frame, cols):
    """FIRE 2012 (66). After the Fire2012 example of FastLED (MIT, see NOTICE)."""
    start, length = seg.start, seg.length
    heat = [0] * length
    for i in range(length):
        heat[i] = max(0, random.randint(0, 255) - random.randint(0, 50))
    for i in range(length - 1, 2, -1):
        heat[i] = (heat[i-1] + heat[i-2] + heat[i-2]) // 3
    if random.random() < 0.3:
        y = random.randint(0, min(7, length - 1))
        heat[y] = min(255, heat[y] + random.randint(160, 255))
    for i in range(length):
        idx = start + i
        t = heat[i]
        if t < 85:
            px[idx] = (t * 3, 0, 0)
        elif t < 170:
            px[idx] = (255, (t - 85) * 3, 0)
        else:
            px[idx] = (255, 255, (t - 170) * 3)


def _fx_colorwaves(px, seg, ss, frame, cols):
    """COLORWAVES (67)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        hue = (frame * 2 + i * 3) % 256
        bright = int(128 + 127 * math.sin((frame + i * 5) * 0.05))
        color = _wheel(hue)
        scale = bright / 255.0
        px[idx] = (int(color[0] * scale), int(color[1] * scale), int(color[2] * scale))


def _fx_bpm(px, seg, ss, frame, cols):
    """BPM (68)"""
    start, length = seg.start, seg.length
    beat = int(128 + 127 * math.sin(frame * 0.2))
    for i in range(length):
        idx = start + i
        hue = (i * 256 // length + frame * 2) % 256
        color = _wheel(hue)
        scale = beat / 255.0
        px[idx] = (int(color[0] * scale), int(color[1] * scale), int(color[2] * scale))


def _fx_fill_noise(px, seg, ss, frame, cols):
    """FILL NOISE (69)"""
    start, length = seg.start, seg.length
    if 'noise_vals' not in ss:
        ss['noise_vals'] = [random.randint(0, 255) for _ in range(length)]
    noise = ss['noise_vals']
    while len(noise) < length:
        noise.append(random.randint(0, 255))
    for i in range(length):
        idx = start + i
        noise[i] = (noise[i] + random.randint(-10, 10)) % 256
        px[idx] = _wheel(noise[i])
    ss['noise_vals'] = noise


def _fx_noise_1_4(px, seg, ss, frame, cols):
    """NOISE 1-4 (70-73)"""
    start, length = seg.start, seg.length
    if 'noise_vals' not in ss:
        ss['noise_vals'] = [random.randint(0, 255) for _ in range(length)]
    noise = ss['noise_vals']
    while len(noise) < length:
        noise.append(random.randint(0, 255))
    speed = (seg.fx - 69) * 2
    for i in range(length):
        idx = start + i
        noise[i] = (noise[i] + random.randint(-speed, speed)) % 256
        val = noise[i]
        px[idx] = (val, val, val)
    ss['noise_vals'] = noise


def _fx_colortwinkles(px, seg, ss, frame, cols):
    """COLORTWINKLES (74)"""
    start, length = seg.start, seg.length
    if frame % 2 == 0:
        for i in range(length):
            idx = start + i
            if random.random() < 0.02:
                px[idx] = _wheel(random.randint(0, 255))
            else:
                curr = px[idx]
                px[idx] = (max(0, curr[0] - 5), max(0, curr[1] - 5), max(0, curr[2] - 5))


def _fx_lake(px, seg, ss, frame, cols):
    """LAKE (75)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        wave = math.sin(frame * 0.05 + i * 0.3) * 0.5 + 0.5
        blue = int(100 + 155 * wave)
        green = int(50 + 50 * wave)
        px[idx] = (0, green, blue)


def _fx_meteor(px, seg, ss, frame, cols):
    """METEOR (76)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    meteor_size = min(10, length)
    mp = ss['meteor_pos']
    for i in range(meteor_size):
        pos = (mp - i) % length
        fade = (meteor_size - i) / meteor_size
        px[start + pos] = (int(r * fade), int(g * fade), int(b * fade))
    for i in range(length):
        if random.random() < 0.3:
            idx = start + i
            curr = px[idx]
            px[idx] = (max(0, curr[0] - 30), max(0, curr[1] - 30), max(0, curr[2] - 30))
    ss['meteor_pos'] = (mp + 1) % length


def _fx_meteor_smooth(px, seg, ss, frame, cols):
    """METEOR SMOOTH (77)"""
    r, g, b = cols[0]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        curr = px[idx]
        px[idx] = (max(0, curr[0] - 15), max(0, curr[1] - 15), max(0, curr[2] - 15))
    mp = ss['meteor_pos']
    mp = (mp + 1) % length
    px[start + mp] = (r, g, b)
    ss['meteor_pos'] = mp


def _fx_railway(px, seg, ss, frame, cols):
    """RAILWAY (78)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        if (i + frame) % 4 < 2:
            px[idx] = (r, g, b)
        else:
            px[idx] = (r2, g2, b2) if (r2 or g2 or b2) else (0, 0, 0)


def _fx_ripple(px, seg, ss, frame, cols):
    """RIPPLE (79)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    ripples = ss['ripple_pos']
    if random.random() < 0.05 and len(ripples) < 5:
        ripples.append([random.randint(0, length - 1), 0])
    new_ripples = []
    for rp in ripples:
        center, radius = rp
        for i in range(length):
            dist = abs(i - center)
            if abs(dist - radius) < 2:
                fade = max(0, 1 - radius / 30)
                px[start + i] = (int(r * fade), int(g * fade), int(b * fade))
        rp[1] += 1
        if rp[1] < 30:
            new_ripples.append(rp)
    ss['ripple_pos'] = new_ripples


def _fx_twinklefox(px, seg, ss, frame, cols):
    """TWINKLEFOX (80)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        twinkle = random.random()
        if twinkle < 0.02:
            px[idx] = (255, 255, 255)
        elif twinkle < 0.1:
            px[idx] = _wheel((frame + i * 10) % 256)
        else:
            curr = px[idx]
            px[idx] = (max(0, curr[0] - 8), max(0, curr[1] - 8), max(0, curr[2] - 8))


def _fx_twinklecat(px, seg, ss, frame, cols):
    """TWINKLECAT (81)"""
    r, g, b = cols[0]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        twinkle = random.random()
        if twinkle < 0.01:
            px[idx] = (r, g, b)
        elif twinkle < 0.05:
            scale = random.random()
            px[idx] = (int(r * scale), int(g * scale), int(b * scale))
        else:
            curr = px[idx]
            px[idx] = (max(0, curr[0] - 5), max(0, curr[1] - 5), max(0, curr[2] - 5))


def _fx_halloween_eyes(px, seg, ss, frame, cols):
    """HALLOWEEN EYES (82)"""
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    eye_spacing = 4
    num_eyes = max(1, length // 50)
    for e in range(num_eyes):
        base = (frame // 50 * 20 + e * length // num_eyes) % length
        if random.random() > 0.1:
            if base < length:
                px[start + base] = (255, 0, 0)
            if (base + eye_spacing) < length:
                px[start + (base + eye_spacing)] = (255, 0, 0)


def _fx_solid_pattern(px, seg, ss, frame, cols):
    """SOLID PATTERN (83)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, length = seg.start, seg.length
    pattern_len = max(1, seg.ix // 20)
    for i in range(length):
        idx = start + i
        if (i // pattern_len) % 2 == 0:
            px[idx] = (r, g, b)
        else:
            px[idx] = (r2, g2, b2) if (r2 or g2 or b2) else (0, 0, 0)


def _fx_solid_pattern_tri(px, seg, ss, frame, cols):
    """SOLID PATTERN TRI (84)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    r3, g3, b3 = cols[2]
    start, length = seg.start, seg.length
    pattern_len = max(1, seg.ix // 20)
    colors = [(r, g, b), (r2, g2, b2) if (r2 or g2 or b2) else (0, 255, 0), (r3, g3, b3) if (r3 or g3 or b3) else (0, 0, 255)]
    for i in range(length):
        idx = start + i
        color_idx = (i // pattern_len) % 3
        px[idx] = colors[color_idx]


def _fx_spots(px, seg, ss, frame, cols):
    """SPOTS (85)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    spot_size = 3
    spot_gap = 8
    for i in range(0, length, spot_gap):
        for j in range(spot_size):
            if i + j < length:
                px[start + i + j] = (r, g, b)


def _fx_spots_fade(px, seg, ss, frame, cols):
    """SPOTS FADE (86)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    phase = (frame % 100) / 100.0
    scale = abs(math.sin(phase * math.pi))
    set_range(px, start, stop, 0, 0, 0)
    spot_gap = 8
    for i in range(0, length, spot_gap):
        for j in range(3):
            if i + j < length:
                px[start + i + j] = (int(r * scale), int(g * scale), int(b * scale))


def _fx_glitter(px, seg, ss, frame, cols):
    """GLITTER (87)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, r // 4, g // 4, b // 4)
    for _ in range(max(1, seg.ix // 30)):
        px[start + random.randint(0, length - 1)] = (255, 255, 255)


def _fx_candle(px, seg, ss, frame, cols):
    """CANDLE (88)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        flicker = random.randint(-30, 30)
        px[idx] = (
            max(0, min(255, 255 + flicker)),
            max(0, min(255, 120 + flicker)),
            max(0, min(255, 20 + flicker // 2))
        )


def _fx_fireworks_starburst(px, seg, ss, frame, cols):
    """FIREWORKS STARBURST (89)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        curr = px[idx]
        px[idx] = (max(0, curr[0] - 10), max(0, curr[1] - 10), max(0, curr[2] - 10))
    if random.random() < 0.05:
        center = random.randint(0, length - 1)
        color = _wheel(random.randint(0, 255))
        for radius in range(1, min(10, length // 2)):
            if center - radius >= 0:
                px[start + center - radius] = color
            if center + radius < length:
                px[start + center + radius] = color


def _fx_fireworks_1d(px, seg, ss, frame, cols):
    """FIREWORKS 1D (90)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        curr = px[idx]
        px[idx] = (max(0, curr[0] - 20), max(0, curr[1] - 20), max(0, curr[2] - 20))
    if random.random() < 0.08:
        pos = random.randint(0, length - 1)
        px[start + pos] = _wheel(random.randint(0, 255))


def _fx_bouncing_balls(px, seg, ss, frame, cols):
    """BOUNCING BALLS (91)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    bounce = ss['bounce_pos']
    bounce_v = ss['bounce_vel']
    colors = [(r, g, b), (r2, g2, b2) if (r2 or g2 or b2) else (0, 255, 0), _wheel(frame % 256)]
    for bidx in range(3):
        bounce[bidx] += bounce_v[bidx]
        if bounce[bidx] >= length - 1 or bounce[bidx] <= 0:
            bounce_v[bidx] *= -0.9
            if abs(bounce_v[bidx]) < 0.5:
                bounce_v[bidx] = random.uniform(1, 3) * (1 if random.random() > 0.5 else -1)
        pos = int(bounce[bidx]) % length
        px[start + pos] = colors[bidx]
    ss['bounce_pos'] = bounce
    ss['bounce_vel'] = bounce_v


def _fx_sinelon(px, seg, ss, frame, cols):
    """SINELON (92)"""
    r, g, b = cols[0]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        curr = px[idx]
        px[idx] = (max(0, curr[0] - 10), max(0, curr[1] - 10), max(0, curr[2] - 10))
    sp = ss['sinelon_pos']
    pos = int((math.sin(sp) + 1) * (length - 1) / 2)
    ss['sinelon_pos'] = sp + 0.05
    px[start + pos] = (r, g, b)


def _fx_sinelon_dual(px, seg, ss, frame, cols):
    """SINELON DUAL (93)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        curr = px[idx]
        px[idx] = (max(0, curr[0] - 10), max(0, curr[1] - 10), max(0, curr[2] - 10))
    sp = ss['sinelon_pos']
    pos1 = int((math.sin(sp) + 1) * (length - 1) / 2)
    pos2 = int((math.sin(sp + math.pi) + 1) * (length - 1) / 2)
    ss['sinelon_pos'] = sp + 0.05
    px[start + pos1] = (r, g, b)
    px[start + pos2] = (r2, g2, b2) if (r2 or g2 or b2) else (r, g, b)


def _fx_sinelon_rainbow(px, seg, ss, frame, cols):
    """SINELON RAINBOW (94)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        curr = px[idx]
        px[idx] = (max(0, curr[0] - 10), max(0, curr[1] - 10), max(0, curr[2] - 10))
    sp = ss['sinelon_pos']
    pos = int((math.sin(sp) + 1) * (length - 1) / 2)
    ss['sinelon_pos'] = sp + 0.05
    px[start + pos] = _wheel((frame * 3) % 256)


def _fx_popcorn(px, seg, ss, frame, cols):
    """POPCORN (95)"""
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    popcorn = ss['popcorn_pos']
    if random.random() < 0.1 and len(popcorn) < 10:
        popcorn.append([random.randint(0, length - 1), random.uniform(2, 5), _wheel(random.randint(0, 255))])
    new_popcorn = []
    for p in popcorn:
        p[0] += p[1]
        p[1] -= 0.2
        if 0 <= p[0] < length and p[1] > -5:
            px[start + int(p[0])] = p[2]
            new_popcorn.append(p)
    ss['popcorn_pos'] = new_popcorn


def _fx_drip(px, seg, ss, frame, cols):
    """DRIP (96)"""
    r, g, b = cols[0]
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, r // 8, g // 8, b // 8)
    drips = ss['drip_pos']
    if random.random() < 0.05 and len(drips) < 5:
        drips.append([0, 0.5])
    new_drips = []
    for d in drips:
        d[0] += d[1]
        d[1] += 0.1
        if d[0] < length:
            px[start + int(d[0])] = (r, g, b)
            new_drips.append(d)
    ss['drip_pos'] = new_drips


def _fx_plasma(px, seg, ss, frame, cols):
    """PLASMA (97)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        v1 = math.sin(i * 0.1 + frame * 0.05)
        v2 = math.sin((i * 0.1 + frame * 0.05) / 2.0)
        v3 = math.sin((i + frame) * 0.1)
        v = (v1 + v2 + v3) / 3.0
        hue = int((v + 1) * 127)
        px[idx] = _wheel(hue)


def _fx_percent(px, seg, ss, frame, cols):
    """PERCENT (98)"""
    r, g, b = cols[0]
    r2, g2, b2 = cols[1]
    start, length = seg.start, seg.length
    percent = seg.ix * length // 255
    for i in range(length):
        idx = start + i
        if i < percent:
            px[idx] = (r, g, b)
        else:
            px[idx] = (r2, g2, b2) if (r2 or g2 or b2) else (0, 0, 0)


def _fx_ripple_rainbow(px, seg, ss, frame, cols):
    """RIPPLE RAINBOW (99)"""
    start, stop, length = seg.start, seg.stop, seg.length
    set_range(px, start, stop, 0, 0, 0)
    ripples = ss['ripple_pos']
    if random.random() < 0.05 and len(ripples) < 5:
        ripples.append([random.randint(0, length - 1), 0])
    new_ripples = []
    for rp in ripples:
        center, radius = rp
        color = _wheel((frame + radius * 10) % 256)
        for i in range(length):
            dist = abs(i - center)
            if abs(dist - radius) < 2:
                fade = max(0, 1 - radius / 30)
                px[start + i] = (int(color[0] * fade), int(color[1] * fade), int(color[2] * fade))
        rp[1] += 1
        if rp[1] < 30:
            new_ripples.append(rp)
    ss['ripple_pos'] = new_ripples


def _fx_heartbeat(px, seg, ss, frame, cols):
    """HEARTBEAT (100)"""
    r, g, b = cols[0]
    start, stop = seg.start, seg.stop
    beat_pos = frame % 100
    if beat_pos < 10:
        scale = beat_pos / 10.0
    elif beat_pos < 20:
        scale = (20 - beat_pos) / 10.0
    elif beat_pos < 30:
        scale = (beat_pos - 20) / 10.0 * 0.7
    elif beat_pos < 40:
        scale = (40 - beat_pos) / 10.0 * 0.7
    else:
        scale = 0
    set_range(px, start, stop, int(r * scale), int(g * scale), int(b * scale))


def _fx_pacifica(px, seg, ss, frame, cols):
    """PACIFICA (101)"""
    start, length = seg.start, seg.length
    for i in range(length):
        idx = start + i
        wave_a = int(127 + 127 * math.sin((frame * 0.02 + i * 0.03)))
        wave_b = int(127 + 127 * math.sin((frame * 0.03 + i * 0.05)))
        blue = min(255, (wave_a + wave_b) // 2)
        green = blue // 3
        px[idx] = (0, green, blue)


# Effect id -> render function. Ids missing here fall back to fx_unknown (solid).
EFFECTS: dict[int, Effect] = {
    0: _fx_solid,
    1: _fx_blink,
    2: _fx_breathe,
    3: _fx_wipe,
    4: _fx_rainbow,
    5: _fx_rainbow,
    6: _fx_sweep,
    7: _fx_dynamic,
    8: _fx_colorloop,
    9: _fx_rainbow,
    10: _fx_scan,
    11: _fx_scan_dual,
    12: _fx_fade,
    13: _fx_theater,
    14: _fx_theater_rainbow,
    15: _fx_running,
    16: _fx_saw,
    17: _fx_twinkle,
    18: _fx_dissolve,
    19: _fx_dissolve_rnd,
    20: _fx_sparkle,
    21: _fx_sparkle_dark,
    22: _fx_sparkle_plus,
    23: _fx_strobe,
    24: _fx_strobe_rainbow,
    25: _fx_strobe_mega,
    26: _fx_blink_rainbow,
    27: _fx_android,
    28: _fx_chase,
    29: _fx_chase_random,
    30: _fx_chase_rainbow,
    31: _fx_chase_flash,
    32: _fx_chase_flash_rnd,
    33: _fx_rainbow_runner,
    34: _fx_colorful,
    35: _fx_traffic_light,
    36: _fx_sweep_random,
    37: _fx_running_2,
    38: _fx_aurora,
    39: _fx_stream,
    40: _fx_scanner,
    41: _fx_lighthouse,
    42: _fx_fireworks,
    43: _fx_rain,
    44: _fx_merry_christmas,
    45: _fx_fire_flicker,
    46: _fx_gradient,
    47: _fx_loading,
    48: _fx_police,
    49: _fx_police_all,
    50: _fx_two_dots,
    51: _fx_two_areas,
    52: _fx_circus,
    53: _fx_halloween,
    54: _fx_tri_chase,
    55: _fx_tri_wipe,
    56: _fx_tri_fade,
    57: _fx_lightning,
    58: _fx_icu,
    59: _fx_multi_comet,
    60: _fx_scanner_dual,
    61: _fx_stream_2,
    62: _fx_oscillate,
    63: _fx_pride_2015,
    64: _fx_juggle,
    65: _fx_palette,
    66: _fx_fire_2012,
    67: _fx_colorwaves,
    68: _fx_bpm,
    69: _fx_fill_noise,
    70: _fx_noise_1_4,
    71: _fx_noise_1_4,
    72: _fx_noise_1_4,
    73: _fx_noise_1_4,
    74: _fx_colortwinkles,
    75: _fx_lake,
    76: _fx_meteor,
    77: _fx_meteor_smooth,
    78: _fx_railway,
    79: _fx_ripple,
    80: _fx_twinklefox,
    81: _fx_twinklecat,
    82: _fx_halloween_eyes,
    83: _fx_solid_pattern,
    84: _fx_solid_pattern_tri,
    85: _fx_spots,
    86: _fx_spots_fade,
    87: _fx_glitter,
    88: _fx_candle,
    89: _fx_fireworks_starburst,
    90: _fx_fireworks_1d,
    91: _fx_bouncing_balls,
    92: _fx_sinelon,
    93: _fx_sinelon_dual,
    94: _fx_sinelon_rainbow,
    95: _fx_popcorn,
    96: _fx_drip,
    97: _fx_plasma,
    98: _fx_percent,
    99: _fx_ripple_rainbow,
    100: _fx_heartbeat,
    101: _fx_pacifica,
}


def fx_unknown(px, seg, ss, frame, cols):
    """DEFAULT: unknown effect -> solid. Logged once each time a segment switches to an
    unknown id (it used to log only if that happened on the loop's frame 0, and named
    negative ids after the last list entry, "pacifica")."""
    r, g, b = cols[0]
    if ss.get('unknown_fx_logged') != seg.fx:
        ss['unknown_fx_logged'] = seg.fx
        print(f"Effect {seg.fx} (unknown({seg.fx})) not implemented, using solid")
    set_range(px, seg.start, seg.stop, r, g, b)
