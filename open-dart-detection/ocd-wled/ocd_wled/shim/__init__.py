"""ocd_wled.shim - the WLED-compatible LED server for a strip on the Pi's SPI.

Run it with `python3 -m ocd_wled.shim`.

    driver    - env config (WLED_LED_COUNT / WLED_BRIGHTNESS / WLED_PORT / WLED_BIND), SPI encoding
    segments  - Segment, even auto-division, the clamp rule for client numbers
    effects   - the 102 WLED effects, one render function per id (EFFECTS)
    presets   - presets.json store (never overwrites a file it could not read)
    ddp       - DDP realtime UDP server
    shim      - WLEDShimPi5: state, presets verbs, live mode, effect loop
    api       - the FastAPI app (WLED JSON API, /win, /ws) and main()
"""
