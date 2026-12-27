"""The recorder window: one small page over https, open only while somebody records a callout.

A browser gives a page the microphone only over https or on the device itself, and the board's own
page is plain http on the home network. So the board opens a second door for this one page, with a
certificate it made itself; the browser asks once whether to go on. The door serves this page and
nothing else, takes one sound per player from a window that holds the key of this opening, and shuts
by itself. The board's own page picks the sound up, cuts and levels it, and saves it: so it does not
matter whether that page opened the window itself or an app sent the player to a browser. Nothing
here may keep the board from starting: it opens on demand.
"""
from __future__ import annotations

import datetime
import os
import secrets
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

PORT = 8789
IDLE_S = 600.0
VALID_DAYS = 820                     # the longest a browser accepts is 825
RENEW_DAYS = 30
MAX_SOUND = 1_000_000               # three seconds are far below 100 kB in any browser
MAX_WAITING = 8
_PAGE = Path(__file__).with_name("recorder.html")


def port_from_env() -> int:
    """DT_RECORDER_PORT: another port, or 0 for no recorder at all."""
    raw = (os.environ.get("DT_RECORDER_PORT") or "").strip()
    return int(raw) if raw.isdigit() and int(raw) < 65536 else PORT


def _utc(cert, name: str) -> datetime.datetime:
    # an older cryptography has the naive form only, a newer one warns about it
    aware = getattr(cert, name + "_utc", None)
    return aware or getattr(cert, name).replace(tzinfo=datetime.timezone.utc)


def _still_good(pem: Path) -> bool:
    from cryptography import x509
    try:
        cert = x509.load_pem_x509_certificate(pem.read_bytes())
    except (OSError, ValueError):
        return False
    now = datetime.datetime.now(datetime.timezone.utc)
    renew = _utc(cert, "not_valid_after") - datetime.timedelta(days=RENEW_DAYS)
    return _utc(cert, "not_valid_before") <= now <= renew


def certificate(out_dir) -> Path:
    """The board's own certificate and key in one file. It is kept: a new one would make every
    browser ask again."""
    folder = Path(out_dir) / "recorder"
    pem = folder / "tls.pem"
    if _still_good(pem):
        return pem
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "This dartboard")])
    now = datetime.datetime.now(datetime.timezone.utc)
    host = socket.gethostname().split(".")[0]
    names = [x509.DNSName("localhost")]
    if host.isascii() and host.replace("-", "").isalnum():
        names += [x509.DNSName(host), x509.DNSName(host + ".local")]
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=VALID_DAYS))
            .add_extension(x509.SubjectAlternativeName(names), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    data = cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / "tls.pem.tmp"
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(data)
    os.replace(tmp, pem)
    return pem


class _Window(BaseHTTPRequestHandler):
    """GET / is the page, POST / takes a recording from it. Everything else is not here."""
    timeout = 10                     # also for the handshake: a silent caller holds its own thread only
    server_version, sys_version = "ocd-core", ""

    def setup(self):
        super().setup()
        self.connection.do_handshake()

    def do_GET(self):
        if self.path.split("?", 1)[0] != "/":
            self.send_error(404)
            return
        self.server.recorder.touch()  # ty: ignore[missing-attribute]
        nonce = secrets.token_urlsafe(16)
        body = _PAGE.read_text(encoding="utf-8").replace("NONCE", nonce).encode()
        self.send_response(200)
        for k, v in (
            ("Content-Type", "text/html; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Permissions-Policy", "microphone=(self), camera=(), geolocation=()"),
            ("Content-Security-Policy",
             "default-src 'none'; script-src 'nonce-%s'; style-src 'nonce-%s'; "
             "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'" % (nonce, nonce)),
        ):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path, _, query = self.path.partition("?")
        asked = parse_qs(query)
        size = self.headers.get("Content-Length") or ""
        raw = self.rfile.read(min(int(size), MAX_SOUND + 1)) if size.isdigit() else b""
        status = 404 if path != "/" else self.server.recorder.hand_in(  # ty: ignore[missing-attribute]
            asked.get("k", [""])[0], asked.get("who", [""])[0], raw)
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format, *args):
        pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, recorder: Recorder):
        super().__init__(address, _Window)
        self.recorder = recorder

    def handle_error(self, request, client_address):
        pass                         # a browser that turns back at the warning is no news


class Recorder:
    def __init__(self, out_dir, port: int | None = None, host: str = "0.0.0.0", idle_s: float = IDLE_S):
        self.out_dir = out_dir
        self.port = port_from_env() if port is None else port
        self.host = host
        self.idle_s = idle_s
        self.key = ""                # of this opening; the window shows it with the sound
        self._sounds: dict[str, bytes] = {}
        self._lock = threading.Lock()
        self._server: _Server | None = None
        self._timer: threading.Timer | None = None

    def running(self) -> bool:
        return self._server is not None

    def open(self) -> int:
        """Open the door (or keep it open) and return its port. OSError when it cannot."""
        if not self.port:
            raise OSError("switched off")
        with self._lock:
            if self._server is None:
                tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                tls.load_cert_chain(certificate(self.out_dir))
                server = _Server((self.host, self.port), self)
                # the handshake belongs to the visitor's own thread, never to the one that lets them in
                server.socket = tls.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
                threading.Thread(target=server.serve_forever, name="recorder", daemon=True).start()
                self._server = server
                self.key = secrets.token_urlsafe(16)
            self._rewind()
        return self.port

    def hand_in(self, key: str, player: str, raw: bytes) -> int:
        """A window brings a recording; the answer is an HTTP status."""
        with self._lock:
            if not self.key or not secrets.compare_digest(key.encode(), self.key.encode()):
                return 403
            if not player or not raw:
                return 400
            if len(raw) > MAX_SOUND:
                return 413
            if player not in self._sounds and len(self._sounds) >= MAX_WAITING:
                return 429
            self._sounds[player] = raw
        return 204

    def waiting(self) -> list[str]:
        """The players whose recording nobody has picked up yet."""
        return list(self._sounds)

    def take(self, player: str) -> bytes | None:
        with self._lock:
            return self._sounds.pop(player, None)

    def touch(self) -> None:
        with self._lock:
            if self._server is not None:
                self._rewind()

    def _rewind(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(self.idle_s, self.close)
        self._timer.daemon = True
        self._timer.start()

    def close(self) -> None:
        with self._lock:
            self.key = ""
            self._sounds.clear()
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if self._server is not None:
                self._server.shutdown()
                self._server.server_close()
                self._server = None
