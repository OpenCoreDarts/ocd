"""The FastAPI app: WLED JSON API, legacy /win, /ws, and main()."""
import inspect
import json
import socket
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator, Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Response

from .ddp import DDP_PORT
from .driver import bind_from_env, led_count_from_env, port_from_env
from .effects import WLED_EFFECT_LIST
from .guard import RequestGuard
from .presets import status_segment_config
from .segments import MAX_SEGMENTS, clamp_int, max_segments, parse_color  # noqa: F401  (MAX_SEGMENTS: re-export)
from .shim import WLEDShimPi5

# Fake device identity shared by /json/info, /json/si, /json/cfg and /json/nodes
DEVICE_NAME = "ocd-wled"
WLED_VERSION = "0.14.0-shim-pi5"
WLED_VID = 2312190  # WLED version ID
PALETTES = ["Default", "Random Cycle", "Primary Color", "Based on Primary", "Set Colors", "Based on Set", "Party", "Cloud", "Lava", "Ocean", "Forest", "Rainbow", "Rainbow Bands"]

shim: Optional[WLEDShimPi5] = None  # set by lifespan() before any request is served


def _shim() -> WLEDShimPi5:
    """The running shim. lifespan() sets it before uvicorn serves a request, so None
    here is a startup bug - say so instead of an AttributeError on None."""
    if shim is None:
        raise RuntimeError("WLED shim not started (lifespan did not run)")
    return shim


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    global shim
    shim = WLEDShimPi5()
    print(f"WLED Shim started - {shim.led_count} LEDs on SPI (GPIO10)")
    yield
    if shim:
        shim.cleanup()


def _create_app() -> FastAPI:
    title = "ocd-wled"
    if "lifespan" in inspect.signature(FastAPI).parameters:
        return FastAPI(title=title, lifespan=lifespan)
    # FastAPI < 0.93 (e.g. Debian bookworm's apt 0.92) has no lifespan kwarg and would
    # silently swallow it - never construct the shim. Its Starlette router takes the
    # same async context manager.
    app = FastAPI(title=title)
    app.router.lifespan_context = lifespan
    return app


app = RequestGuard(_create_app())


def _device_info() -> dict[str, Any]:
    """The one fake device descriptor behind /json/info, /json/si and /json"""
    shim = _shim()
    live = shim.live
    live_src = shim.live_source if live else ""
    n = shim.led_count
    return {
        "ver": WLED_VERSION,
        "vid": WLED_VID,
        "leds": {"count": n, "rgbw": False, "pwr": 0, "fps": 30, "maxpwr": 850, "maxseg": max_segments(n),
                 "seglc": [n], "lc": n, "wv": 0, "cct": 0},
        "str": False,
        "name": DEVICE_NAME,
        "arch": "pi5-spi",
        "core": "Pi5",
        "lwip": 0,
        "freeheap": 100000,
        "uptime": int(time.time() % 86400),
        "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "opt": 127,
        "brand": "WLED-Shim",
        "product": "ocd-wled",
        "mac": "000000000000",
        "ip": "127.0.0.1",
        "wifi": {"signal": 100, "rssi": -50, "bssid": "00:00:00:00:00:00", "channel": 1},
        "fs": {"u": 0, "t": 0, "pmt": 0},
        "ndc": 0,
        "fxcount": len(WLED_EFFECT_LIST),
        "palcount": len(PALETTES),
        "cpalcount": 0,
        "maps": [],
        "live": live,
        "liveseg": 0 if live else -1,
        "lm": live_src,
        "lip": live_src.split(":")[0] if live_src else "",
        "ws": 1,
        "udpport": DDP_PORT
    }


@app.get("/json/eff")
async def get_effects() -> list[str]:
    return WLED_EFFECT_LIST

@app.get("/json/state")
async def get_state(v: bool = False) -> dict[str, Any]:
    shim = _shim()
    return shim.get_state(verbose=v)

def _apply_state(state: dict) -> bool:
    """Apply a state object. A malformed stored preset must not 500 the route."""
    try:
        return _shim().set_state(state)
    except (TypeError, ValueError, KeyError) as e:
        print(f"State error: {e}")
        return False


@app.post("/json/state")
async def set_state(state: dict) -> dict[str, Any]:
    return {"success": _apply_state(state)}

@app.get("/json")
async def get_full(v: bool = False) -> dict[str, Any]:
    """Get full WLED info (state + info + effects)"""
    shim = _shim()
    return {
        "state": shim.get_state(verbose=v),
        "info": _device_info(),
        "effects": WLED_EFFECT_LIST,
        "palettes": PALETTES
    }

@app.get("/json/info")
async def get_info() -> dict[str, Any]:
    return _device_info()

@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    shim = _shim()
    print(f"WebSocket connection attempt from {ws.client}")
    try:
        await ws.accept()
        await ws.send_json(shim.get_state())
        while True:
            try:
                msg = json.loads(await ws.receive_text())
            except json.JSONDecodeError as e:
                print(f"WebSocket JSON error: {e}")
                await ws.send_json({"error": "Invalid JSON"})
                continue
            if not isinstance(msg, dict):    # valid JSON, but not a state object: used to
                await ws.send_json({"error": "Expected a JSON object"})   # drop the socket
                continue
            try:
                shim.set_state(msg)
                await ws.send_json(shim.get_state())
            except (TypeError, ValueError, KeyError) as e:
                print(f"WebSocket state error: {e}")
                await ws.send_json({"error": "Could not apply that state"})
    except WebSocketDisconnect:
        print("WebSocket disconnected")
    except (RuntimeError, OSError) as e:
        # sending on a socket the client already dropped (Starlette raises RuntimeError,
        # uvicorn's ClientDisconnected is an OSError); anything else is a bug: let it show
        print(f"WebSocket error: {e}")


# Additional endpoint that some WLED clients use
@app.post("/json")
async def post_json(state: dict) -> dict[str, Any]:
    """Alternative POST endpoint for state updates"""
    ok = _apply_state(state["state"] if "state" in state else state)
    return {"success": ok, "state": _shim().get_state()}


@app.get("/json/pal")
async def get_palettes() -> list[str]:
    return PALETTES

@app.get("/presets.json")
async def get_presets() -> dict[str, Any]:
    shim = _shim()
    return shim.get_presets()


@app.post("/presets.json")
async def save_presets(presets: dict) -> dict[str, Any]:
    """Save presets: a psave/pdel command, or a bulk {id: preset} merge. `success` is
    whether presets.json was written; a bulk upload also lists the keys it refused."""
    shim = _shim()
    if "psave" in presets or "pdel" in presets:
        return {"success": _apply_state(presets)}
    ignored, ok = shim.update_presets(presets)
    return {"success": ok, "ignored": ignored}


# ═══════════════════════════════════════════════════════════════════════════
# Additional WLED API Endpoints (for full compatibility)
# ═══════════════════════════════════════════════════════════════════════════

@app.get("/json/si")
async def get_state_info() -> dict[str, Any]:
    """Combined state+info endpoint (used by many WLED apps)"""
    shim = _shim()
    return {"state": shim.get_state(), "info": _device_info()}


# /json/fxdata slider metadata by effect name: "effect;param1;param2;colors" - "!" is the
# default label, the trailing number the colour slots used. Unlisted -> FXDATA_DEFAULT.
FXDATA_DEFAULT = "!;!;!;1"  # Speed, Intensity, 1 color
FXDATA = {
    "solid": "!;",  # No sliders for solid
    **dict.fromkeys(("blink", "breathe", "strobe", "strobe mega"), "!;!;"),  # Speed only
    **dict.fromkeys(("rainbow", "colorloop", "palette", "colorwaves"), "!;!;!"),  # Speed, Intensity
    **dict.fromkeys(("fire flicker", "fire 2012", "candle"), "!;Cooling;Sparking;1"),
    **dict.fromkeys(("meteor", "meteor smooth"), "!;!;Trail;1"),
    **dict.fromkeys(("fireworks", "fireworks starburst", "fireworks 1d"), "!;Gravity;Trails;1"),
    **dict.fromkeys(("bouncing balls", "popcorn"), "!;Gravity;!;1"),
    **dict.fromkeys(("ripple", "ripple rainbow"), "!;!;Wave;1"),
}


@app.get("/json/fxdata")
async def get_effect_data() -> list[str]:
    return [FXDATA.get(name, FXDATA_DEFAULT) for name in WLED_EFFECT_LIST]


@app.get("/json/cfg")
async def get_config() -> dict[str, Any]:
    shim = _shim()
    return {
        "rev": [1, 0],  # Config revision
        "vid": WLED_VID,
        "id": {
            "mdns": "ocd-wled",
            "name": DEVICE_NAME,
            "inv": "Darts LED Ring"
        },
        "nw": {
            "ins": [{
                "ssid": "N/A",
                "pskl": 0,
                "ip": [0, 0, 0, 0],
                "gw": [0, 0, 0, 0],
                "sn": [255, 255, 255, 0]
            }]
        },
        "ap": {
            "ssid": "WLED-Shim",
            "pskl": 0,
            "chan": 1,
            "hide": 0,
            "behav": 0,
            "ip": [4, 3, 2, 1]
        },
        "wifi": {"sleep": False},
        "hw": {
            "led": {
                "total": shim.led_count,
                "maxpwr": 850,
                "ledma": 55,
                "cct": False,
                "cr": False,
                "cb": 0,
                "fps": 30,
                "rgbwm": 0,
                "ld": False,
                "ins": [{
                    "start": 0,
                    "len": shim.led_count,
                    "pin": [10],
                    "order": 0,
                    "rev": False,
                    "skip": 0,
                    "type": 22,  # WS2812B
                    "ref": False,
                    "rgbwm": 0,
                    "freq": 0
                }]
            },
            "btn": {"max": 0, "ins": []},
            "ir": {"pin": -1, "type": 0},
            "relay": {"pin": -1, "rev": False}
        },
        "light": {
            "scale-bri": 100,
            "pal-mode": 0,
            "aseg": False,
            "gc": {"bri": 1.0, "col": 1.0, "val": 1.0},
            "tr": {"mode": True, "dur": 7, "pal": 0, "rpc": 0},
            "nl": {"mode": 1, "dur": 60, "tbri": 0, "macro": 0}
        },
        "def": {"ps": 0, "on": True, "bri": 128},
        "if": {
            "sync": {
                "port0": 21324,
                "port1": 65506,
                "recv": {"bri": True, "col": True, "fx": True, "grp": 1, "seg": False, "sb": False},
                "send": {"dir": False, "btn": False, "va": False, "hue": False, "macro": False, "grp": 1, "ret": 0}
            },
            "nodes": {"list": True, "bcast": True},
            "live": {"en": True, "mso": False, "port": 5568, "mc": False, "dmx": {"addr": 1, "mode": 4, "eu": 12}},
            "va": {"alexa": False, "macros": [0, 0], "p": 80}
        },
        "remote": {"remote_enabled": False},
        "ol": {"clock": 0, "cntdwn": False},
        "timers": {"cntdwn": {"goal": [0, 0, 0, 0, 0, 0], "macro": 0}, "ins": []},
        "ota": {"lock": False, "lock-wifi": False, "pskl": 0, "aota": 32},
        "um": {},
        # Custom (not real WLED): the zone layout from presets.json's config block, so the
        # ocd-wled bridge mirrors the same player and status halves. Real WLED
        # lacks this key, and the bridge falls back to env.
        "zones": _zones(shim.config)
    }


def _zones(config: dict[str, Any]) -> dict[str, Any]:
    """The /json/cfg zones echo. The status zone is sent under BOTH names: status_segment
    (the name now) and idle_segment, which every ocd-wled released so far reads."""
    zones = {k: config[k] for k in ("segments", "player_segment") if k in config}
    if "status_segment" in config or "idle_segment" in config:
        status = status_segment_config(config)
        zones["status_segment"] = status
        zones["idle_segment"] = status
    return zones



@app.get("/json/live")
async def get_live_leds() -> dict[str, Any]:
    """Get current LED values (live view)"""
    shim = _shim()
    leds = []
    for i in range(min(shim.led_count, len(shim.pixels))):
        pixel = shim.pixels[i]
        leds.append(f"{pixel[0]:02x}{pixel[1]:02x}{pixel[2]:02x}")
    return {
        "leds": leds,
        "n": shim.led_count,
        "live": shim.live
    }


@app.post("/json/live")
async def set_live_leds(data: dict) -> dict[str, Any]:
    """Set LED values directly (live/preview mode)"""
    shim = _shim()
    leds = data.get("leds", [])
    if leds:
        # "RRGGBB" or [r, g, b] (segments.parse_color); an unparseable entry leaves that
        # pixel as it was (a bad hex used to 500, a bad list reached the buffer raw)
        colors: list[tuple[int, int, int] | None] = []
        for led in leds[:shim.led_count]:
            parsed = parse_color(led, None)
            if parsed is None:
                colors.append(None)
            else:
                colors.append((parsed[0], parsed[1], parsed[2]))
        shim.push_live_frame(colors, source="HTTP")

    return {"success": True}


@app.get("/json/net")
async def get_network_info() -> dict[str, Any]:
    try:
        hostname = socket.gethostname()
        # UDP connect sends nothing; it only picks the outbound interface's address
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        local_ip = s.getsockname()[0]
        s.close()
    except OSError:
        hostname = "ocd-wled"
        local_ip = "127.0.0.1"

    return {
        "ip": local_ip,
        "gw": "0.0.0.0",
        "sub": "255.255.255.0",
        "dns1": "0.0.0.0",
        "hostname": hostname,
        "mac": "00:00:00:00:00:00"
    }


@app.get("/json/nodes")
async def get_nodes() -> dict[str, Any]:
    shim = _shim()
    return {
        "nodes": [{
            "name": DEVICE_NAME,
            "ip": "127.0.0.1",
            "type": 82,  # Pi5 shim type
            "vid": WLED_VID,
            "lc": shim.led_count,
            "fxcount": len(WLED_EFFECT_LIST),
            "palcount": len(PALETTES)
        }]
    }


@app.get("/json/palettes")
async def get_palettes_full() -> list[str]:
    """Full palette information (alias for /json/pal)"""
    return PALETTES


WinRGB = tuple[Optional[int], Optional[int], Optional[int]]


def _win_on(T: Optional[int], on: bool) -> Optional[bool]:
    """T=0 off, 1 on, 2 toggle; anything else (or absent): no change."""
    return {0: False, 1: True, 2: not on}.get(T) if T is not None else None


def _win_colours(main_col: list[list[int]], rgb1: WinRGB, rgb2: WinRGB) -> list[list[int]]:
    """R/G/B onto the primary, R2/G2/B2 onto the secondary, starting from ALL current
    colours: R2 alone used to zero the secondary's other channels and the third colour."""
    col = [list(c) for c in (main_col + [[0, 0, 0, 0]] * 3)[:3]]
    for slot, vals in ((0, rgb1), (1, rgb2)):
        for ch, v in enumerate(vals):
            if v is not None:
                col[slot][ch] = clamp_int(v, 0, 255, col[slot][ch])
    return col


def _win_state_update(shim: WLEDShimPi5, T: Optional[int], A: Optional[int], FX: Optional[int],
                      SX: Optional[int], IX: Optional[int], rgb1: WinRGB, rgb2: WinRGB) -> dict[str, Any]:
    """/win query -> a WLED state object acting on the main segment (0) only, like WLED's.
    It used to post a one-entry seg list, which the auto-division turned into ONE segment
    over the whole strip - collapsing the player/status zones."""
    state_update: dict[str, Any] = {}
    seg_update: dict[str, Any] = {}
    on = _win_on(T, shim.on)
    if on is not None:
        state_update["on"] = on
    if A is not None:
        state_update["bri"] = clamp_int(A, 0, 255, shim.bri)
    for key, v in (("fx", FX), ("sx", SX), ("ix", IX)):
        if v is not None:
            seg_update[key] = v
    if any(v is not None for v in rgb1 + rgb2):
        seg_update["col"] = _win_colours(shim.segments[0].col, rgb1, rgb2)
    if seg_update:
        # the full-length seg list keeps the layout; {} leaves a segment as is
        state_update["seg"] = [seg_update] + [{} for _ in shim.segments[1:]]
    return state_update


def _win_xml(shim: WLEDShimPi5) -> str:
    main = shim.segments[0]
    p, q = main.rgb(0), main.rgb(1)
    return f"""<?xml version="1.0" ?>
<vs><ac>{shim.bri}</ac><cl>{p[0]}</cl><cl>{p[1]}</cl><cl>{p[2]}</cl><cs>{q[0]}</cs><cs>{q[1]}</cs><cs>{q[2]}</cs><ns>0</ns><nr>0</nr><nl>0</nl><nf>0</nf><nd>0</nd><nt>0</nt><fx>{main.fx}</fx><sx>{main.sx}</sx><ix>{main.ix}</ix><fp>0</fp><wv>-1</wv><ws>0</ws><ps>-1</ps><cy>0</cy><ds>{DEVICE_NAME}</ds><ss>0</ss></vs>"""


@app.get("/win")
async def win_api(
    T: Optional[int] = None,  # Toggle on/off (0=off, 1=on, 2=toggle)
    A: Optional[int] = None,  # Master brightness (0-255)
    FX: Optional[int] = None, # Effect ID
    SX: Optional[int] = None, # Effect speed
    IX: Optional[int] = None, # Effect intensity
    R: Optional[int] = None,  # Primary red
    G: Optional[int] = None,  # Primary green
    B: Optional[int] = None,  # Primary blue
    R2: Optional[int] = None, # Secondary red
    G2: Optional[int] = None, # Secondary green
    B2: Optional[int] = None, # Secondary blue
) -> Response:
    """Legacy WLED HTTP API: applies the query, answers WLED's XML state.

    GET changes state, as WLED does. The Host check still applies.
    """
    shim = _shim()
    state_update = _win_state_update(shim, T, A, FX, SX, IX, (R, G, B), (R2, G2, B2))
    if state_update:
        _apply_state(state_update)
    return Response(content=_win_xml(shim), media_type="application/xml")


@app.api_route("/json", methods=["PUT"])
async def put_json(state: dict) -> dict[str, Any]:
    """PUT endpoint for state updates (some clients use PUT)"""
    return await post_json(state)


def main() -> None:
    """Entry point (`python3 -m ocd_wled.shim`).

    Shutdown is uvicorn's: on SIGTERM/SIGINT it runs the lifespan shutdown, which turns
    the LEDs off (shim.cleanup) - the one shutdown path. A second handler used to run
    cleanup again, because uvicorn re-raises the signal after its shutdown. A re-raised
    SIGTERM now ends the process by signal (systemd counts that as a clean stop); Ctrl-C
    is quiet."""
    # Imported here on purpose: only main() runs a server. Importing the app (tests)
    # must not require uvicorn itself.
    import uvicorn
    port = port_from_env()
    bind = bind_from_env()
    print("╔════════════════════════════════════════════════════════════╗")
    print("║  ocd-wled shim (Pi 5, SPI)                                 ║")
    print("╠════════════════════════════════════════════════════════════╣")
    print("║  LED Pin:    GPIO10 (SPI MOSI, Pin 19)                     ║")
    print(f"║  LED Count:  {led_count_from_env():<46}║")
    print(f"║  Bind:       {bind:<46}║")
    print(f"║  HTTP Port:  {port:<46}║")
    print(f"║  DDP Port:   {DDP_PORT} (UDP realtime control)                   ║")
    print(f"║  Effects:    {len(WLED_EFFECT_LIST)} (full WLED compatibility)                ║")
    print("╚════════════════════════════════════════════════════════════╝")
    try:
        uvicorn.run(app, host=bind, port=port)
    except KeyboardInterrupt:   # uvicorn re-raises SIGINT after its graceful shutdown
        print("WLED Shim stopped (Ctrl-C)")

