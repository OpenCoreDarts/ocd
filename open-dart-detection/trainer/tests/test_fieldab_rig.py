import hashlib
import itertools
import pathlib

import numpy as np
from fastapi.testclient import TestClient

from trainer.fieldab_client import FieldabClient, fieldab_enabled
from trainer.model_pref import MANUAL, STABLE
from trainer.server import create_app

# The apt line a board on the testing channel tracks. Stable is the same line
# without the beta component. There is no `stable` suite name.
_BETA = (
    "deb [arch=arm64 signed-by=/usr/share/keyrings/ocdarts.gpg] "
    "https://ocdarts.com/apt trixie main beta\n"
)
_STABLE = (
    "deb [arch=arm64 signed-by=/usr/share/keyrings/ocdarts.gpg] "
    "https://ocdarts.com/apt trixie main\n"
)


def test_fieldab_follows_the_beta_component_unless_the_flag_says():
    assert fieldab_enabled({}, sources_text=_BETA) is True
    assert fieldab_enabled({}, sources_text=_STABLE) is False
    assert fieldab_enabled({}, sources_text="") is False
    assert fieldab_enabled({"DT_FIELDAB": ""}, sources_text=_BETA) is True
    assert fieldab_enabled({"DT_FIELDAB": "1"}, sources_text=_STABLE) is True
    assert fieldab_enabled({"DT_FIELDAB": "0"}, sources_text=_BETA) is False
    for off in ("0", "false", "NO", "Off"):
        assert fieldab_enabled({"DT_FIELDAB": off}, sources_text=_BETA) is False
    assert fieldab_enabled({"DT_FIELDAB": "maybe"}, sources_text=_STABLE) is False
    assert fieldab_enabled({"DT_FIELDAB": "maybe"}, sources_text=_BETA) is True
    assert fieldab_enabled({}, sources_text="deb https://beta.example/apt trixie main\n") is False
    commented = "# was beta\n" + _STABLE
    assert fieldab_enabled({}, sources_text=commented) is False
    deb822 = "Types: deb\nURIs: https://ocdarts.com/apt\nSuites: trixie\nComponents: main beta\n"
    assert fieldab_enabled({}, sources_text=deb822) is True
    assert fieldab_enabled({}, sources_text="Components: main\n") is False
    signed = (
        "deb [arch=arm64 signed-by=/usr/share/keyrings/beta-key.gpg] "
        "https://ocdarts.com/apt trixie main\n"
    )
    assert fieldab_enabled({}, sources_text=signed) is False
    assert fieldab_enabled({}, path="/no/such/ocdarts.list") is False


def test_fieldab_reads_the_sources_file(tmp_path):
    path = tmp_path / "ocdarts.list"
    path.write_text(_BETA)
    assert fieldab_enabled({}, path=str(path)) is True
    path.write_text(_STABLE)
    assert fieldab_enabled({}, path=str(path)) is False


def test_an_upgrade_does_not_write_dt_fieldab():
    root = pathlib.Path(__file__).resolve().parents[2]
    post = (root / "packaging/ocd-core/postinst.sh").read_text()
    assert "DT_FIELDAB" not in post
    assert "if [ ! -e /etc/ocd-core/config.env ]" in post
    active = [
        ln for ln in (root / "packaging/ocd-core/env.default").read_text().splitlines()
        if "DT_FIELDAB" in ln and not ln.lstrip().startswith("#")
    ]
    assert active == []


class _Pref:
    def __init__(self, mode=STABLE, version=""):
        self.mode, self.version = mode, version


def _client(tmp_path, active, pref=None, pinned=False, files=None, staged_fail=False):
    body = files if files is not None else {"vC": b"CCC", "vI": b"III"}

    def get_json(url):
        if url.endswith("/v1/fieldab/active?rig=rig-t"):
            return active
        v = url.rsplit("/", 1)[-1]
        if v in body:
            return {"version": v, "sha256": hashlib.sha256(body[v]).hexdigest()}
        raise RuntimeError("404 %s" % url)

    def get_bytes(url):
        v = url.rsplit("/", 2)[-2]
        if staged_fail:
            raise RuntimeError("download failed")
        return body[v]

    made = []

    def make_source(path):
        made.append(path)
        return "src:%s" % path

    fc = FieldabClient("http://central", "tok", "rig-t", make_source,
                       str(tmp_path / "cache"), pref or _Pref(), pinned,
                       get_json=get_json, get_bytes=get_bytes)
    return fc, made


_ACTIVE = {"active": True, "fieldab_id": "ab-x", "arm": "candidate",
           "version": "vC", "other_version": "vI", "mode": None, "darts_target": 150}


def test_a_version_that_is_a_path_is_not_staged(tmp_path):
    fc, _made = _client(tmp_path, _ACTIVE)
    called = []
    fc._get_json = lambda url: called.append(url)
    fc._get_bytes = lambda url: called.append(url) or b"x"
    for version in ("../x", "a/b", "%2e%2e", "a..b"):
        assert fc._ensure_staged(version) is False
    assert called == []
    assert list((tmp_path / "cache").rglob("*")) == []


def test_staging_without_a_sha_writes_nothing(tmp_path):
    fc, _made = _client(tmp_path, _ACTIVE)
    fc._get_json = lambda url: {"version": "vC"}
    fc._get_bytes = lambda url: b"CCC"
    assert fc._ensure_staged("vC") is False
    assert list((tmp_path / "cache").glob("*.onnx")) == []


def test_check_stages_both_arms_and_sets_desired(tmp_path):
    fc, made = _client(tmp_path, _ACTIVE)
    fc._check()
    fid, ver, src = fc.desired()
    assert (fid, ver) == ("ab-x", "vC") and src.startswith("src:")
    assert len(made) == 2                       # both arms loaded


def test_no_desired_until_both_staged(tmp_path):
    fc, _ = _client(tmp_path, _ACTIVE, files={"vC": b"CCC"})   # other arm 404s
    fc._check()
    assert fc.desired() is None


def test_staging_failure_is_retried_not_fatal(tmp_path):
    fc, _ = _client(tmp_path, _ACTIVE, staged_fail=True)
    fc._check()                                 # must not raise
    assert fc.desired() is None


def test_inactive_clears_desired(tmp_path):
    fc, _ = _client(tmp_path, _ACTIVE)
    fc._check()
    assert fc.desired() is not None
    fc._get_json = lambda url: {"active": False}
    fc._check()
    assert fc.desired() is None


def test_stand_down_pin_and_manual(tmp_path):
    fc, _ = _client(tmp_path, _ACTIVE, pinned=True)
    fc._check()
    assert fc.desired() is None
    fc2, _ = _client(tmp_path, _ACTIVE, pref=_Pref(MANUAL, "vX"))
    fc2._check()
    assert fc2.desired() is None


def test_wake_if_stale_rate_limits(tmp_path):
    fc, _ = _client(tmp_path, _ACTIVE)
    fc._last_check = 0.0
    fc.wake_if_stale(min_gap_s=60.0)
    assert fc._wake.is_set()
    fc._wake.clear()
    import time
    fc._last_check = time.time()
    fc.wake_if_stale(min_gap_s=60.0)
    assert not fc._wake.is_set()


# -- apply hook / OTA deferral / /models mask ----------------------------

def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _app(tmp_path):
    counter = itertools.count()
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames,
                              ts_fn=lambda: "t%d" % next(counter), telemetry_start=False))
    return c, c.app.state.ctx


class _FCStub:
    def __init__(self, desired=None):
        self._desired = desired
        self.woken = 0

    def desired(self):
        return self._desired

    def wake_if_stale(self, min_gap_s=60.0):
        self.woken += 1


def test_apply_bounces_and_swaps(tmp_path):
    c, ctx = _app(tmp_path)
    ctx.fieldab = _FCStub(("ab-x", "vC", "SRC-C"))
    old_dir, old_src = ctx.st.session_dir, ctx.st.throw_source
    ctx.maybe_apply_fieldab()
    assert ctx.fieldab_active is True
    assert ctx.st.model_version == "vC" and ctx.st.throw_source == "SRC-C"
    assert ctx.st.session_dir != old_dir
    assert ctx._fieldab_prev[0] is old_src


def test_apply_defers_while_not_idle(tmp_path):
    c, ctx = _app(tmp_path)
    ctx.fieldab = _FCStub(("ab-x", "vC", "SRC-C"))
    ctx.st.history.append({"snap": 1})            # not idle
    ctx.maybe_apply_fieldab()
    assert ctx.fieldab_active is False


def test_ota_deferred_while_overlay_active(tmp_path):
    c, ctx = _app(tmp_path)
    ctx.fieldab = _FCStub(("ab-x", "vC", "SRC-C"))
    ctx.maybe_apply_fieldab()
    ctx.set_pending_model("OTA-SRC", "v-new-stable")
    ctx.maybe_swap_model()
    assert ctx.st.model_version == "vC"           # overlay wins
    assert ctx.st.pending_source == "OTA-SRC"     # still pending, not dropped


def test_overlay_drop_restores_then_ota_applies(tmp_path):
    c, ctx = _app(tmp_path)
    fc = _FCStub(("ab-x", "vC", "SRC-C"))
    ctx.fieldab = fc
    orig_src, orig_ver = ctx.st.throw_source, ctx.st.model_version
    ctx.maybe_apply_fieldab()
    ctx.set_pending_model("OTA-SRC", "v-new-stable")
    fc._desired = None                            # plan retired
    dir_before = ctx.st.session_dir
    ctx.maybe_apply_fieldab()
    assert ctx.fieldab_active is False
    assert ctx.st.session_dir != dir_before       # drop bounces too
    assert (ctx.st.throw_source, ctx.st.model_version) == (orig_src, orig_ver)
    ctx.maybe_swap_model()                        # deferred OTA now lands
    assert ctx.st.model_version == "v-new-stable"


def test_arm_switch_bounces_between_arms(tmp_path):
    c, ctx = _app(tmp_path)
    fc = _FCStub(("ab-x", "vC", "SRC-C"))
    ctx.fieldab = fc
    ctx.maybe_apply_fieldab()
    d1 = ctx.st.session_dir
    fc._desired = ("ab-x", "vI", "SRC-I")
    ctx.maybe_apply_fieldab()
    assert ctx.st.model_version == "vI" and ctx.st.session_dir != d1
    assert ctx._fieldab_prev is not None          # prev captured once, at first apply


def test_models_route_masks_while_active(tmp_path):
    c, ctx = _app(tmp_path)
    ctx.fieldab = _FCStub(("ab-x", "vC", "SRC-C"))
    ctx.maybe_apply_fieldab()
    body = c.get("/models").json()
    assert body["fieldab"] is True
    assert body["current"]["version"] == "A/B"
    assert body["current"]["provenance"] == {} and body["pending"] == ""
    ctx.fieldab._desired = None
    ctx.maybe_apply_fieldab()
    body = c.get("/models").json()
    assert body["fieldab"] is False and body["current"]["version"] != "A/B"


class _OverGame:
    is_over = True


def test_apply_defers_while_recap_is_on_screen(tmp_path):
    """0.7.53 field regression (two ATW games): the poll-path apply fired while the
    finished game's recap stood — bounce_session set st.game=None and the UI dropped to the
    new-game menu seconds after the last pull. A finished game on display is NOT a fieldab
    boundary; the arm applies at the pre-game_new hook instead."""
    c, ctx = _app(tmp_path)
    ctx.fieldab = _FCStub(("ab-x", "vC", "SRC-C"))
    g = _OverGame()
    ctx.st.game = g
    ctx.maybe_apply_fieldab()                     # the poll-path call (no pre_game)
    assert ctx.fieldab_active is False
    assert ctx.st.game is g                       # recap untouched


def test_apply_fires_at_pre_game_boundary(tmp_path):
    """The same state IS a boundary when the player taps New game — game.py's hook passes
    pre_game=True and the old finished game is about to be replaced anyway."""
    c, ctx = _app(tmp_path)
    ctx.fieldab = _FCStub(("ab-x", "vC", "SRC-C"))
    ctx.st.game = _OverGame()
    ctx.maybe_apply_fieldab(pre_game=True)
    assert ctx.fieldab_active is True
    assert ctx.st.model_version == "vC"
    assert ctx.st.game is None                    # the bounce cleared it; game_new rebuilds next


def test_overlay_drop_also_defers_during_recap(tmp_path):
    c, ctx = _app(tmp_path)
    fc = _FCStub(("ab-x", "vC", "SRC-C"))
    ctx.fieldab = fc
    ctx.maybe_apply_fieldab()                     # game None → applies
    assert ctx.fieldab_active is True
    fc._desired = None                            # plan retired
    ctx.st.game = _OverGame()
    ctx.maybe_apply_fieldab()                     # poll path during recap → must NOT drop/bounce
    assert ctx.fieldab_active is True
    ctx.maybe_apply_fieldab(pre_game=True)        # New game tap → drop happens here
    assert ctx.fieldab_active is False
