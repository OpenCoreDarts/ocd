"""OTA model delivery — the path every NEW rig depends on, and nothing tested it.

The deb ships no model. A fresh board therefore has NO dart detection until the OTA delivers one,
and until then the UI hides the Detect button. That is exactly what another board's brand-new rig looked
like: three cameras running at 15fps, no model, no Detect button, and nothing on screen explaining
why.

Two failures are pinned here. Both are silent, which is what makes them expensive.
"""
import hashlib
import types

import pytest

from trainer import model_sync as ms


_ONNX = b"ONNXBYTES"
_SHA = hashlib.sha256(_ONNX).hexdigest()


class FakeResp:
    def __init__(self, payload=None, content=b"", status_code=200):
        self._payload, self.content, self.status_code = payload, content, status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(str(self.status_code))


def _httpx(monkeypatch, fake_get):
    """_check() does `import httpx` inside the function, so patch the MODULE, not an attribute."""
    import contextlib
    import sys

    @contextlib.contextmanager
    def stream(_method, url, headers=None, timeout=None):
        got = fake_get(url, headers=headers, timeout=timeout)
        got.iter_bytes = lambda: (got.content[i:i + 4] for i in range(0, len(got.content), 4))
        yield got
    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(get=fake_get, stream=stream))


@pytest.fixture
def sync(tmp_path, monkeypatch):
    """A ModelSync wired to a fake registry serving one model."""
    model = tmp_path / "sub" / "tipnet.onnx"          # note: parent dir does NOT exist yet
    calls = {"latest": 0, "file": 0}

    def fake_get(url, headers=None, timeout=None):
        if url.endswith("/v1/models/latest"):
            calls["latest"] += 1
            return FakeResp(payload={"version": "20260714.1828", "sha256": _SHA})
        calls["file"] += 1
        return FakeResp(content=_ONNX)

    _httpx(monkeypatch, fake_get)
    return model, calls


def test_a_model_that_cannot_LOAD_does_not_record_its_version(sync, tmp_path):
    """THE bug. A fresh rig has no calibration, so building the throw-source raises.

    The version used to be written BEFORE the source was built. So: download succeeds, version file
    says "we have 20260714.1828", make_source() throws — and every future poll sees a version it
    already has and returns early. The rig sits on a downloaded model it never loads, forever, until
    somebody happens to publish a NEWER one. has_model stays false; the Detect button stays hidden.
    """
    model, calls = sync
    boom = []

    def make_source(_path):
        boom.append(1)
        raise RuntimeError("no calibration on this rig yet")

    s = ms.ModelSync("http://central", "tok", str(model),
                     on_ready=lambda *a: pytest.fail("on_ready must not fire when loading failed"),
                     make_source=make_source, interval_s=999)

    with pytest.raises(RuntimeError):
        s._check()

    assert list(model.parent.iterdir()) == [], "a model that does not load was put in place"
    assert s.current_version() == "unknown", \
        "version was recorded despite the model failing to LOAD — the next poll will skip it forever"

    # and once the rig IS calibrated, the very next poll must succeed
    loaded = []
    s.make_source = lambda p: loaded.append(p) or "SRC"
    s.on_ready = lambda src, ver: loaded.append((src, ver))
    s._check()
    assert s.current_version() == "20260714.1828"
    assert ("SRC", "20260714.1828") in loaded, "the retry did not load the model"


def test_it_creates_the_directory_it_writes_into(sync):
    """out_dir/tipnet.onnx may sit in a directory that does not exist on a brand-new rig. Failing to
    create it made the download raise, get swallowed by the poll loop, and look like 'no model'."""
    model, _ = sync
    assert not model.parent.exists()
    s = ms.ModelSync("http://central", "tok", str(model),
                     on_ready=lambda *a: None, make_source=lambda p: "SRC", interval_s=999)
    s._check()
    assert model.exists() and model.read_bytes() == b"ONNXBYTES"


def test_a_rig_with_NO_model_checks_immediately(sync, monkeypatch):
    """A new board must not sit blind for a full poll interval (15 min) with no model, no Detect
    button and no explanation. With nothing to run, check at once."""
    model, calls = sync
    waited = []

    s = ms.ModelSync("http://central", "tok", str(model),
                     on_ready=lambda *a: None, make_source=lambda p: "SRC", interval_s=900)
    # the loop waits on the wake Event instead of sleeping, so /models/select can cut it short
    monkeypatch.setattr(s._wake, "wait",
                        lambda n: waited.append(n) or (_ for _ in ()).throw(SystemExit))
    assert s.current_version() == "unknown"
    with pytest.raises(SystemExit):          # the loop's first wait — reached only AFTER a check
        s._loop()

    assert calls["latest"] == 1, "a model-less rig waited for the poll interval before even asking"
    assert s.current_version() == "20260714.1828"


def test_a_rig_that_ALREADY_has_a_model_does_not_hammer_on_boot(sync, monkeypatch):
    """The immediate check is for the blind case only. A rig that already has a model keeps the old
    behaviour: sleep first, then poll — restarts must not stampede the registry."""
    model, calls = sync
    s = ms.ModelSync("http://central", "tok", str(model),
                     on_ready=lambda *a: None, make_source=lambda p: "SRC", interval_s=900)
    s.version_path.parent.mkdir(parents=True, exist_ok=True)
    s.version_path.write_text("20260714.1828")        # already up to date

    monkeypatch.setattr(s._wake, "wait", lambda n: (_ for _ in ()).throw(SystemExit))
    with pytest.raises(SystemExit):
        s._loop()
    assert calls["latest"] == 0, "a rig with a model checked before its first wait"


def test_model_pin_enabled_truthy():
    assert ms.model_pin_enabled({"DT_MODEL_PIN": "1"})
    assert ms.model_pin_enabled({"DT_MODEL_PIN": "true"})
    assert ms.model_pin_enabled({"DT_MODEL_PIN": "YES"})
    assert not ms.model_pin_enabled({})
    assert not ms.model_pin_enabled({"DT_MODEL_PIN": "0"})
    assert not ms.model_pin_enabled({"DT_MODEL_PIN": ""})


def test_pinned_sync_never_contacts_central(sync):
    """DT_MODEL_PIN freezes local weights — poll must not download central's 'latest'."""
    model, calls = sync
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"LOCAL-CANDIDATE")
    s = ms.ModelSync("http://central", "tok", str(model),
                     on_ready=lambda *a: pytest.fail("must not hot-swap when pinned"),
                     make_source=lambda p: pytest.fail("must not load OTA when pinned"),
                     interval_s=1, pinned=True)
    s.version_path.write_text("20260724.swapuni-s5")
    s.start()          # must not spawn a poll loop
    s._check()         # defense in depth
    assert calls["latest"] == 0 and calls["file"] == 0
    assert model.read_bytes() == b"LOCAL-CANDIDATE"
    assert s.current_version() == "20260724.swapuni-s5"


def test_a_pinned_rig_with_NO_model_still_gets_one(sync):
    """The third silent brick: a pin with nothing to freeze.

    `DT_MODEL_PIN=1` copied off a pinned rig onto a fresh board would otherwise skip the OTA
    entirely — three cameras running, no model, no Detect button, no clue, and now not even a
    poll to rescue it. The pin freezes what you HAVE, so with nothing installed it must still
    fetch exactly one model; from then on it binds.
    """
    model, calls = sync
    loaded = []
    s = ms.ModelSync("http://central", "tok", str(model),
                     on_ready=lambda src, ver: loaded.append(ver),
                     make_source=lambda p: "SOURCE", interval_s=1, pinned=True)
    assert s.current_version() == "unknown"
    assert not s.pin_binds(), "a pin with nothing to freeze must not bind"

    s._check()                                          # the bootstrap fetch
    assert calls["latest"] == 1 and calls["file"] == 1
    assert model.read_bytes() == b"ONNXBYTES"
    assert loaded == ["20260714.1828"]

    assert s.pin_binds(), "once a model is installed the pin binds"
    s._check()                                          # and nothing more is pulled
    assert calls["latest"] == 1 and calls["file"] == 1


# --- following stable vs pinning one version by name -------------------------------------------

@pytest.fixture
def registry(tmp_path, monkeypatch):
    """A fake registry with a promoted head AND a candidate nobody has shipped."""
    model = tmp_path / "sub" / "tipnet.onnx"
    seen = []

    def fake_get(url, headers=None, timeout=None):
        seen.append(url)
        if url.endswith("/v1/models/latest"):
            return FakeResp(payload={"version": "20260719.1619", "stable": True, "sha256": _SHA})
        if url.endswith("/v1/models/20260724.swapuni-s7"):
            return FakeResp(payload={"version": "20260724.swapuni-s7", "stable": False, "sha256": _SHA})
        if url.endswith("/v1/models/nope"):
            return FakeResp(payload={}, status_code=404)
        return FakeResp(content=b"ONNXBYTES")

    _httpx(monkeypatch, fake_get)
    return model, seen


def _sync(model, **kw):
    return ms.ModelSync("http://central", "tok", str(model),
                        on_ready=lambda *a: None, make_source=lambda p: "SRC",
                        interval_s=999, **kw)


def test_pref_round_trips_and_a_versionless_manual_degrades_to_stable(tmp_path):
    from trainer.model_pref import ModelPref
    p = ModelPref(str(tmp_path))
    assert p.mode == "stable"                       # the default for a board nobody has touched

    p.set("manual", "20260724.swapuni-s7")
    assert ModelPref(str(tmp_path)).as_dict() == {"mode": "manual",
                                                  "version": "20260724.swapuni-s7"}
    # "manual" with nothing to pin to would leave the rig chasing an empty version forever
    p.set("manual", "")
    assert ModelPref(str(tmp_path)).mode == "stable"


def test_stable_mode_follows_the_promoted_head(registry, tmp_path):
    from trainer.model_pref import ModelPref
    model, seen = registry
    s = _sync(model, pref=ModelPref(str(tmp_path)))
    s._check()
    assert s.current_version() == "20260719.1619"
    assert any(u.endswith("/v1/models/latest") for u in seen)


def test_manual_mode_downloads_the_NAMED_version_not_latest(registry, tmp_path):
    """The candidate is deliberately not the head — a rig that fell back to `latest` here would
    silently drop out of the field test it was put into."""
    from trainer.model_pref import ModelPref
    model, seen = registry
    pref = ModelPref(str(tmp_path))
    pref.set("manual", "20260724.swapuni-s7")

    s = _sync(model, pref=pref)
    s._check()
    assert s.current_version() == "20260724.swapuni-s7"
    assert not any(u.endswith("/v1/models/latest") for u in seen)
    assert "http://central/v1/models/20260724.swapuni-s7/file" in seen


def test_an_unknown_pinned_version_keeps_the_installed_model(registry, tmp_path):
    """Withdrawn or mistyped: the poll fails and retries. Quietly reverting to stable would end a
    field A/B without telling anyone."""
    from trainer.model_pref import ModelPref
    model, seen = registry
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"INSTALLED")
    pref = ModelPref(str(tmp_path))
    pref.set("manual", "nope")

    s = _sync(model, pref=pref)
    s.version_path.write_text("20260719.1619")
    with pytest.raises(RuntimeError):
        s._check()
    assert s.current_version() == "20260719.1619" and model.read_bytes() == b"INSTALLED"
    assert not any(u.endswith("/v1/models/latest") for u in seen)


def test_the_env_lock_outranks_the_in_app_preference(registry, tmp_path):
    """DT_MODEL_PIN is a hard lock: a review running a field A/B must not have it ended by
    whoever walks up to the board and changes a dropdown."""
    from trainer.model_pref import ModelPref
    model, seen = registry
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"LOCAL-CANDIDATE")
    pref = ModelPref(str(tmp_path))
    pref.set("manual", "20260724.swapuni-s7")

    s = ms.ModelSync("http://central", "tok", str(model),
                     on_ready=lambda *a: pytest.fail("must not hot-swap when locked"),
                     make_source=lambda p: pytest.fail("must not load when locked"),
                     interval_s=1, pinned=True, pref=pref)
    s.version_path.write_text("20260724.swapuni-s5")
    s._check()
    assert seen == [], "a locked rig contacted the registry"
    assert s.current_version() == "20260724.swapuni-s5"


def test_wake_lets_a_selection_take_effect_without_waiting_a_poll_interval(tmp_path):
    s = _sync(tmp_path / "m.onnx")
    assert not s._wake.is_set()
    s.wake()
    assert s._wake.is_set(), "changing the model source would appear dead for up to 15 minutes"


def test_a_stored_version_with_a_path_is_not_requested(tmp_path, monkeypatch):
    """A preference file can already hold a bad id. It must not be interpolated into the URL."""
    from trainer.model_pref import ModelPref
    seen = []

    def fake_get(url, headers=None, timeout=None):
        seen.append(url)
        return FakeResp(payload={"version": "20260714.1828"}, content=b"ONNXBYTES")

    _httpx(monkeypatch, fake_get)
    pref = ModelPref(str(tmp_path / "pref"))
    pref.mode, pref.version = "manual", "../x"
    model = tmp_path / "tipnet.onnx"
    _sync(model, pref=pref)._check()
    assert seen == []
    assert not model.exists()


def test_a_registry_version_with_a_path_is_not_written(tmp_path, monkeypatch):
    model = tmp_path / "tipnet.onnx"
    sha = hashlib.sha256(b"ONNXBYTES").hexdigest()

    def fake_get(url, headers=None, timeout=None):
        if str(url).endswith("/file"):
            return FakeResp(content=b"ONNXBYTES")
        return FakeResp(payload={"version": "../x", "sha256": sha})

    _httpx(monkeypatch, fake_get)
    s = _sync(model)
    s._check()
    assert not model.exists()
    assert s.current_version() == "unknown"


def test_a_missing_or_empty_sha_does_not_write_the_model(tmp_path, monkeypatch):
    model = tmp_path / "tipnet.onnx"

    state = {"empty": False}

    def fake_get(url, headers=None, timeout=None):
        if str(url).endswith("/file"):
            return FakeResp(content=b"ONNXBYTES")
        payload = {"version": "20260714.1828"}
        if state["empty"]:
            payload["sha256"] = ""
        return FakeResp(payload=payload)

    _httpx(monkeypatch, fake_get)
    _sync(model)._check()
    assert not model.exists()
    state["empty"] = True
    s = _sync(model)
    s._check()
    assert not model.exists()
    assert s.current_version() == "unknown"


def test_a_non_200_download_is_not_written(tmp_path, monkeypatch):
    model = tmp_path / "tipnet.onnx"
    body = b"ERR"
    sha = hashlib.sha256(body).hexdigest()

    def fake_get(url, headers=None, timeout=None):
        if str(url).endswith("/file"):
            resp = FakeResp(content=body)
            resp.status_code = 500
            return resp
        return FakeResp(payload={"version": "20260714.1828", "sha256": sha})

    _httpx(monkeypatch, fake_get)
    _sync(model)._check()
    assert not model.exists()


# --- a model that does not load --------------------------------------------------------------------

def test_a_download_that_does_not_load_leaves_the_installed_model(sync):
    model, _ = sync
    model.parent.mkdir()
    model.write_bytes(b"GOOD")
    model.with_name("tipnet.onnx.version").write_text("20260101.0000")
    tried = []

    def make_source(path):
        tried.append(path)
        raise ValueError("not a model")
    s = _sync(model)
    s.make_source = make_source
    with pytest.raises(ValueError):
        s._check()
    assert tried and tried[0].endswith(".onnx")            # the extension picks the loader
    assert model.read_bytes() == b"GOOD"
    assert s.current_version() == "20260101.0000"
    assert sorted(p.name for p in model.parent.iterdir()) == ["tipnet.onnx", "tipnet.onnx.version"]


def test_a_download_larger_than_any_model_is_dropped(sync, monkeypatch, capsys):
    model, _ = sync
    monkeypatch.setattr(ms, "MODEL_MAX", len(_ONNX) - 1)
    _sync(model)._check()
    assert not model.exists()
    assert "too large" in capsys.readouterr().out


def _packaged(tmp_path):
    good, bad = tmp_path / "packaged.onnx", tmp_path / "tipnet.onnx"
    good.write_bytes(b"GOOD")
    bad.write_bytes(b"BROKEN")
    (tmp_path / "tipnet.onnx.version").write_text("20260714.1828")
    return str(good), str(bad)


def test_the_board_starts_on_the_packaged_model_when_the_downloaded_one_is_broken(tmp_path):
    good, bad = _packaged(tmp_path)

    def load(path):
        if open(path, "rb").read() == b"BROKEN":
            raise ValueError("not a model")
        return "SRC"
    assert ms.load_model(load, bad, good) == ("SRC", good)
    # kept beside it, and not counted as installed: the next check downloads it again
    assert sorted(p.name for p in tmp_path.iterdir()) == ["packaged.onnx", "tipnet.onnx.broken"]
    assert _sync(tmp_path / "tipnet.onnx").current_version() == "unknown"


def test_a_fault_that_is_not_the_models_blames_no_model(tmp_path):
    good, bad = _packaged(tmp_path)

    def load(path):
        raise RuntimeError("no calibration (%s)" % path)
    with pytest.raises(RuntimeError, match="tipnet"):
        ms.load_model(load, bad, good)
    assert (tmp_path / "tipnet.onnx").exists() and (tmp_path / "tipnet.onnx.version").exists()


def test_a_model_that_loads_is_the_one_that_serves(tmp_path):
    good, bad = _packaged(tmp_path)
    assert ms.load_model(lambda path: "SRC", bad, good) == ("SRC", bad)


def test_a_stop_between_the_model_and_its_version_leaves_no_wrong_version(sync, monkeypatch):
    """The new file with the old version beside it would stamp every throw wrong. Without one, the next
    check fetches it again."""
    model, _ = sync
    s = ms.ModelSync("http://central", "tok", str(model), on_ready=lambda *a: None,
                     make_source=lambda p: "SRC", interval_s=999)
    model.parent.mkdir()
    model.write_bytes(b"older")
    s.version_path.write_text("20260101-1")
    real = ms.os.replace

    def then_the_power_goes(a, b):
        real(a, b)
        if str(b) == str(model):
            raise KeyboardInterrupt
    monkeypatch.setattr(ms.os, "replace", then_the_power_goes)
    with pytest.raises(KeyboardInterrupt):
        s._check()
    assert model.read_bytes() == _ONNX and s.current_version() == "unknown"
    monkeypatch.setattr(ms.os, "replace", real)
    s._check()
    assert s.current_version() == "20260714.1828"
