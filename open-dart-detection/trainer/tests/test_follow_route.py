"""GET /follow: the address and the code with which a phone at home follows a tournament."""
import pytest

from trainer.tests.test_party501 import _frames


@pytest.fixture
def cup(mk_client):
    cl = mk_client(_frames)
    out = cl.post("/tournament/new", json={"name": "Friday", "format": "open_pool", "legs_to_win": 1, "ranked": False,
                                           "entrants": [{"name": n} for n in ("Ann", "Bob", "Cat")]})
    return cl, out.json()["tournament_id"]


def test_the_address_is_the_one_the_tablet_uses(cup):
    cl, tid = cup
    out = cl.get("/follow", params={"tournament": tid}, headers={"host": "192.168.0.10:8788"}).json()
    assert out["url"] == "http://192.168.0.10:8788/?viewer=1&follow=" + tid
    assert out["qr_png"].startswith("data:image/png;base64,")


def test_a_code_never_says_localhost(cup, monkeypatch):
    cl, tid = cup
    monkeypatch.setattr("trainer.routes.guest.lan_ipv4", lambda: "192.168.0.10")
    out = cl.get("/follow", params={"tournament": tid}, headers={"host": "localhost:8788"}).json()
    assert out["url"].startswith("http://192.168.0.10:8788/?viewer=1")


def test_no_code_for_a_tournament_that_is_not_there(cup):
    cl, _tid = cup
    assert cl.get("/follow", params={"tournament": "0" * 32}).status_code == 404
    assert cl.get("/follow").status_code == 422
