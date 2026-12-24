"""Write the decoder-canary JPEGs: synthetic board scenes, camera JPEG structure.

The six files match the cameras' MJPEG: 1280x720 baseline SOF0, 4:2:2 sampling
(Y 2x1, chroma 1x1), the camera quantisation tables, standard Huffman tables,
no restart interval, no APP markers. Same bytes every run.
"""
from __future__ import annotations

import io
import struct
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent

# Copied from the camera frames this canary replaces. JPEG DQT order (zigzag).
DQT_LUMA = [
    11, 7, 7, 11, 7, 7, 11, 11, 11, 11, 14, 11, 11, 14, 18, 29,
    18, 18, 14, 14, 18, 36, 25, 25, 21, 29, 43, 36, 43, 43, 39, 36,
    39, 39, 47, 50, 64, 57, 47, 50, 61, 50, 39, 39, 57, 79, 57, 61,
    68, 72, 75, 75, 75, 43, 54, 82, 86, 79, 72, 86, 64, 72, 75, 72,
]
DQT_CHROMA = [
    11, 14, 14, 18, 14, 18, 32, 18, 18, 32, 72, 47, 39, 47, 72, 72,
    72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72,
    72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72,
    72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72, 72,
]

# Board millimetres, same convention as calibration.board_model.
SECTOR_ORDER = [20, 1, 18, 4, 13, 6, 10, 15, 2, 17, 3, 19, 7, 16, 8, 11, 14, 9, 12, 5]
R_BULL = 6.35
R_25 = 15.9
R_TI = 99.0
R_TO = 107.0
R_DI = 162.0
R_DO = 170.0
R_BOARD = 225.0

W, H = 1280, 720


def _unshift_dqt(zigzag):
    """Pillow wants natural order; JPEG stores DQT in zigzag order."""
    zz = [
        0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
        12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
        35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
        58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63,
    ]
    out = [0] * 64
    for i, z in enumerate(zz):
        out[z] = zigzag[i]
    return out


def _render(cam: int, dart: bool) -> np.ndarray:
    """A 1280x720 board-like scene. Each camera is shifted so the six frames differ."""
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = (28, 32, 30)
    cx = 640 + (cam - 1) * 18
    cy = 360 + (cam - 1) * 8
    scale = 1.55  # px per mm, board fills the frame
    yy, xx = np.mgrid[0:H, 0:W]
    dx = (xx - cx) / scale
    dy = (cy - yy) / scale
    r = np.sqrt(dx * dx + dy * dy)
    ang = np.degrees(np.arctan2(dy, dx))
    idx = np.mod(np.round((90.0 - ang) / 18.0), 20).astype(np.int32)
    sector = np.take(np.array(SECTOR_ORDER, np.int32), idx)
    dark = (sector % 2) == 0
    rgb = img
    board = r <= R_BOARD
    single = board & (r > R_25) & ~(((r > R_TI) & (r <= R_TO)) | ((r > R_DI) & (r <= R_DO)))
    triple = (r > R_TI) & (r <= R_TO)
    double = (r > R_DI) & (r <= R_DO)
    rgb[single & dark] = (40, 40, 40)
    rgb[single & ~dark] = (210, 200, 170)
    rgb[triple & dark] = (30, 90, 40)
    rgb[triple & ~dark] = (40, 40, 160)
    rgb[double & dark] = (30, 90, 40)
    rgb[double & ~dark] = (40, 40, 160)
    rgb[(r <= R_25) & (r > R_BULL)] = (40, 40, 160)
    rgb[r <= R_BULL] = (30, 90, 40)
    # wires
    for rad in (R_BULL, R_25, R_TI, R_TO, R_DI, R_DO):
        ring = np.abs(r - rad) < 0.7
        rgb[ring] = (180, 180, 180)
    for k in range(20):
        a = np.radians(90.0 - (k + 0.5) * 18.0)
        # distance to the sector ray
        rx, ry = np.cos(a), np.sin(a)
        dist = np.abs(dx * ry - dy * rx)
        wire = (dist < 0.6) & (r <= R_DO) & (r >= R_25)
        rgb[wire] = (180, 180, 180)
    if dart:
        # a dark shaft toward the 20 bed
        tip_x = cx
        tip_y = int(cy - 80 * scale / 1.55)
        for t in range(90):
            x = tip_x + t // 8
            y = tip_y - t
            if 0 <= x < W and 0 <= y < H:
                rgb[max(0, y - 1):min(H, y + 2), max(0, x - 1):min(W, x + 2)] = (12, 12, 12)
    return rgb


def _encode(rgb: np.ndarray) -> bytes:
    im = Image.fromarray(rgb, mode="RGB")
    buf = io.BytesIO()
    im.save(
        buf,
        format="JPEG",
        subsampling=1,  # 4:2:2, same as the cameras
        qtables=[_unshift_dqt(DQT_LUMA), _unshift_dqt(DQT_CHROMA)],
        optimize=False,
        progressive=False,
    )
    return _camera_markers(buf.getvalue())


def _dht_camera_order(payload: bytes) -> bytes:
    """Camera DHT order: DC luma, DC chroma, AC luma, AC chroma."""
    tables = {}
    o = 0
    while o < len(payload):
        tc_th = payload[o]
        bits = payload[o + 1:o + 17]
        n = sum(bits)
        tables[tc_th] = payload[o:o + 17 + n]
        o += 17 + n
    order = (0x00, 0x01, 0x10, 0x11)
    if set(tables) != set(order):
        raise SystemExit("encoder Huffman tables are not the four standard ones")
    return b"".join(tables[k] for k in order)


def _camera_markers(data: bytes) -> bytes:
    """Drop APP/COM, keep SOF0/DQT/DHT/SOS, refuse a progressive or restart stream."""
    if data[:2] != b"\xff\xd8":
        raise SystemExit("encoder did not write a JPEG")
    out = bytearray(b"\xff\xd8")
    i = 2
    saw_sof = saw_dqt = saw_dht = saw_sos = False
    dqt_payloads = []
    dht_payloads = []
    sof = None
    sos = None
    while i < len(data) - 1:
        if data[i] != 0xFF:
            raise SystemExit("truncated JPEG markers")
        while i < len(data) and data[i] == 0xFF:
            i += 1
        marker = data[i]
        i += 1
        if marker == 0xD9:
            break
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        seglen = struct.unpack(">H", data[i:i + 2])[0]
        payload = data[i + 2:i + seglen]
        i += seglen
        if marker in (0xE0, 0xE1, 0xE2, 0xE3, 0xE4, 0xE5, 0xE6, 0xE7,
                      0xE8, 0xE9, 0xEA, 0xEB, 0xEC, 0xED, 0xEE, 0xEF, 0xFE):
            continue
        if marker == 0xDD:
            raise SystemExit("encoder wrote a restart interval")
        if marker == 0xC2:
            raise SystemExit("encoder wrote a progressive JPEG")
        if marker == 0xC0:
            saw_sof = True
            h, w = struct.unpack(">HH", payload[1:5])
            if (w, h) != (W, H):
                raise SystemExit("encoder wrote %dx%d" % (w, h))
            # Y 2x1, Cb 1x1, Cr 1x1
            if payload[5] != 3 or payload[7] != 0x21 or payload[10] != 0x11 or payload[13] != 0x11:
                raise SystemExit("encoder sampling is not 4:2:2")
            sof = (seglen, payload)
            continue
        if marker == 0xDB:
            saw_dqt = True
            dqt_payloads.append(payload)
            continue
        if marker == 0xC4:
            saw_dht = True
            dht_payloads.append(payload)
            continue
        if marker == 0xDA:
            saw_sos = True
            sos = (seglen, payload, data[i:])
            break
        out += b"\xff" + bytes([marker]) + struct.pack(">H", seglen) + payload
    if not (saw_sof and saw_dqt and saw_dht and saw_sos) or sof is None or sos is None:
        raise SystemExit("encoded JPEG is missing SOF0, DQT, DHT or SOS")
    # Camera order: SOF0, one DQT with both tables, one DHT with the four standard tables, SOS.
    seglen, payload = sof
    out += b"\xff\xc0" + struct.pack(">H", seglen) + payload
    dqt = b"".join(dqt_payloads)
    out += b"\xff\xdb" + struct.pack(">H", len(dqt) + 2) + dqt
    dht = _dht_camera_order(b"".join(dht_payloads))
    out += b"\xff\xc4" + struct.pack(">H", len(dht) + 2) + dht
    seglen, payload, rest = sos
    out += b"\xff\xda" + struct.pack(">H", seglen) + payload + rest
    if not out.endswith(b"\xff\xd9"):
        if b"\xff\xd9" not in out[-4:]:
            out += b"\xff\xd9"
    return bytes(out)


def main() -> None:
    names = []
    for cam in (0, 1, 2):
        for kind, dart in (("empty", False), ("dart", True)):
            name = "cam%d-%s.jpg" % (cam, kind)
            raw = _encode(_render(cam, dart))
            (HERE / name).write_bytes(raw)
            names.append(name)
    print("wrote %d frames" % len(names))


if __name__ == "__main__":
    main()
