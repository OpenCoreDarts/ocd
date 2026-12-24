"""Live mode and DDP framing (ocd_wled.shim.ddp) via a fake UDP socket."""


from ocd_wled.shim import api as m
from ocd_wled.shim import ddp, shim as shim_mod


class _FakeUDP:
    def __init__(self, shim, packets):
        self.shim, self.packets, self.sent, self.closed = shim, list(packets), [], False

    def setsockopt(self, *a):
        pass

    def bind(self, addr):
        pass

    def settimeout(self, t):
        pass

    def recvfrom(self, n):
        if self.packets:
            return self.packets.pop(0), ("10.0.0.9", 5555)
        self.shim.running = False
        raise m.socket.timeout()

    def sendto(self, data, addr):
        self.sent.append((data, addr))

    def close(self):
        self.closed = True


def test_push_live_frame_bounds_and_skip(tmp_path, make_shim):
    s = make_shim(led_count=4)
    s.pixels.buf[1] = (9, 9, 9)
    s.push_live_frame([(1, 1, 1), None, (2, 2, 2), (3, 3, 3), (4, 4, 4)], source="x", start=1)
    assert s.pixels.buf == [(0, 0, 0), (1, 1, 1), (0, 0, 0), (2, 2, 2)]
    assert s.live and s.live_source == "x" and s.pixels.show_count >= 1


def test_live_expires(tmp_path, monkeypatch, make_shim):
    s = make_shim()
    now = [1000.0]
    monkeypatch.setattr(m.time, "time", lambda: now[0])
    s.enter_live("a")
    now[0] += shim_mod.LIVE_TIMEOUT_S - 0.1
    s.expire_live()
    assert s.live
    now[0] += 0.2
    s.expire_live()
    assert not s.live and s.live_source == ""


def _ddp(flags, dtype, offset, payload, seq=7, dev=1):
    import struct
    return struct.pack(">BBBBIH", flags, seq, dtype, dev, offset, len(payload)) + bytes(payload)


def test_ddp_rgb_rgbw_push_reply(tmp_path, monkeypatch, make_shim):
    s = make_shim(led_count=4)
    packets = [
        _ddp(0x00, ddp.DDP_TYPE_RGB, 0, [1, 2, 3, 4, 5, 6]),             # no push: written, not shown
        _ddp(ddp.DDP_PUSH_FLAG | ddp.DDP_REPLY_FLAG, ddp.DDP_TYPE_RGBW, 8,   # pixel 2 on, W ignored
             [7, 8, 9, 99, 10, 11, 12, 99, 13, 14, 15, 99]),            # 3rd pixel is past the end
        b"short",
    ]
    sock = _FakeUDP(s, packets)
    monkeypatch.setattr(m.socket, "socket", lambda *a: sock)
    shows = s.pixels.show_count
    ddp.serve(s)
    assert s.pixels.buf == [(1, 2, 3), (4, 5, 6), (7, 8, 9), (10, 11, 12)]
    assert s.pixels.show_count == shows + 1
    assert s.live and s.live_source == "10.0.0.9:5555"
    assert len(sock.sent) == 1 and sock.sent[0][0][1] == 7 and sock.closed



def test_bind_failure_is_reported_and_the_socket_closed(make_shim, monkeypatch, capsys):
    s = make_shim()
    sock = _FakeUDP(s, [])

    def taken(addr):
        raise OSError("Address already in use")
    sock.bind = taken
    monkeypatch.setattr(m.socket, "socket", lambda *a: sock)
    ddp.serve(s)
    assert "DDP server failed to start: Address already in use" in capsys.readouterr().out
    assert sock.closed
