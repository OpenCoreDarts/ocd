"""WLEDShimPi5: LED state, presets verbs, live mode and the effect render loop."""
import os
import threading
import time
from collections.abc import Sequence
from typing import Any, Callable, Optional

from . import ddp
from .driver import PixelBuffer, brightness_fraction, brightness_from_env, led_count_from_env, open_spi_pixels
from .effects import EFFECTS, fx_unknown, new_segment_state, set_range
from .presets import MAX_NAME, MAX_PRESETS, PRESETS_FILE, PresetStore, preset_count, preset_ok, status_segment_config
from .segments import Segment, as_on, auto_segment_ranges, clamp_int, max_segments, parse_color

# Live mode (DDP / POST /json/live) holds the strip this long after the last frame
LIVE_TIMEOUT_S = 2.5

# Frame pacing from a segment's speed sx (0-255): (256 - sx) / SPEED_DIVISOR seconds,
# never below MIN_FRAME_S - sx 255 -> 0.01 s, sx 0 -> 0.0512 s. The loop sleeps for the
# fastest segment's delay, capped at MAX_FRAME_S.
SPEED_DIVISOR = 5000.0
MIN_FRAME_S = 0.01
MAX_FRAME_S = 0.1

SegStateFn = Callable[[int], dict[str, Any]]


class WLEDShimPi5:
    def __init__(self, led_count: Optional[int] = None, pixels: Optional[PixelBuffer] = None,
                 presets_file: Optional[str] = None, start_threads: bool = True):
        """led_count/brightness default to WLED_LED_COUNT/WLED_BRIGHTNESS. Tests pass
        a fake `pixels` buffer and start_threads=False; the device passes nothing."""
        self.led_count = led_count_from_env() if led_count is None else led_count
        self.pixels = pixels if pixels is not None else open_spi_pixels(self.led_count, brightness_from_env())

        self.on = False  # Start with LEDs off
        self.ps = -1  # Current preset (-1 = none)
        self.pl = -1  # Current playlist (-1 = none)

        # Segment support - start with single segment covering all LEDs
        self.segments: list[Segment] = [Segment(id=0, start=0, stop=self.led_count)]

        self._store = PresetStore(presets_file or PRESETS_FILE)
        self.presets = self._store.data
        # A copy: WLED_SEGMENTS overrides the in-memory zone count and must not be
        # written back into the presets file on the next save.
        loaded = self.presets.get("config", {})
        self.config = dict(loaded) if isinstance(loaded, dict) else {}
        raw_segments = os.environ.get("WLED_SEGMENTS")
        if raw_segments:
            try:
                self.config["segments"] = int(raw_segments)
            except ValueError:
                print(f"WARNING: WLED_SEGMENTS={raw_segments!r} is not an integer; "
                      "keeping the presets value")

        # Brightness from config overrides the env var default (both 0.0-1.0)
        if "brightness" in self.config:
            self.pixels.brightness = brightness_fraction(self.config["brightness"], "config.brightness")
        # Report the brightness actually in effect (was a hardcoded 255 while the strip
        # ran at the env/config value)
        self.bri = round(self.pixels.brightness * 255)

        self.pixels.fill((0, 0, 0))
        self.pixels.show()

        self.live = False
        self.live_timeout = 0
        self.live_source = ""

        # One lock for everything that writes segments or pixels: HTTP/WS handlers
        # (event-loop thread), DDP (its thread) and one rendered frame of _effect_loop.
        # Without it a frame could render half-resized segments during a zone change.
        self._lock = threading.RLock()

        self.running = True
        if start_threads:
            threading.Thread(target=self._effect_loop, daemon=True).start()
            threading.Thread(target=ddp.serve, args=(self,), daemon=True).start()

    # ── presets ──────────────────────────────────────────────────────────────
    @staticmethod
    def _preset_id_ok(preset_id: str, verb: str) -> bool:
        """Preset ids are numbers. Anything else - above all the reserved "config" block
        (zones, brightness) - is refused, as the bulk upload already refused it: psave /
        pdel "config" over the LAN used to overwrite or delete it."""
        if preset_id.isdigit():
            return True
        print(f"Refusing {verb} of non-numeric preset id {preset_id!r}")
        return False

    def save_preset(self, preset_id, name: Optional[str] = None) -> bool:
        """psave: store the current state as preset `preset_id`. False if not saved."""
        preset_id = str(preset_id)
        if not self._preset_id_ok(preset_id, "psave"):
            return False
        preset_name = f"Preset {preset_id}" if name is None else name
        if not isinstance(preset_name, str) or len(preset_name) > MAX_NAME:
            print(f"Refusing psave of preset {preset_id}: name is too long")
            return False
        if preset_id not in self.presets and preset_count(self.presets) >= MAX_PRESETS:
            print(f"Refusing psave of preset {preset_id}: already {MAX_PRESETS} presets")
            return False
        self.presets[preset_id] = {
            "n": preset_name,
            "on": self.on,
            "bri": self.bri,
            "seg": [{"fx": s.fx, "sx": s.sx, "ix": s.ix, "col": s.col} for s in self.segments]
        }
        ok = self._store.save()
        print(f"Saved preset {preset_id}: {preset_name}" if ok else f"Preset {preset_id} NOT saved")
        return ok

    def delete_preset(self, preset_id) -> bool:
        """pdel. False if refused or the file could not be written."""
        preset_id = str(preset_id)
        if not self._preset_id_ok(preset_id, "pdel"):
            return False
        if preset_id not in self.presets:
            return True
        del self.presets[preset_id]
        ok = self._store.save()
        print(f"Deleted preset {preset_id}" if ok else f"Preset {preset_id} deleted in memory only")
        return ok

    def load_preset(self, ps) -> bool:
        """ps: apply a stored preset. False if `ps` is not a stored preset id."""
        try:
            ps_val = int(ps)
        except (ValueError, TypeError):
            ps_val = -1
        if ps_val < 0:
            return False
        preset_id = str(ps_val)
        if preset_id not in self.presets:
            print(f"Preset {preset_id} not found")
            return False
        preset = self.presets[preset_id]
        if not preset_ok(preset):
            print(f"Preset {preset_id} is malformed and was not loaded")
            return False
        try:
            self.ps = ps_val
            # Same rules as a live state: a stored bad value must not raise.
            if "on" in preset:
                self.on = as_on(preset["on"])
            if "bri" in preset:
                self._set_bri(clamp_int(preset["bri"], 0, 255, self.bri))
            # Handle player_color shorthand (builds segments from config)
            if "player_color" in preset:
                seg_list = self._build_segments_from_player_color(preset["player_color"])
                self._apply_segments(seg_list)
            elif "seg" in preset and preset["seg"]:
                self._apply_segments(preset["seg"])
            return True
        except (TypeError, ValueError, KeyError) as e:
            print(f"Preset {preset_id} could not be loaded: {e}")
            return False

    def _set_bri(self, bri: int) -> None:
        """The WLED side of brightness: master `bri` 0-255 -> the SPI library's fraction.
        (driver.brightness_fraction is the env/config side.)"""
        self.bri = bri
        self.pixels.brightness = bri / 255.0

    def update_presets(self, presets: dict) -> tuple[list[str], bool]:
        """Bulk preset upload (see PresetStore.merge): (ignored keys, written)"""
        return self._store.merge(presets)

    def get_presets(self) -> dict[str, Any]:
        return self.presets

    # ── live mode (DDP / HTTP realtime) ──────────────────────────────────────
    def enter_live(self, source: str) -> None:
        self.live = True
        self.live_timeout = time.time() + LIVE_TIMEOUT_S
        self.live_source = source

    def expire_live(self) -> None:
        if self.live and time.time() > self.live_timeout:
            self.live = False
            self.live_source = ""

    def push_live_frame(self, colors: Sequence[Optional[tuple[int, int, int]]], source: str,
                        start: int = 0, show: bool = True) -> None:
        """Realtime pixels: enter live mode (effects pause) and write `colors` from pixel
        `start` on. A None entry leaves that pixel unchanged; past the strip end is dropped."""
        with self._lock:
            self.enter_live(source)
            for i, c in enumerate(colors):
                idx = start + i
                if idx >= self.led_count:
                    break
                if c is not None:
                    self.pixels[idx] = c
            if show:
                self.pixels.show()

    # ── state ────────────────────────────────────────────────────────────────
    def set_state(self, state: dict) -> bool:
        """Apply a WLED JSON state object. Returns False if a psave/pdel in it was
        refused or not written (the routes report that as success: false).

        ps (preset load) replaces the state and ends the request, as before. pdel and
        psave no longer swallow keys sent with them: pdel deletes, then the rest is
        applied; psave applies the rest first and then stores the result (WLED order)."""
        with self._lock:
            return self._set_state(state)

    def _set_state(self, state: dict) -> bool:
        ok = True
        if "ps" in state and self.load_preset(state["ps"]):
            return ok
        if "pdel" in state:
            ok = self.delete_preset(state["pdel"]) and ok

        if "on" in state:
            self.on = as_on(state["on"])
        if "bri" in state:
            self._set_bri(clamp_int(state["bri"], 0, 255, self.bri))

        seg_list = self._segment_payload(state)
        if seg_list is not None:
            self._apply_segments(seg_list)

        # Clear preset indicator when manually changing state
        if any(k in state for k in ["on", "bri", "fx", "sx", "ix", "col", "seg"]):
            self.ps = -1

        if "psave" in state:
            ok = self.save_preset(state["psave"], state.get("n")) and ok
        return ok

    @staticmethod
    def _segment_payload(state: dict) -> Optional[list]:
        """The segment list a state object carries: `seg` as a list or one dict, or -
        legacy - segment keys at the root. None if it carries none."""
        seg_data = state.get("seg", None)
        if seg_data is not None:
            if isinstance(seg_data, list):
                return seg_data
            if isinstance(seg_data, dict):
                return [seg_data]
            return None
        if any(k in state for k in ["fx", "sx", "ix", "col"]):
            return [state]
        return None

    def _apply_segments(self, seg_list: list) -> None:
        """Apply segment configuration with auto-division (at most max_segments: extra
        entries are dropped)"""
        seg_list = seg_list[:max_segments(self.led_count)]
        num_segs = len(seg_list)
        if num_segs == 0:
            return

        ranges = auto_segment_ranges(num_segs, self.led_count)

        while len(self.segments) < num_segs:
            self.segments.append(Segment(id=len(self.segments), stop=self.led_count))
        while len(self.segments) > num_segs:
            self.segments.pop()

        for i, seg_data in enumerate(seg_list):
            seg = self.segments[i]
            seg.id = i
            seg.start, seg.stop = ranges[i]
            # a non-object entry keeps its slot (the layout) and changes nothing - it
            # used to raise TypeError out of set_state
            if isinstance(seg_data, dict):
                self._apply_segment_fields(seg, seg_data)

    @staticmethod
    def _apply_segment_fields(seg: Segment, seg_data: dict) -> None:
        """One posted segment object onto `seg`, every value through the client rules."""
        if "on" in seg_data:
            seg.on = as_on(seg_data["on"])
        if "fx" in seg_data:
            # Parsed, not range-clamped: an unknown id has its own fallback render, and the
            # effect golden pins it (clamping -1 to 0 would select solid instead).
            seg.fx = clamp_int(seg_data["fx"], -(1 << 31), (1 << 31) - 1, seg.fx)
        if "sx" in seg_data:
            seg.sx = clamp_int(seg_data["sx"], 0, 255, seg.sx)
        if "ix" in seg_data:
            seg.ix = clamp_int(seg_data["ix"], 0, 255, seg.ix)
        col = seg_data.get("col")
        if isinstance(col, list) and col:
            # the posted list replaces the colours (as before); each entry is
            # validated, a bad one keeps that slot's current colour
            seg.col = [parse_color(c, seg.col[k] if k < len(seg.col) else [0, 0, 0, 0])
                       for k, c in enumerate(col[:3])]
        if "bri" in seg_data:
            seg.bri = clamp_int(seg_data["bri"], 0, 255, seg.bri)

    def _build_segments_from_player_color(self, player_color: list) -> list:
        """Segments for a player_color preset, laid out by the config block's zones
        (segments, player_segment, status_segment - also read as idle_segment)."""
        num_segments = self.config.get("segments", 1)
        status_cfg = status_segment_config(self.config)
        player_seg_idx = self.config.get("player_segment", 0)

        # Ensure player_color has 4 elements (RGBW)
        if len(player_color) == 3:
            player_color = player_color + [0]

        segments = []
        for i in range(num_segments):
            if i == player_seg_idx:
                segments.append({
                    "fx": 0,
                    "col": [player_color]
                })
            elif i == status_cfg.get("index"):
                # Status segment - always shows the configured status color
                status_color = status_cfg.get("color", [0, 0, 255])
                if len(status_color) == 3:
                    status_color = status_color + [0]
                segments.append({
                    "fx": status_cfg.get("effect", 0),
                    "col": [status_color]
                })
            else:
                # Other segments (if any) - default off
                segments.append({"on": False})

        return segments

    def get_state(self, verbose: bool = False) -> dict[str, Any]:
        seg_list = []
        for seg in self.segments:
            seg_list.append({
                "id": seg.id,
                "start": seg.start,
                "stop": seg.stop,
                "len": seg.length,
                "grp": 1,
                "spc": 0,
                "of": 0,
                "on": seg.on,
                "frz": self.live,  # Freeze when in live mode
                "bri": seg.bri,
                "cct": 127,
                "set": 0,
                "col": seg.col,
                "fx": seg.fx,
                "sx": seg.sx,
                "ix": seg.ix,
                "pal": 0,
                "c1": 128,
                "c2": 128,
                "c3": 16,
                "sel": seg.id == 0,
                "rev": False,
                "mi": False,
                "o1": False,
                "o2": False,
                "o3": False,
                "si": 0,
                "m12": 0
            })

        state = {
            "on": self.on,
            "bri": self.bri,
            "transition": 7,
            "ps": self.ps,
            "pl": self.pl,
            "nl": {"on": False, "dur": 60, "mode": 1, "tbri": 0, "rem": -1},
            "udpn": {"send": False, "recv": True, "sgrp": 1, "rgrp": 1},
            "lor": 1 if self.live else 0,  # Live override mode
            "mainseg": 0,
            "seg": seg_list
        }

        if verbose:
            state["ccnf"] = {"min": 0, "max": 255, "time": 0}

        return state

    def _set_all(self, r: int, g: int, b: int) -> None:
        self.pixels.fill((r, g, b))
        self.pixels.show()

    def _effect_loop(self) -> None:
        """Main effect rendering loop - renders every segment's effect (EFFECTS) per frame"""
        frame = 0
        # Per-segment effect state (keyed by segment id)
        seg_state = {}

        def get_seg_state(seg_id):
            if seg_id not in seg_state:
                seg_state[seg_id] = new_segment_state()
            return seg_state[seg_id]

        while self.running:
            try:
                with self._lock:            # one frame; never held across the sleep
                    if not self.running:    # cleanup() won the lock: do not repaint
                        break
                    self.expire_live()
                    if self.live:           # DDP/realtime owns the pixels
                        delay, rendered = 0.02, False
                    elif not self.on:
                        self._set_all(0, 0, 0)
                        delay, rendered = 0.05, False
                    else:
                        delay, rendered = self._render_frame(frame, get_seg_state), True
                time.sleep(delay)
                if rendered:
                    frame += 1

            except Exception as e:
                print(f"Effect loop error: {e}")
                time.sleep(0.1)

    def _render_frame(self, frame: int, get_seg_state: SegStateFn) -> float:
        """Render every segment once and show(); returns the fastest effect's delay."""
        min_delay = MAX_FRAME_S
        for seg in self.segments:
            if not seg.on:
                set_range(self.pixels, seg.start, seg.stop, 0, 0, 0)
                continue

            # Segment colors are read (and the per-segment state created) for
            # every segment before its effect runs, whether it uses them or not.
            cols = (seg.rgb(0), seg.rgb(1), seg.rgb(2))
            delay = max(MIN_FRAME_S, (256 - seg.sx) / SPEED_DIVISOR)
            min_delay = min(min_delay, delay)
            ss = get_seg_state(seg.id)

            EFFECTS.get(seg.fx, fx_unknown)(self.pixels, seg, ss, frame, cols)

            # Per-segment bri (WLED): scale this range after the effect.
            # Master `self.bri` is a separate global on pixels.brightness.
            start, stop = seg.start, seg.stop
            if 0 <= seg.bri < 255 and stop - start > 0:
                scale = seg.bri / 255.0
                for i in range(start, stop):
                    pr, pg, pb = self.pixels[i]
                    self.pixels[i] = (int(pr * scale), int(pg * scale), int(pb * scale))

        self.pixels.show()
        return min_delay

    def cleanup(self) -> None:
        """Turn off LEDs and stop effect loop"""
        self.running = False
        time.sleep(0.1)
        with self._lock:
            self._set_all(0, 0, 0)

    @property
    def presets_file(self) -> str:
        return self._store.path
