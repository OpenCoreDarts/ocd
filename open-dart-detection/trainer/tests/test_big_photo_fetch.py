"""The 180 photo fetch follows one https redirect to a non-local host, and nothing else."""
import httpx

from trainer.central_client import CentralClient

JPEG = b"\xff\xd8\xff" + b"\x00" * 16
CENTRAL = "https://stats.example/v1/leaderboard/x01_180/photo/cap1/cam0"


def _client(handler):
    c = CentralClient("https://stats.example", "tok", timeout=2.0)
    c.transport = httpx.MockTransport(handler)
    c.photo_resolver = lambda _host: ["1.1.1.1"]
    return c


def test_a_direct_jpeg_is_returned():
    def handler(request):
        assert request.headers.get("authorization") == "Bearer tok"
        return httpx.Response(200, content=JPEG)

    assert _client(handler).get_big_photo("cap1", "cam0") == JPEG


def test_a_good_https_redirect_returns_the_bytes_without_the_token():
    seen = []

    def handler(request):
        seen.append(request)
        if str(request.url).startswith("https://stats.example/"):
            return httpx.Response(302, headers={"Location": "https://cdn.example/photo.jpg?sig=secret"})
        return httpx.Response(200, content=JPEG)

    assert _client(handler).get_big_photo("cap1", "cam0") == JPEG
    assert len(seen) == 2
    assert seen[0].headers.get("authorization") == "Bearer tok"
    assert seen[1].headers.get("authorization") is None
    assert "cdn.example" in str(seen[1].url)


def _refused(location=None, second=None, body=None, status=200):
    def handler(request):
        if str(request.url).startswith("https://stats.example/"):
            if location is None:
                return httpx.Response(status, content=body if body is not None else JPEG)
            return httpx.Response(302, headers={"Location": location})
        if second is not None:
            return second(request)
        return httpx.Response(200, content=JPEG)

    client = _client(handler)
    assert client.get_big_photo("cap1", "cam0") is None
    reason = client.last_big_photo_reason or ""
    assert "sig=" not in reason
    assert "secret" not in reason
    return reason


def test_redirect_to_http_is_no_photo():
    _refused("http://cdn.example/photo.jpg?sig=secret")


def test_redirect_to_loopback_is_no_photo():
    _refused("https://127.0.0.1/photo.jpg?sig=secret")


def test_redirect_to_a_private_address_is_no_photo():
    _refused("https://192.168.0.10/photo.jpg?sig=secret")


def test_redirect_to_inet_aton_loopback_and_private_forms_is_no_photo():
    for host in ("127.1", "0x7f.1", "10.1", "2130706433", "0x7f000001", "127.0.1"):
        _refused("https://%s/photo.jpg?sig=secret" % host)


def test_redirect_to_a_single_label_host_is_no_photo():
    _refused("https://cdn/photo.jpg?sig=secret")


def test_a_second_redirect_is_no_photo():
    def second(_request):
        return httpx.Response(302, headers={"Location": "https://cdn.example/other.jpg"})

    _refused("https://cdn.example/photo.jpg?sig=secret", second=second)


def test_an_oversized_body_is_no_photo():
    _refused(body=b"\xff\xd8\xff" + b"\x00" * (8 * 1024 * 1024))


def test_a_non_jpeg_body_is_no_photo():
    _refused(body=b"not-a-jpeg")


def test_a_direct_oversized_body_is_no_photo():
    _refused(body=b"\xff\xd8\xff" + b"\x00" * (8 * 1024 * 1024), status=200)
