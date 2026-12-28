"""Zone layout + payload composition.

Discovery order: the shim's /json/cfg `zones` echo (single source of truth, shared
with autodarts mode) -> SEGMENTS/PLAYER_SEGMENT/STATUS_SEGMENT env keys (real WLED)
-> None = whole-strip single zone, exactly the pre-zones bridge.

The shim auto-divides the strip evenly by the LENGTH of a posted seg list, so every
payload carries the FULL segment list — partial updates are not a thing."""
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Optional

from ocd_wled.config import Config

State = dict[str, Any]          # a WLED /json/state payload
OFF: State = {"on": False}      # the whole strip dark; every other payload switches it on again


@dataclass(frozen=True)
class Layout:
    segments: int
    player: int          # player-zone segment index
    status: int          # status-zone segment index (the shim's status_segment)


def hex_to_rgb(hexstr: object) -> Optional[list[int]]:
    """'#rrggbb' -> [r, g, b]; None on anything else (bad data must not kill the lights)."""
    if not (isinstance(hexstr, str) and len(hexstr) == 7 and hexstr[0] == "#"):
        return None
    try:
        return [int(hexstr[i:i + 2], 16) for i in (1, 3, 5)]
    except ValueError:
        return None


# Hard cap on the player-zone paint: full player color washed out the status arc.
# Applied only when composing the zoned payload — stored player_rgb stays the game's
# true hex so identity comparisons and tests can still key on it.
# Hard cap is per-segment WLED `bri` so EVERY effect on that arc — solid AND
# the win rainbow — is clamped. Do not also scale RGB or it double-dims.
PLAYER_BRIGHTNESS_PCT = 20
PLAYER_SEG_BRI = max(1, min(255, 255 * PLAYER_BRIGHTNESS_PCT // 100))  # 51


def _valid(n: int, player: int, status: int) -> bool:
    return n >= 2 and 0 <= player < n and 0 <= status < n and player != status


def layout_from_cfg(cfg_json: Optional[dict]) -> Optional[Layout]:
    z = (cfg_json or {}).get("zones") or {}
    try:
        n, player = int(z["segments"]), int(z["player_segment"])
        # status_segment is the current name; older shims only send idle_segment
        status = int((z.get("status_segment") or z["idle_segment"])["index"])
    except (KeyError, TypeError, ValueError):
        return None
    return Layout(n, player, status) if _valid(n, player, status) else None


def layout_from_env(cfg: Config) -> Optional[Layout]:
    n, player, status = cfg.segments, cfg.player_segment, cfg.status_segment
    if n is None or player is None or status is None:
        return None
    if not _valid(n, player, status):
        return None
    return Layout(n, player, status)


def _http_get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=2.0) as r:
        return json.loads(r.read().decode())


def _once_it_listens(get: Callable[[str], dict], url: str, sleep: Callable[[float], None]) -> dict:
    """The answer, with a few more tries while nothing listens there yet. Only then: a wrong
    address or a strip that is switched off does not start answering by itself."""
    for _ in range(LAYOUT_TRIES - 1):
        try:
            return get(url)
        except urllib.error.URLError as e:
            if not isinstance(e.reason, ConnectionRefusedError):
                raise
            sleep(LAYOUT_RETRY_S)
    return get(url)


# A strip program that starts together with this one refuses for about a second.
LAYOUT_TRIES = 5
LAYOUT_RETRY_S = 1.0


def fetch_layout(cfg: Config, get_fn: Optional[Callable[[str], dict]] = None,
                 sleep: Callable[[float], None] = time.sleep) -> Optional[Layout]:
    """Never raises: layout discovery is best-effort; the fallback is today's behavior."""
    get = get_fn or _http_get_json
    try:
        lay = layout_from_cfg(_once_it_listens(get, cfg.wled_url + "/json/cfg", sleep))
        if lay is not None:
            return lay
    except Exception as e:
        # Normal for a foreign WLED without the shim's zones echo — but also what a wrong
        # WLED_URL looks like, so say it once per (re)connect instead of nothing.
        print("[ocd-wled] no zone layout from %s/json/cfg (%s) — using env/whole-strip"
              % (cfg.wled_url, e), flush=True)
    return layout_from_env(cfg)


class ZoneRenderer:
    """Builds /json/state payloads. layout None -> whole-strip (the pre-zones bridge,
    and the graceful degrade when a foreign WLED has no zones). player None -> status()
    is ALSO whole-strip: with no known thrower color, a zoned status strip would show a
    lie — this is exactly what an old trainer without player_color produces.
    rainbow() is the exception and stays zoned whenever a layout exists: it shows no
    thrower colour, and keeping the player arc at PLAYER_SEG_BRI is its point (see there)."""

    def __init__(self, cfg: Config, layout: Optional[Layout] = None):
        self.cfg = cfg
        self.layout = layout
        self.player_rgb = None

    def set_layout(self, layout: Optional[Layout]):
        self.layout = layout

    def set_player(self, rgb: Optional[list[int]]):
        self.player_rgb = rgb

    def _whole(self, seg: dict) -> State:
        # The one segment says `on` and `bri` itself. The shim keeps a segment's own values
        # until it is told otherwise, and after zoned play segment 0 is the 20 % player arc
        # or a dark arc: a whole-strip state that named neither inherited that, so idle came
        # back dim or dark after the first game.
        return {"on": True, "bri": self.cfg.brightness, "seg": [{"on": True, "bri": 255, **seg}]}

    def status(self, color: list[int], *, dim: bool = True) -> State:
        """Paint the status zone (player zone unchanged).

        Steady phase colors are dimmed: full-brightness green/yellow on the status
        arc is distracting. Verdict flashes must NOT be dimmed — half-white /
        half-red next to a full-bright player segment reads as "nothing flashed"
        even though the shim was POSTed on every dart. Pass dim=False for moments
        (dart_landed / throw). Whole-strip mode stays full."""
        if self.layout is None or self.player_rgb is None:
            return self._whole({"fx": 0, "col": [list(color)]})
        paint = [c // 2 for c in color] if dim else list(color)
        segs = []
        for i in range(self.layout.segments):
            if i == self.layout.player:
                segs.append({"fx": 0, "col": [list(self.player_rgb)], "bri": PLAYER_SEG_BRI})
            elif i == self.layout.status:
                segs.append({"fx": 0, "col": [paint]})
            else:
                segs.append({"on": False})
        return {"on": True, "bri": self.cfg.brightness, "seg": segs}

    def idle(self) -> State:
        return self._whole({"fx": 0, "col": [list(self.cfg.idle_color)]})

    def rainbow(self) -> State:
        # Win animation stays zoned: status/full-strip effects can go bright, the
        # player arc stays at PLAYER_SEG_BRI (a whole-strip rainbow at full then
        # snapping back invented a start-of-leg bounce). Zoned even with no player
        # colour (nothing thrower-specific is shown) - pinned by a test.
        if self.layout is None:
            return self._whole({"fx": 9, "col": [[255, 0, 0]]})
        segs = []
        for i in range(self.layout.segments):
            if i == self.layout.player:
                segs.append({"fx": 9, "col": [[255, 0, 0]], "bri": PLAYER_SEG_BRI})
            elif i == self.layout.status:
                segs.append({"fx": 9, "col": [[255, 0, 0]]})
            else:
                segs.append({"on": False})
        return {"on": True, "bri": self.cfg.brightness, "seg": segs}
