"""LAN routes for caller settings, pack clips, and the local Pi player's status."""
import ast
import io
import json
import subprocess
import tokenize
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from trainer.caller.phrases import STEMS
from trainer.server import create_app


@pytest.fixture(autouse=True)
def voice_dir(tmp_path, monkeypatch):
    """No system voice pack is assumed. Every test points at its own empty dir."""
    d = tmp_path / "voices"
    d.mkdir()
    monkeypatch.setenv("DT_VOICE_DIR", str(d))
    return d


def test_path_traversal_clip_is_404(mk_client):
    assert mk_client().get("/caller/clips/../../etc/passwd.wav").status_code == 404


def test_unknown_stem_is_404_even_when_the_file_exists(voice_dir, mk_client):
    assert "not-a-clip" not in STEMS
    (voice_dir / "not-a-clip.wav").write_bytes(b"not-a-clip")
    assert mk_client().get("/caller/clips/not-a-clip.wav").status_code == 404


def test_known_stem_is_served_as_wav(voice_dir, mk_client):
    assert "t20" in STEMS
    (voice_dir / "t20.wav").write_bytes(b"t20-bytes")
    r = mk_client().get("/caller/clips/t20.wav")
    assert r.status_code == 200
    assert r.headers["content-type"].split(";")[0] == "audio/wav"
    assert r.content == b"t20-bytes"


def test_empty_voice_dir_is_not_installed_and_a_missing_clip_is_404(mk_client):
    c = mk_client()
    body = c.get("/caller/settings").json()
    assert body["voice_installed"] is False
    assert body["pi"] is None
    assert body["mode"] == "off"
    assert body["volume"] == 0.8
    assert body["each_dart"] is False
    assert body["online"] is False
    assert body["pi_user"] == ""
    assert c.get("/caller/clips/t20.wav").status_code == 404


def test_pi_status_from_the_test_client_is_403_and_not_remembered(mk_client):
    c = mk_client()
    r = c.post("/caller/pi-status", json={"running": True, "sink": "not-local", "error": None})
    assert r.status_code == 403
    assert c.get("/caller/settings").json()["pi"] is None


def test_bad_mode_is_422_and_the_default_stays_off(mk_client):
    c = mk_client()
    assert c.post("/caller/settings", json={"mode": "x"}).status_code == 422
    assert c.get("/caller/settings").json()["mode"] == "off"


def test_loopback_pi_status_is_remembered_then_replaced(tmp_path, mk_app):
    app = mk_app()
    local = TestClient(app, client=("127.0.0.1", 50000))
    first = {"running": True, "sink": "bluez_output.speaker", "error": None}
    assert local.post("/caller/pi-status", json=first).status_code == 204
    assert local.get("/caller/settings").json()["pi"] == first
    second = {"running": False, "sink": None, "error": "no sink"}
    assert local.post("/caller/pi-status", json=second).status_code == 204
    assert local.get("/caller/settings").json()["pi"] == second

    # ::1 is loopback too. A second app must not see this one's report, and it is not on disk.
    v6 = TestClient(app, client=("::1", 50000))
    third = {"running": True, "sink": "v6sink", "error": None}
    assert v6.post("/caller/pi-status", json=third).status_code == 204
    assert v6.get("/caller/settings").json()["pi"] == third

    other = TestClient(mk_app(), client=("127.0.0.1", 50000))
    assert other.get("/caller/settings").json()["pi"] is None
    raw = (tmp_path / "caller.json").read_text() if (tmp_path / "caller.json").is_file() else ""
    assert "v6sink" not in raw
    assert "bluez_output.speaker" not in raw


def test_settings_patch_persists_for_a_new_app_and_zero_wav_installs_the_voice(voice_dir, tmp_path, mk_client):
    c = mk_client()
    r = c.post("/caller/settings", json={"mode": "tablet", "volume": 0.5})
    assert r.status_code == 200
    assert r.json() == {
        "mode": "tablet",
        "volume": 0.5,
        "each_dart": False,
        "online": False,
        "pi_user": "",
        "voice": "ljspeech",
    }
    fresh = TestClient(create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1"))
    again = fresh.get("/caller/settings").json()
    assert again["mode"] == "tablet"
    assert again["volume"] == 0.5
    assert again["voice_installed"] is False
    (voice_dir / "0.wav").write_bytes(b"0")
    assert c.get("/caller/settings").json()["voice_installed"] is True
    assert fresh.get("/caller/settings").json()["voice_installed"] is True
    on_disk = json.loads((tmp_path / "caller.json").read_text())
    assert on_disk["mode"] == "tablet"
    assert on_disk["volume"] == 0.5


def _list_body(tokens, name: str) -> list:
    """Tokens inside `name = [ ... ]`. Comments are already dropped by the caller."""
    for i, tok in enumerate(tokens):
        if (tok.type == tokenize.NAME and tok.string == name
                and i + 2 < len(tokens)
                and tokens[i + 1].string == "=" and tokens[i + 2].string == "["):
            depth = 1
            body = []
            for t in tokens[i + 3:]:
                if t.string == "[":
                    depth += 1
                elif t.string == "]":
                    depth -= 1
                    if depth == 0:
                        return body
                body.append(t)
            break
    raise AssertionError("%s list not found" % name)


def _allow_and_deny(src: str) -> tuple[list[tuple[str, str]], list[str]]:
    """ALLOW (method, path) tuples and DENY string literals. Comments are not entries."""
    tokens = [t for t in tokenize.generate_tokens(io.StringIO(src).readline)
              if t.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE,
                                tokenize.INDENT, tokenize.DEDENT,
                                tokenize.ENCODING, tokenize.ENDMARKER)]
    allow_body = _list_body(tokens, "ALLOW")
    found = []
    i = 0
    n = len(allow_body)
    while i < n:
        # Newlines are already gone, so a multiline tuple is this same shape.
        # A trailing comma before ")" is legal and still an entry.
        if (i + 4 < n
                and allow_body[i].string == "("
                and allow_body[i + 1].type == tokenize.STRING
                and allow_body[i + 2].string == ","
                and allow_body[i + 3].type == tokenize.STRING
                and (
                    allow_body[i + 4].string == ")"
                    or (i + 5 < n
                        and allow_body[i + 4].string == ","
                        and allow_body[i + 5].string == ")")
                )):
            found.append((ast.literal_eval(allow_body[i + 1].string),
                          ast.literal_eval(allow_body[i + 3].string)))
            i += 6 if allow_body[i + 4].string == "," else 5
            continue
        i += 1
    deny = [ast.literal_eval(t.string) for t in _list_body(tokens, "DENY")
            if t.type == tokenize.STRING]
    return found, deny


def _exposes_caller(path: str) -> bool:
    return path == "/caller" or path.startswith("/caller/")


def test_a_comment_is_not_an_allowlist_entry():
    """A comment that mentions /caller is not an entry. The lists are parsed, not searched as text.
    A trailing comma, including across lines, is still an entry.
    """
    decoy = (
        'ALLOW = [\n'
        '    ("GET", "/status"),  # ("POST", "/caller/settings") is a comment, not an entry\n'
        '    (\n'
        '        "POST",\n'
        '        "/caller/pi-status",\n'
        '    ),\n'
        ']\n'
        '# DENY = ["/caller"] is a comment too\n'
        'DENY = ["/online"]  # "/caller" mentioned here must not count\n'
    )
    decoy_allow, decoy_deny = _allow_and_deny(decoy)
    assert ("GET", "/status") in decoy_allow
    assert ("POST", "/caller/settings") not in decoy_allow
    assert "/caller" not in decoy_deny
    exposed = [path for _, path in decoy_allow if _exposes_caller(path)]
    assert exposed == ["/caller/pi-status"]


_SUDO = ["/usr/lib/ocd-core/caller-user", "enable"]
_PI_USERS = {"root": 0, "sys": 0, "low": 999, "opendarts": 1000, "alice": 1000, "nobody": 65534}


def _stub_pwd(monkeypatch):
    def getpwnam(name):
        if name not in _PI_USERS:
            raise KeyError(name)
        return SimpleNamespace(pw_uid=_PI_USERS[name])

    monkeypatch.setattr("pwd.getpwnam", getpwnam)


def _stub_run(monkeypatch, returncode=0):
    import trainer.routes.caller as caller_mod

    calls = []

    def run(argv, **_kw):
        calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), returncode)

    monkeypatch.setattr(caller_mod, "_run", run, raising=False)
    return calls


@pytest.mark.parametrize("name,detail", [
    ("nosuch", "No such user"),
    ("root", "That user cannot run the speaker"),
    ("sys", "That user cannot run the speaker"),
    ("low", "That user cannot run the speaker"),
    ("opendarts", "That user cannot run the speaker"),
    ("nobody", "That user cannot run the speaker"),
])
def test_a_refused_pi_user_is_422_and_does_not_sudo_or_save(mk_client, monkeypatch, name, detail):
    calls = _stub_run(monkeypatch)
    _stub_pwd(monkeypatch)
    c = mk_client()
    r = c.post("/caller/settings", json={"pi_user": name})
    assert r.status_code == 422
    assert r.json()["detail"] == detail
    assert calls == []
    assert c.get("/caller/settings").json()["pi_user"] == ""


def test_a_normal_user_is_enabled_and_then_saved(mk_client, monkeypatch):
    calls = _stub_run(monkeypatch)
    _stub_pwd(monkeypatch)
    c = mk_client()
    r = c.post("/caller/settings", json={"pi_user": "alice"})
    assert r.status_code == 200
    assert r.json()["pi_user"] == "alice"
    assert c.get("/caller/settings").json()["pi_user"] == "alice"
    assert calls == [["sudo", "-n", *_SUDO, "alice"]]


def test_an_empty_pi_user_is_stored_and_does_not_sudo(mk_client, monkeypatch):
    calls = _stub_run(monkeypatch)
    _stub_pwd(monkeypatch)
    c = mk_client()
    r = c.post("/caller/settings", json={"pi_user": ""})
    assert r.status_code == 200
    assert calls == []
    assert c.get("/caller/settings").json()["pi_user"] == ""


def test_a_failed_enable_is_422_and_does_not_save(mk_client, monkeypatch):
    calls = _stub_run(monkeypatch, returncode=1)
    _stub_pwd(monkeypatch)
    c = mk_client()
    r = c.post("/caller/settings", json={"pi_user": "alice"})
    assert r.status_code == 422
    assert r.json()["detail"] == "Could not enable the speaker"
    assert calls == [["sudo", "-n", *_SUDO, "alice"]]
    assert c.get("/caller/settings").json()["pi_user"] == ""


def test_a_mode_patch_does_not_validate_or_sudo(mk_client, monkeypatch):
    calls = _stub_run(monkeypatch)
    _stub_pwd(monkeypatch)
    c = mk_client()
    r = c.post("/caller/settings", json={"mode": "tablet"})
    assert r.status_code == 200
    assert calls == []
    assert c.get("/caller/settings").json()["mode"] == "tablet"
    assert c.get("/caller/settings").json()["pi_user"] == ""

