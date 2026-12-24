"""A 180 photo redirect is followed only after the host is normalised the way the HTTP client
will see it, and only when every DNS answer is a public address."""
import httpx

from trainer.central_client import CentralClient, _photo_redirect_target

JPEG = b"\xff\xd8\xff" + b"\x00" * 16


def _public(_host):
    return ["1.1.1.1"]


def test_ideographic_loopback_and_localhost_are_refused():
    for host in ("127。0。0。1", "localhost。", "127．0．0．1", "localhost｡"):
        assert _photo_redirect_target("https://%s/photo.jpg" % host, resolve=_public) is None, host


def test_a_host_that_does_not_normalise_to_ascii_is_refused():
    assert _photo_redirect_target("https://cdn.example\u200b/photo.jpg", resolve=_public) is None
    assert _photo_redirect_target("https://\ud800.example/photo.jpg", resolve=_public) is None


def test_a_dns_answer_on_a_local_address_is_refused():
    cases = (
        ["127.0.0.1"],
        ["10.0.0.1"],
        ["192.168.0.10"],
        ["169.254.1.1"],
        ["100.64.0.1"],
        ["0.0.0.0"],
        ["::1"],
        ["fe80::1"],
        ["fc00::1"],
        ["::"],
        ["1.1.1.1", "127.0.0.1"],
    )
    for answers in cases:
        assert _photo_redirect_target(
            "https://cdn.example/photo.jpg", resolve=lambda _h, a=answers: a) is None, answers


def test_a_resolution_failure_is_refused():
    def boom(_host):
        raise OSError("no dns")

    assert _photo_redirect_target("https://cdn.example/photo.jpg", resolve=boom) is None
    assert _photo_redirect_target("https://cdn.example/photo.jpg", resolve=lambda _h: []) is None


def test_a_valid_idn_host_normalises_to_ascii():
    from trainer.central_client import _normalise_photo_host
    got = _normalise_photo_host("münich.example")
    assert got is not None and got.isascii()
    assert got.startswith("xn--")
    assert _normalise_photo_host("MÜNICH.example.") == got


def test_a_public_https_host_is_kept():
    got = _photo_redirect_target("https://cdn.example/photo.jpg?sig=secret", resolve=_public)
    assert got == "https://cdn.example/photo.jpg?sig=secret"


def test_the_fetch_refuses_an_ideographic_loopback_redirect():
    seen = []

    def handler(request):
        seen.append(request)
        if str(request.url).startswith("https://stats.example/"):
            return httpx.Response(302, headers={"Location": "https://127。0。0。1/photo.jpg"})
        return httpx.Response(200, content=JPEG)

    client = CentralClient("https://stats.example", "tok", timeout=2.0)
    client.transport = httpx.MockTransport(handler)
    client.photo_resolver = _public
    assert client.get_big_photo("cap1", "cam0") is None
    assert len(seen) == 1
    assert seen[0].headers.get("authorization") == "Bearer tok"
