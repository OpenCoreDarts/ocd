"""Bridge config from the environment (systemd EnvironmentFile=/etc/ocd-wled.conf).
Defaults target one Pi running both trainer (:8788) and a WLED-compatible service (:80)."""
import math
import os
from dataclasses import dataclass
from typing import Mapping, Optional
from urllib.parse import urlsplit


# The board repeats its `board_wake` at most every 30 s, because the strip is still lit from the
# last one. A strip that went dark sooner than that would miss the next.
MIN_IDLE_OFF_MIN = 1.0


@dataclass(frozen=True)
class Config:
    trainer_url: str = "http://localhost:8788"
    wled_url: str = "http://localhost"
    brightness: int = 128
    idle_color: tuple[int, int, int] = (255, 140, 0)
    idle_off_min: float = 10.0              # dark after this many minutes without a game; 0 = never
    segments: Optional[int] = None          # zone-layout fallback for a real WLED device;
    player_segment: Optional[int] = None    # normally the shim's /json/cfg zones echo wins
    status_segment: Optional[int] = None
    # Verdict flash and win-celebration lengths. DT_* because the TRAINER reads the same
    # variables (params._ANCHOR_FLASH_GUARD_S / _CELEBRATE_GUARD_S guard their windows), so
    # one config.env line tunes both sides of the contract.
    flash_s: float = 1.5
    celebrate_s: float = 2.5


def _http_url(env: Mapping[str, str], key: str, default: str) -> str:
    """The bridge urlopen()s these: only http(s) URLs, so a typo (or file:///...) in the
    config file is a clear startup error, not a urllib surprise later."""
    url = env.get(key, default).rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise SystemExit("ocd-wled: %s must be an http:// or https:// URL, got %r" % (key, url))
    return url


def from_env(env: Optional[Mapping[str, str]] = None) -> Config:
    env = os.environ if env is None else env
    try:
        idle = tuple(int(x) for x in env.get("IDLE_COLOR", "255,140,0").split(","))
        if len(idle) != 3:
            raise ValueError
    except ValueError:
        raise SystemExit("ocd-wled: IDLE_COLOR must be R,G,B (0-255)")
    try:
        bri = int(env.get("BRIGHTNESS", "128"))
    except ValueError:
        raise SystemExit("ocd-wled: BRIGHTNESS must be an integer 0-255")

    def _seconds(key, default):
        v = env.get(key)
        if v in (None, ""):
            return default
        try:
            return float(v)
        except ValueError:
            raise SystemExit("ocd-wled: %s must be a number of seconds" % key)

    def _minutes(key, default):
        v = env.get(key)
        if v in (None, ""):
            return default
        try:
            n = float(v)
            if not math.isfinite(n) or n < 0:
                raise ValueError
        except ValueError:
            raise SystemExit("ocd-wled: %s must be a number of minutes, 0 = never" % key)
        return max(n, MIN_IDLE_OFF_MIN) if n else 0.0

    def _opt_int(key):
        v = env.get(key)
        if v in (None, ""):
            return None
        try:
            return int(v)
        except ValueError:
            raise SystemExit("ocd-wled: %s must be an integer" % key)

    return Config(trainer_url=_http_url(env, "TRAINER_URL", "http://localhost:8788"),
                  wled_url=_http_url(env, "WLED_URL", "http://localhost"),
                  brightness=bri, idle_color=idle,
                  idle_off_min=_minutes("IDLE_OFF_MIN", 10.0),
                  segments=_opt_int("SEGMENTS"),
                  player_segment=_opt_int("PLAYER_SEGMENT"),
                  status_segment=_opt_int("STATUS_SEGMENT"),
                  flash_s=_seconds("DT_LED_FLASH_S", 1.5),
                  celebrate_s=_seconds("DT_LED_CELEBRATE_S", 2.5))
