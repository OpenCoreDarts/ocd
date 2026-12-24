"""Enrollment against central `/v1/rigs/enroll`.

The endpoint is an open POST: no auth. A 200 response carries the token once.
A second enroll for the same rig_id returns 409 and does not mint another token.

`_resolve_central_token` is the precedence `trainer.__main__.main()` uses at startup:
    1. --central-token                                    -- wins, always.
    2. <out_dir>/.central-token (a previous enrollment)   -- reused, never re-enrolled.
    3. --central-url configured                           -- enroll now, persist the result.
    4. otherwise                                          -- local-only.

Every failure path (central down, 409, no token in the response) is non-fatal:
the board comes up local-only.
"""
import os
import stat

import pytest

from trainer.__main__ import _resolve_central_token
from trainer.central_client import AlreadyEnrolled, CentralClient


def _mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


class _RefusingClient:
    """Stands in for CentralClient when a test asserts enroll() must never be called."""

    def __init__(self, *a, **kw):
        pass

    def enroll(self, rig_id, label=""):
        raise AssertionError("enroll() must not be called in this scenario")


class _EnrollingClient:
    """Stands in for CentralClient and returns a fixed enroll() response."""

    def __init__(self, base_url, token, timeout=10.0):
        self.base_url = base_url
        self.token = token

    def enroll(self, rig_id, label=""):
        return {"rig_id": rig_id, "token": "minted-token-123", "trusted": False,
                "note": "shown once"}


class _FailingClient:
    def __init__(self, *a, **kw):
        pass

    def enroll(self, rig_id, label=""):
        raise ConnectionError("central unreachable")


class _AlreadyEnrolledClient:
    def __init__(self, *a, **kw):
        pass

    def enroll(self, rig_id, label=""):
        raise AlreadyEnrolled(rig_id)


# --- 1. An explicit --central-token always wins -----------------------------------------------

def test_explicit_token_always_wins(tmp_path, monkeypatch):
    monkeypatch.setattr("trainer.__main__.CentralClient", _RefusingClient)

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="hand-provisioned-tok",
                                    central_url="https://ocdarts.com/dataset", rig_id="rig-1")

    assert token == "hand-provisioned-tok"
    assert not (tmp_path / ".central-token").exists()   # never enrolled, never overwritten


def test_explicit_token_wins_even_with_a_stale_cached_file(tmp_path, monkeypatch):
    (tmp_path / ".central-token").write_text("stale-cached-token")
    monkeypatch.setattr("trainer.__main__.CentralClient", _RefusingClient)

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="hand-provisioned-tok",
                                    central_url="https://ocdarts.com/dataset", rig_id="rig-1")

    assert token == "hand-provisioned-tok"


# --- 1b. DT_CENTRAL_TOKEN: the same hand-provisioned token, but OUT of argv --------------------
# Pass the token via the config file, never argv. `--central-token <value>` is shown in the
# process list via ps/proc/*/cmdline. A process's ENVIRON is root-only, so the env
# var is the migration target. It sits directly below argv and ABOVE the enrolled cache: both
# are hand-provisioned, so neither may be shadowed by a stale enrollment.

def test_env_token_is_used_when_argv_has_none(tmp_path, monkeypatch):
    monkeypatch.setattr("trainer.__main__.CentralClient", _RefusingClient)
    monkeypatch.setenv("DT_CENTRAL_TOKEN", "env-provisioned-tok")

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="",
                                    central_url="https://ocdarts.com/dataset", rig_id="rig-1")

    assert token == "env-provisioned-tok"
    assert not (tmp_path / ".central-token").exists()   # never enrolled, never overwritten


def test_env_token_beats_a_stale_cached_file(tmp_path, monkeypatch):
    (tmp_path / ".central-token").write_text("stale-cached-token")
    monkeypatch.setattr("trainer.__main__.CentralClient", _RefusingClient)
    monkeypatch.setenv("DT_CENTRAL_TOKEN", "env-provisioned-tok")

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="",
                                    central_url="https://ocdarts.com/dataset", rig_id="rig-1")

    assert token == "env-provisioned-tok"


def test_explicit_argv_token_still_beats_env(tmp_path, monkeypatch):
    """Backward compatibility: a rig not yet migrated keeps working exactly as before."""
    monkeypatch.setattr("trainer.__main__.CentralClient", _RefusingClient)
    monkeypatch.setenv("DT_CENTRAL_TOKEN", "env-provisioned-tok")

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="argv-tok",
                                    central_url="https://ocdarts.com/dataset", rig_id="rig-1")

    assert token == "argv-tok"


def test_blank_env_token_does_not_block_enrollment(tmp_path, monkeypatch):
    """An empty/whitespace DT_CENTRAL_TOKEN (a config.env line left blank) must read as ABSENT,
    not as a token — otherwise it silently starts the rig local-only."""
    monkeypatch.setattr("trainer.__main__.CentralClient", _EnrollingClient)
    monkeypatch.setenv("DT_CENTRAL_TOKEN", "   ")

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="",
                                    central_url="https://ocdarts.com/dataset", rig_id="rig-1")

    assert token == "minted-token-123"


# --- 2. No token + a central URL configured -> it enrolls (open), and persists -----------------

def test_no_token_enrolls_and_persists_with_0600(tmp_path, monkeypatch):
    monkeypatch.setattr("trainer.__main__.CentralClient", _EnrollingClient)

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="",
                                    central_url="https://ocdarts.com/dataset", rig_id="rig-1")

    assert token == "minted-token-123"
    persisted = tmp_path / ".central-token"
    assert persisted.read_text().strip() == "minted-token-123"
    assert _mode(persisted) == 0o600


def test_no_token_enrollment_fires_on_central_url_alone_no_key_needed(tmp_path, monkeypatch):
    """The old 3rd branch required an enroll token AND a central url. Enrollment is open now, so
    --central-url by itself is enough to trigger it — there is no key to also require."""
    calls = []

    class _Spy:
        def __init__(self, base_url, token, timeout=10.0):
            calls.append((base_url, token))

        def enroll(self, rig_id, label=""):
            return {"rig_id": rig_id, "token": "spy-token", "trusted": False, "note": ""}

    monkeypatch.setattr("trainer.__main__.CentralClient", _Spy)

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="",
                                    central_url="https://ocdarts.com/dataset", rig_id="rig-1")

    assert token == "spy-token"
    assert calls, "CentralClient must have been constructed to attempt enrollment"


# --- 3. A persisted token is reused -- no second enrollment -------------------------------------

def test_persisted_token_is_reused_not_re_enrolled(tmp_path, monkeypatch):
    persisted = tmp_path / ".central-token"
    persisted.write_text("cached-token-456")
    os.chmod(persisted, 0o600)
    monkeypatch.setattr("trainer.__main__.CentralClient", _RefusingClient)   # enroll() must not fire

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="",
                                    central_url="https://ocdarts.com/dataset", rig_id="rig-1")

    assert token == "cached-token-456"


# --- 4. Enrollment failure is non-fatal ----------------------------------------------------------

def test_central_unreachable_is_non_fatal_and_stays_local_only(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("trainer.__main__.CentralClient", _FailingClient)

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="",
                                    central_url="https://ocdarts.com/dataset", rig_id="rig-1")

    assert token == ""                                    # local-only, no exception raised
    assert not (tmp_path / ".central-token").exists()


def test_409_already_enrolled_tells_the_human_to_step_in(tmp_path, monkeypatch, capsys):
    """A rig that lost its token file cannot re-enroll itself (trust-on-first-use never mints a
    second token) -- the log line is the only way a remote friend finds out why."""
    monkeypatch.setattr("trainer.__main__.CentralClient", _AlreadyEnrolledClient)

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="",
                                    central_url="https://ocdarts.com/dataset", rig_id="rig-1")

    assert token == ""
    out = capsys.readouterr().out
    assert "cannot re-enroll" in out
    assert "human" in out


def test_no_central_url_configured_is_local_only(tmp_path, monkeypatch):
    """Fresh install, DT_CENTRAL_URL unset -- systemd passes unset vars as empty args, so '' must
    mean 'not set', and with no central there's nothing to enroll against."""
    monkeypatch.setattr("trainer.__main__.CentralClient", _RefusingClient)

    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="",
                                    central_url="", rig_id="rig-1")

    assert token == ""


# --- CentralClient.enroll() itself: the wire format expects, now OPEN --------------------

class _FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            raise httpx.HTTPStatusError(str(self.status_code), request=None, response=self)


def test_enroll_posts_rig_id_and_label_with_no_auth(monkeypatch):
    """Open enrollment: no Authorization header at all, regardless of what token this client
    happens to have been constructed with (there usually isn't one yet -- that's the whole point)."""
    captured = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return _FakeResponse(200, {"rig_id": json["rig_id"], "token": "tok-abc",
                                    "trusted": False, "note": "shown once"})

    monkeypatch.setattr("httpx.post", fake_post)

    client = CentralClient("https://ocdarts.com/dataset", "")
    result = client.enroll("rig-9", "alice-livingroom")

    assert captured["url"] == "https://ocdarts.com/dataset/v1/rigs/enroll"
    assert captured["json"] == {"rig_id": "rig-9", "label": "alice-livingroom"}
    assert captured["headers"] is None                     # no Authorization header sent
    assert result == {"rig_id": "rig-9", "token": "tok-abc", "trusted": False, "note": "shown once"}


def test_enroll_409_raises_already_enrolled(monkeypatch):
    monkeypatch.setattr("httpx.post", lambda *a, **kw: _FakeResponse(409, {"detail": "already enrolled"}))

    client = CentralClient("https://ocdarts.com/dataset", "")
    with pytest.raises(AlreadyEnrolled):
        client.enroll("rig-9", "")


def test_enroll_500_raises_but_is_not_already_enrolled(monkeypatch):
    monkeypatch.setattr("httpx.post", lambda *a, **kw: _FakeResponse(500, {"detail": "boom"}))

    client = CentralClient("https://ocdarts.com/dataset", "")
    with pytest.raises(Exception) as ei:
        client.enroll("rig-9", "")
    assert not isinstance(ei.value, AlreadyEnrolled)


def test_an_unsaved_token_says_the_rig_goes_local_only_not_that_it_re_enrolls(tmp_path, monkeypatch, capsys):
    """Central mints a rig's token once and answers a second enroll with 409. The old message
    promised 're-enroll next start' — the next start actually ran local-only, silently."""
    import os
    monkeypatch.setattr("trainer.__main__.CentralClient", _EnrollingClient)
    real_open = os.open

    def no_write(path, *a, **k):
        if str(path).endswith(".central-token"):
            raise PermissionError(13, "Permission denied")
        return real_open(path, *a, **k)
    monkeypatch.setattr(os, "open", no_write)
    from trainer.__main__ import _resolve_central_token
    assert _resolve_central_token(str(tmp_path), "", "https://central.example", "seat-n1") == "minted-token-123"
    out = capsys.readouterr().out
    assert "re-enroll" not in out
    assert "local-only" in out and "human" in out


def test_an_already_enrolled_id_locks_the_board_with_a_reason(tmp_path, monkeypatch):
    """A new card named after an enrolled board, without its key. The reason
    must reach the caller, so the board queues and says so instead of going quietly local-only."""
    monkeypatch.setattr("trainer.__main__.CentralClient", _AlreadyEnrolledClient)
    status = {}
    token = _resolve_central_token(out_dir=str(tmp_path), explicit_token="",
                                    central_url="https://ocdarts.com/dataset", rig_id="seat-n2",
                                    status=status)
    assert token == ""
    assert "'seat-n2'" in status["locked"] and "key backup" in status["locked"]


def test_an_unreachable_central_does_not_lock(tmp_path, monkeypatch):
    monkeypatch.setattr("trainer.__main__.CentralClient", _FailingClient)
    status = {}
    _resolve_central_token(out_dir=str(tmp_path), explicit_token="",
                           central_url="https://ocdarts.com/dataset", rig_id="rig-1",
                           status=status)
    assert "locked" not in status
