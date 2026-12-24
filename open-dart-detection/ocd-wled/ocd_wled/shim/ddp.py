"""DDP (Distributed Display Protocol) UDP server for realtime LED control."""
import socket
import struct
from typing import TYPE_CHECKING

if TYPE_CHECKING:                     # shim.py imports this module
    from .shim import WLEDShimPi5

# DDP Protocol constants
DDP_PORT = 4048
DDP_PUSH_FLAG = 0x01
DDP_REPLY_FLAG = 0x40
DDP_TIMECODE_FLAG = 0x10
DDP_STORAGE_FLAG = 0x20
DDP_TYPE_RGB = 0x0A  # RGB24
DDP_TYPE_RGBW = 0x0B  # RGBW32
DDP_VER1 = 0xC0  # Version 1, push
# Bytes per pixel by DDP data type; for RGBW the W channel is ignored (RGB-only strip)
DDP_STRIDE = {DDP_TYPE_RGB: 3, DDP_TYPE_RGBW: 4}


def serve(shim: "WLEDShimPi5") -> None:
    """Receive DDP frames into `shim` (push_live_frame) until shim.running goes False."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError as e:
        print(f"DDP server failed to start: {e}")
        return
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        from .driver import bind_from_env
        sock.bind((bind_from_env(), DDP_PORT))
        sock.settimeout(1.0)  # Allow periodic checking of shim.running
        print(f"DDP server listening on UDP port {DDP_PORT}")

        while shim.running:
            try:
                data, addr = sock.recvfrom(65536)
                if len(data) < 10:
                    continue  # Invalid packet, too short

                # DDP header (10 bytes): flags, sequence, data type, device id,
                # 32-bit data offset (bytes), 16-bit data length; pixel data follows
                flags = data[0]
                sequence = data[1]
                data_type = data[2]
                device_id = data[3]
                offset = struct.unpack('>I', data[4:8])[0]
                led_data = data[10:]

                # Any packet enters live mode; only RGB24/RGBW32 carry pixels
                colors: list[tuple[int, int, int]] = []
                pixel_start = 0
                stride = DDP_STRIDE.get(data_type)
                if stride is not None:
                    pixel_start = offset // stride
                    n = min(len(led_data) // stride, shim.led_count - pixel_start)
                    for i in range(n):
                        piece = led_data[i * stride:i * stride + 3]
                        colors.append((piece[0], piece[1], piece[2]))
                # Push flag means show immediately
                shim.push_live_frame(colors, source=f"{addr[0]}:{addr[1]}",
                                     start=pixel_start, show=bool(flags & DDP_PUSH_FLAG))

                if flags & DDP_REPLY_FLAG:
                    reply = struct.pack('>BBBBIH', 0x80, sequence, 0, device_id, 0, 0)
                    sock.sendto(reply, addr)

            except socket.timeout:
                shim.expire_live()
            except Exception as e:
                # Deliberately broad: one malformed or unlucky packet must not end the
                # realtime server (this thread would die and DDP stop until a restart).
                if shim.running:
                    print(f"DDP error: {e}")

    except OSError as e:     # setsockopt/bind - e.g. port 4048 already taken
        print(f"DDP server failed to start: {e}")
    finally:
        sock.close()
